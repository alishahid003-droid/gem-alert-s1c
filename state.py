"""
Cross-poll-cycle state for Layers 6/8/9, backed by Upstash Redis's REST API
when configured (UPSTASH_REDIS_REST_URL + UPSTASH_REDIS_REST_TOKEN),
falling back to a local JSON file otherwise (useful for `--self-test` and
local runs, but does NOT persist between separate GitHub Actions runs --
only Upstash does that).

Why Upstash and not the alternatives considered:
  - GitHub's own actions/cache isn't built for a read-update-save-back
    pattern inside one workflow (restore/save race on overlapping runs),
    and entries evict after 7 days unused.
  - Committing state back to the repo via git works but is risky in a
    scheduled job: merge conflicts on overlapping runs, and it rewrites the
    repo every poll cycle just to store a few KB of state.
  - Upstash's REST API is a plain HTTP GET/POST per command (or one
    /pipeline call for several) -- no persistent connection, which is
    exactly the shape a fresh-process-per-run GitHub Actions job needs.

Every write here is a single small JSON blob under one key -- deliberately
simple over building a real Redis data-structure layer, since the volumes
involved (a handful of tracked tokens/wallets) don't need it.
"""
import json
import os
import time
from typing import Optional, List, Tuple

from config import CONFIG
from utils.http import get_json, post_json, ApiUnreachable

LOCAL_STATE_FILE = os.environ.get("GEM_ALERT_STATE_FILE", ".gem_alert_state.json")

# 2 Dec 2026 (Ali, real incident: a $2 real test buy on robinhood_chain hung indefinitely,
# traceback showed it stuck inside _local_file_lock() via rpc_pool.py's RPC-cooldown check --
# NOT a blockchain/network problem). Root cause: this backend's own docstring above says every
# write is meant to be "a single small JSON blob" since "the volumes involved (a handful of
# tracked tokens/wallets) don't need" a real data-structure layer -- but two keys never covered by
# that assumption (social-trend tracking and historical pool-launch archives, neither read nor
# written by anything on the real trading path) had silently grown to ~1MB each, bloating the ONE
# shared file+lock that EVERY state access -- including the RPC-cooldown check inside every single
# real buy/sell's rpc_call() -- must fully read, lock, and (on writes) rewrite. With 4-5 real
# processes (worker_fast_watch.py, local_runner.py, worker_early_watch.py, scheduler.py, plus any
# ad-hoc script) all doing this many times a minute against a multi-MB file, lock wait times and
# per-call JSON parse time (already separately measured and documented below, ~46ms/read on a slow
# disk, at a SMALLER file size than today's) became large enough to stall real trading calls.
#
# Fix: move ONLY the confirmed non-hot-path, purely archival/bookkeeping keys listed in COLD_KEYS
# into a SEPARATE file with its own separate lock. Every real trading key (RPC cooldowns, open/
# closed positions, cascade/ladder/vault flags, budgets) stays in LOCAL_STATE_FILE exactly as
# before -- same file, same lock, same guarantees, same shrink-guard protection. Callers never see
# this split: get_value()/set_value()/atomic_update()/atomic_multi_update()/get_values() all still
# take a plain key name and route it to the right file internally. No caller in the codebase
# (trend_feeds.py, scheduler.py, dev_history.py, etc.) needed to change.
#
# Picking COLD_KEYS: every key here was confirmed, by a real grep across the codebase before this
# fix was written, to be read/written ONLY by scanner/dashboard/archival code -- never by
# executor/swap_executor.py, executor/rpc_pool.py, executor/books.py, or executor/paper_ledger.py's
# real-money paths. None of them are in _SHRINK_GUARD_KEYS either, so moving them changes no
# existing protection. If a future key grows large and is confirmed equally non-hot-path, add it
# here the same way -- don't add a key you haven't actually traced the callers of.
COLD_KEYS = frozenset({
    "trend_terms_v1",              # trend_feeds.py / worker_early_watch.py -- TikTok/social trend tracking
    "launch_archive",               # scheduler.py write, backtest_alert_replay.py read -- historical pool-launch archive
    "dev_history_v1",               # dev_history.py -- dev-wallet launch history
    "notable_wallet_seen_mints",    # layers/layer20_notable_wallet_watch.py -- seen-mint dedup set
    "evm_wallets_v1",               # evm_wallets.py -- wallet->pool tracking, scanner-side
    "dashboard_alert_feed",         # dashboard display feed, not read by any execution path
    "st_fb_done_v1",                # st_enrich.py -- early-buyer enrichment dedup
})

# 3 Dec 2026 (Claude, real incident: recurring PermissionError on .gem_alert_state.json writes,
# root-caused to state.record_madeonsol_routine_calls() -> set_value() -> _local_set() contending
# for the SAME hot-file lock every RHC/base trading write also needs). Both "madeonsol_calls:<day>"
# and "madeonsol_routine_calls:<day>" are pure once-a-day-rotating rate-limit counters -- exactly
# the "confirmed non-hot-path, purely archival/bookkeeping" profile COLD_KEYS already exists for
# (see the 2 Dec 2026 comment above) -- but COLD_KEYS is a frozenset of exact key names, and these
# two keys are date-suffixed, so they can never literally match it. Rather than touch the meaning
# of COLD_KEYS itself (6 call sites below depend on its exact-match behavior for every existing
# member), this adds a separate, additive prefix set and a single _is_cold_key() helper -- every
# `key in COLD_KEYS` / `k in COLD_KEYS` check below is replaced with a call to it. Exact-match
# behavior for every current COLD_KEYS member is completely unchanged; only these two date-prefixed
# counters newly route to the cold file and its own separate lock, off the hot file's contention
# path entirely.
COLD_KEY_PREFIXES = (
    "madeonsol_calls:",
    "madeonsol_routine_calls:",
)


def _is_cold_key(key: str) -> bool:
    if key in COLD_KEYS:
        return True
    return key.startswith(COLD_KEY_PREFIXES)
# 2 Dec 2026 (Claude, real bug found via tests/test_madeonsol_pacing.py::
# test_launch_archive -- a test monkeypatches state.LOCAL_STATE_FILE to an
# isolated tmp_path file, calls append_launch_archive()/get_launch_archive(),
# and got back 947 REAL production launch_archive records instead of its own
# 2 test records): COLD_STATE_FILE used to be a plain module-level constant,
# computed ONCE at import time as LOCAL_STATE_FILE + ".cold.json" -- frozen
# at whatever LOCAL_STATE_FILE was the moment this module was first imported,
# which on a real deployment is the real production path. Any later change to
# LOCAL_STATE_FILE (a test's monkeypatch.setattr, or any other legitimate
# runtime override) was silently ignored for every COLD_KEYS member
# (launch_archive, trend_terms_v1, dev_history_v1, etc.) -- those kept
# reading/writing the ORIGINAL cold file regardless, which is exactly how a
# test using an isolated tmp_path for LOCAL_STATE_FILE still ended up reading
# real production data back for a cold key. Now a function that re-derives
# the path from the CURRENT LOCAL_STATE_FILE every time it's called, so a
# test's monkeypatch.setattr(state, "LOCAL_STATE_FILE", ...) is correctly
# picked up for cold keys too, exactly like it already was for hot keys.
# The explicit GEM_ALERT_COLD_STATE_FILE env override still works exactly as
# before: when set, it wins outright and LOCAL_STATE_FILE is never
# consulted, matching the original behavior for a real deployment that sets
# it once in .env.
def _cold_state_file() -> str:
    override = os.environ.get("GEM_ALERT_COLD_STATE_FILE")
    if override:
        return override
    return LOCAL_STATE_FILE + ".cold.json"

MC_HISTORY_MAX_POINTS = 20
MC_HISTORY_MAX_AGE_SECONDS = 2 * 60 * 60  # 2 hours -- comfortably past Layer 8's 30-min window


def backend() -> str:
    return CONFIG.state_backend()


# --- low-level get/set, one JSON value per key ---

def _upstash_headers():
    return {"Authorization": f"Bearer {CONFIG.upstash_redis_rest_token}"}


# --- Oct 5 2026: Upstash free-tier quota guard -----------------------------
# Real incident: the database hit its 500K commands/month cap and Upstash
# answered every request with HTTP 400 "max requests limit exceeded". Every
# read then silently came back as None, so the dashboard looked empty and the
# bot could not see its own open positions. Rejected calls ALSO count toward
# usage, so hammering a blocked database only digs the hole deeper. Now: the
# first limit error flips a flag for UPSTASH_BLOCK_SECONDS, during which no
# network call is made (one probe after that), and real BUYS are refused
# (see executor/swap_executor.py) because the bot cannot see its state.
UPSTASH_BLOCK_SECONDS = 300
_UPSTASH_BLOCK = {"until": 0.0, "reason": "", "last_print": 0.0}


def _note_upstash_failure(result) -> None:
    try:
        if result.get("ok") or result.get("status_code") not in (400, 403, 429):
            return
        err = str((result.get("json") or {}).get("error") or "")
        low = err.lower()
        if "limit" in low or "quota" in low or "exceeded" in low:
            now = time.time()
            _UPSTASH_BLOCK["until"] = now + UPSTASH_BLOCK_SECONDS
            _UPSTASH_BLOCK["reason"] = err[:200]
            if now - _UPSTASH_BLOCK["last_print"] > 300:
                _UPSTASH_BLOCK["last_print"] = now
                print(f"[state] UPSTASH BLOCKED -- {err[:200]}  (no calls for {UPSTASH_BLOCK_SECONDS}s; "
                      f"real buys refused until it reads again)", flush=True)
    except Exception:  # noqa: BLE001 -- diagnostics must never break a cycle
        pass


def upstash_blocked() -> bool:
    """True while Upstash is rejecting us for quota -- state reads are NOT
    trustworthy (they look empty), so callers must not act on them."""
    return backend() == "upstash" and time.time() < _UPSTASH_BLOCK["until"]


def upstash_block_reason() -> str:
    return _UPSTASH_BLOCK["reason"] if upstash_blocked() else ""


def _upstash_get_raw_ex(key: str):
    """-> (ok, raw). ok=False means the call failed (unreachable / rejected),
    so a None raw is NOT a real "key missing" and must not be cached."""
    if upstash_blocked():
        return False, None
    try:
        result = get_json(f"{CONFIG.upstash_redis_rest_url}/get/{key}", headers=_upstash_headers())
    except ApiUnreachable:
        return False, None
    if not result["ok"]:
        _note_upstash_failure(result)
        return False, None
    body = result.get("json") or {}
    return True, body.get("result")  # Upstash wraps the value as {"result": "<value or null>"}


def _upstash_get_raw(key: str) -> Optional[str]:
    return _upstash_get_raw_ex(key)[1]


def _upstash_set_raw(key: str, value_str: str) -> bool:
    if upstash_blocked():
        return False
    try:
        result = post_json(f"{CONFIG.upstash_redis_rest_url}/set/{key}",
                            headers=_upstash_headers(), data=value_str)
    except ApiUnreachable:
        return False
    if not result["ok"]:
        _note_upstash_failure(result)
    return result["ok"]


def _upstash_get_many_raw_ex(keys: List[str]):
    """Batch GET via Upstash's /pipeline endpoint -- ONE HTTP round trip
    for however many keys (see Sept 30 note: sequential per-key reads made
    the dashboard hang for minutes). -> (ok, {key: raw}); ok=True only when
    the pipeline itself succeeded, so callers know None means "missing"."""
    if not keys:
        return True, {}
    if upstash_blocked():
        return False, {k: None for k in keys}
    try:
        result = post_json(f"{CONFIG.upstash_redis_rest_url}/pipeline",
                            headers=_upstash_headers(),
                            json=[["GET", k] for k in keys])
    except ApiUnreachable:
        return False, {k: _upstash_get_raw(k) for k in keys}
    if not result["ok"]:
        _note_upstash_failure(result)
        return False, {k: _upstash_get_raw(k) for k in keys}
    body = result.get("json")
    if not isinstance(body, list) or len(body) != len(keys):
        return False, {k: _upstash_get_raw(k) for k in keys}
    out = {}
    for k, item in zip(keys, body):
        out[k] = (item or {}).get("result") if isinstance(item, dict) else None
    return True, out


def _upstash_get_many_raw(keys: List[str]) -> dict:
    return _upstash_get_many_raw_ex(keys)[1]


# --- Oct 6 2026: local-file backend made safe for MANY processes ------------
# Local mode is the fallback when Upstash is unavailable (no money / quota):
# fast-watch, the discovery runners and the dashboard then all run on one PC
# and share ONE file. The old version re-read and re-wrote the whole JSON file
# with no locking and a non-atomic write, so two processes could lose each
# other's updates or read a half-written file (which silently looked empty).
# Now: every write holds a cross-process file lock, re-reads the latest file
# first, and replaces it atomically (temp file + os.replace); reads reuse a
# parsed copy until the file changes (stat signature), and callers always get
# a private deep copy so mutating a returned list cannot corrupt the cache.
import copy
import contextlib
import tempfile
import threading

_LOCAL_CACHE = {"path": None, "sig": None, "data": {}}

# 6 Nov 2026 (Ali, found live): _local_get()/get_value() never took _local_file_lock() at all --
# only writers did. That meant a plain read (e.g. books.equity() -> ... -> state.get_value())
# could open and read the state file at the exact instant another process was mid os.replace(),
# on a razor-thin timing window. Confirmed live: phase_target.check()'s own combined_equity() call,
# made INSIDE atomic_update()'s held lock (to compute the new peak_equity/paused values), was
# itself doing fresh, UNLOCKED reads of each book's balance -- so even while this process correctly
# held the lock for its own write, its own read of the other books' current state had no such
# protection against a different process's concurrent write. Confirmed by direct evidence: 10
# isolated reads from a fresh process were correct every time; the one long-running worker_fast_
# watch.py process intermittently read combined_equity $300 low (exactly one book's worth) on a
# roughly 2-3 minute cadence while otherwise reading correctly -- the fingerprint of an occasional
# torn read, not a logic bug (cfg(), BUST_KEY and friends were all individually verified correct).
#
# Fix: reads now take the SAME lock writes do, via a per-thread reentrancy counter below, so a
# read can never land mid-write from another process. The counter (not a plain re-enter guard) is
# what makes this safe to call from INSIDE atomic_update()/atomic_multi_fn()'s own held lock --
# without it, a nested call would try to lock a file this same process already holds the lock on,
# which is exactly the deadlock caused and immediately reverted earlier tonight in a different
# attempt at this same class of fix. _LOCK_DEPTH is thread-local (not global) because the OS-level
# lock itself is per-process regardless of thread, but Python's own call stack is per-thread, so a
# counter keyed by thread correctly tracks "does THIS call path already hold the file lock" without
# falsely sharing state across unrelated threads in the same process.
#
# 2 Dec 2026: was a single flat counter (one file, one lock, so one counter was correct). Now that
# a second, independent file+lock exists (COLD_STATE_FILE), the counter is keyed by the lock's own
# path, via a dict on the same thread-local. This keeps every existing single-file call (which
# never passed a path and always meant LOCAL_STATE_FILE) working identically, while letting a cold-
# file lock and a hot-file lock be held independently without one's reentrancy depth being
# mistaken for the other's -- holding the hot lock must NOT make a nested cold-file lock think it
# already has that lock, or it would skip the real OS-level lock on a file it never actually holds.
_LOCK_DEPTH = threading.local()


def _lock_depth_map():
    m = getattr(_LOCK_DEPTH, "m", None)
    if m is None:
        m = {}
        _LOCK_DEPTH.m = m
    return m


def _local_sig(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


@contextlib.contextmanager
def _local_file_lock(timeout: float = 15.0, path: str = None):
    target = path or LOCAL_STATE_FILE
    depth_map = _lock_depth_map()
    depth = depth_map.get(target, 0)
    if depth > 0:
        # Already held by an outer call on this thread/process for THIS SAME FILE -- re-entering
        # would deadlock against ourselves (msvcrt.locking/fcntl.flock are not reentrant). Just
        # track the depth and yield; the outer call still holds the real OS-level lock for the
        # whole duration. A lock already held on the OTHER file does not hit this branch, since the
        # depth is keyed by path.
        depth_map[target] = depth + 1
        try:
            yield
        finally:
            depth_map[target] = depth
        return
    lock_path = target + ".lock"
    fh = open(lock_path, "a+")
    deadline = time.time() + timeout
    locked = False
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.time() > deadline:
                    break            # proceed unlocked rather than hang the bot forever
                time.sleep(0.02)
        depth_map[target] = 1
        yield
    finally:
        depth_map[target] = 0
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def _local_read_file(path: str = None) -> dict:
    target = path or LOCAL_STATE_FILE
    try:
        with open(target) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def _local_load_all() -> dict:
    """Parsed state dict.

    6 Nov 2026 (Ali, found live AFTER the atomic_update/atomic_multi_fn fixes went in tonight):
    this used to skip re-reading the file when (mtime_ns, file size) matched the last read, to
    avoid re-parsing a ~1.9MB JSON file on every single get_value() call. Confirmed directly (both
    on this bridge and reasoned through for Windows, which has coarser filesystem timestamp
    resolution) that two different writes landing within the same mtime-tick, producing the same
    byte size, make this signature collide -- the cache then silently serves stale data. This was
    always possible, but tonight's fixes made every process call atomic_update()/atomic_multi_fn()
    on every tick, multiplying how often two processes' writes land close enough together to
    collide. Confirmed live: Ali's own phase_target.check() calls, from the one long-running
    worker_fast_watch.py process, intermittently read combined_equity as exactly $300 less than
    the correct, stable value every other process was reading -- a stale cached snapshot from
    before a write, served instead of the real current file. A fresh process never showed this
    (it has no stale cache yet); only the long-running process serving from its own in-memory
    _LOCAL_CACHE did.

    Trading correctness matters far more than shaving a disk read off each tick, so this no longer
    trusts the cache for correctness -- it re-reads and re-parses the file every call. Measured
    cost: ~46ms per read for the current ~1.9MB state file (slower bridge disk; native Windows
    disk I/O should be faster), which is negligible against a 20-60s tick interval.

    2 Dec 2026: that ~1.9MB figure is exactly why COLD_KEYS exists now -- the file had grown past
    3.2MB (nearly double) by the time the lock-contention bug above was diagnosed, making this same
    per-call parse cost, and the lock-hold time around it, meaningfully worse. This function still
    only ever reads LOCAL_STATE_FILE (the hot file); cold keys live in COLD_STATE_FILE and are
    merged in by _local_get()/get_values(), not here, so this function's own cost stays tied to the
    hot file's (now much smaller) size."""
    return _local_read_file()


# 11 Nov 2026 (Ali, found live -- paper_closed_positions silently dropped from 129
# entries to 3 sometime in a ~10-minute window, with no explanatory traceback found
# despite a real investigation; a near-identical short-history event already happened
# once before, 9 Nov 2026, backed up as .gem_alert_state.json.CORRUPTED_20261109_before_restore.
# Root cause not pinned down to one exact external trigger (leading theory: something
# outside this process -- OS-level file interference, e.g. a sync/backup tool holding
# or restoring a stale handle on this file, consistent with the repeated Windows
# PermissionError traces seen in the same window -- replaced the file wholesale with an
# old, mostly-empty copy; nothing in this codebase's own write paths can produce that
# shape of loss, since every writer here only ever appends to these two keys). Since the
# exact external cause can't be proven, this guards the one chokepoint every local write
# passes through instead: refuse to WRITE a drastic, implausible shrink of either
# history-bearing key, no matter what produced the incoming `data`. A real single trade
# close can never shrink these counts at all (paper_ledger.py only appends) so ANY
# decrease here is already suspicious; this allows a small decrease (manual edits,
# dedup drops) but blocks a collapse, and saves the would-be-destructive `data` to a
# side file for inspection rather than destroying the real history silently.
# 13 Nov 2026 (Claude, Ali -- THIRD real incident, this time ALL of paper_closed_positions
# (404->gone), paper_open_positions (32->gone), books_cashouts_v1, books_deposits_v1, and the
# milestone ladder vanished together in one ~10-min window, confirmed against the state_snapshots
# backup folder. This guard did NOT fire -- no .BLOCKED_SHRINK file exists -- because (a) only 2
# of the 5+ real cumulative keys were ever listed here, and (b) the guard is per-KEY only: it never
# noticed that the whole FILE itself collapsed from 1,205 top-level keys to 109 in one write, which
# is an even stronger, cheaper-to-check signal than any single key's shrink. Two fixes:
#   1. _SHRINK_GUARD_KEYS widened to every cumulative/history-bearing key identified in this
#      incident's post-mortem (paper_ledger.OPEN_KEY, books.CASHOUT_KEY, the milestone ladder key).
#   2. A new, cheaper whole-file collapse check (_whole_file_collapse_check) runs FIRST: if the
#      incoming data has far fewer total top-level keys than the file currently on disk, that alone
#      is refused, regardless of which individual keys moved -- this would have caught today's
#      incident even if every single history key had been missed again.
# This STILL cannot fix an external process overwriting the file outside this module's own write
# path entirely (os.replace() never runs, so this guard never even executes) -- that needs the
# separate OS-level investigation (sync/backup/AV tool holding the file) Ali asked for directly.
_SHRINK_GUARD_KEYS = (
    "paper_closed_positions", "books_deposits_v1",
    "paper_open_positions",       # paper_ledger.OPEN_KEY -- real open trades, wiped 13 Nov 2026
    "books_cashouts_v1",          # books.CASHOUT_KEY -- real withdrawn/milestone payout history
    "milestone_ladder_v2",        # books.MILESTONE_LADDER_KEY -- phase-ladder fired-level history
)
_SHRINK_GUARD_MIN_ABS_DROP = 20   # a drop smaller than this is allowed through unexamined
_SHRINK_GUARD_MIN_RATIO = 0.5     # a drop to below 50% of the current count is blocked


# 13 Nov 2026: whole-file collapse threshold, independent of any single key. The 13 Nov incident
# went from 1,205 top-level keys to 109 (91% gone) in one write; a real single trade/cycle can
# never remove this many top-level state keys at once. 0.3 (70%+ of all keys vanishing) is well
# above any plausible single-cycle change.
_WHOLE_FILE_MIN_KEYS_FOR_CHECK = 50    # below this, the file is too small for ratio-based collapse
                                        # detection to mean anything -- skip the check entirely
_WHOLE_FILE_COLLAPSE_RATIO = 0.3       # new key-count below 30% of current is blocked


def _whole_file_collapse_check(new_data: dict, cur_on_disk: dict):
    cur_n = len(cur_on_disk)
    new_n = len(new_data)
    if cur_n < _WHOLE_FILE_MIN_KEYS_FOR_CHECK:
        return
    if new_n < cur_n * _WHOLE_FILE_COLLAPSE_RATIO:
        side_path = LOCAL_STATE_FILE + f".BLOCKED_WHOLE_FILE_COLLAPSE_{int(time.time())}.json"
        try:
            with open(side_path, "w", encoding="utf-8") as f:
                json.dump(new_data, f)
        except OSError:
            side_path = "(could not even write the side file)"
        raise StateShrinkGuardError(
            f"refused to save: whole file would shrink from {cur_n} top-level keys to {new_n} "
            f"({cur_n - new_n} lost, below {_WHOLE_FILE_COLLAPSE_RATIO:.0%} of current key count). "
            f"Live file left untouched. The blocked write was saved to {side_path} for inspection, "
            f"not applied."
        )


class StateShrinkGuardError(RuntimeError):
    """Raised when a save would collapse paper_closed_positions (or another guarded
    history-bearing key, or the whole file's key count) to a small fraction of its current
    size. Callers should treat this exactly like any other failed save (the live file is left
    untouched, same as a PermissionError that exhausts its retries) -- NOT silently swallowed,
    NOT retried in a loop that could eventually succeed by chance against a real external
    overwrite."""


class StateWriteExhausted(PermissionError):
    """8 Dec 2026 (Claude): raised by _local_save_all() only after the os.replace() retry
    window (see its own 29 Nov / 8 Dec comments) is exhausted TWICE in a row (~24s total of a
    real external lock on the state file, e.g. AV scan / OneDrive sync on Ali's PC). A
    PermissionError subclass on purpose: anything already written to catch a bare
    PermissionError around a save call keeps working unchanged. The live on-disk file is left
    untouched (same guarantee as StateShrinkGuardError above), and the in-memory _LOCAL_CACHE
    is NOT updated for this write, since reads never trust the cache for correctness (see
    _local_load_all's 6 Nov 2026 comment) and updating it here would make this process believe
    an update that never actually reached disk."""


def _shrink_guard_check(new_data: dict, path: str = None):
    target = path or LOCAL_STATE_FILE
    try:
        cur_on_disk = _local_read_file(target)
    except Exception:
        return  # can't check against an unreadable file; don't block on top of that
    _whole_file_collapse_check(new_data, cur_on_disk)
    for key in _SHRINK_GUARD_KEYS:
        cur_val = cur_on_disk.get(key)
        new_val = new_data.get(key)
        cur_len = len(cur_val) if isinstance(cur_val, (list, dict)) else None
        new_len = len(new_val) if isinstance(new_val, (list, dict)) else (0 if new_val is None else None)
        if cur_len is None or new_len is None:
            continue
        drop = cur_len - new_len
        if drop < _SHRINK_GUARD_MIN_ABS_DROP:
            continue
        if cur_len > 0 and new_len < cur_len * _SHRINK_GUARD_MIN_RATIO:
            side_path = target + f".BLOCKED_SHRINK_{int(time.time())}.json"
            try:
                with open(side_path, "w", encoding="utf-8") as f:
                    json.dump(new_data, f)
            except OSError:
                side_path = "(could not even write the side file)"
            raise StateShrinkGuardError(
                f"refused to save: key {key!r} would shrink from {cur_len} to {new_len} "
                f"entries ({drop} lost, below {_SHRINK_GUARD_MIN_RATIO:.0%} of current). "
                f"Live file left untouched. The blocked write was saved to {side_path} "
                f"for inspection, not applied."
            )


def _local_save_all(data: dict, path: str = None):
    # 2 Dec 2026: path param added for COLD_STATE_FILE support. None of _SHRINK_GUARD_KEYS or the
    # whole-file-collapse check's assumptions apply to the cold file (it never holds any of those
    # keys, and its own key count is unrelated to the hot file's), so the shrink guard is skipped
    # entirely for any non-default path -- it only ever existed to protect real trading-state keys,
    # all of which stay in LOCAL_STATE_FILE.
    target = path or LOCAL_STATE_FILE
    if target == LOCAL_STATE_FILE:
        _shrink_guard_check(data, target)
    directory = os.path.dirname(os.path.abspath(target))
    fd, tmp = tempfile.mkstemp(prefix=".gem_state_", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        # 29 Nov 2026 (Claude, found live): a real poll-fast crash on Ali's PC showed this
        # PermissionError surviving the full original window (40 x 50ms = 2s) -- something
        # (AV scan / OneDrive sync) held the file locked longer than 2s straight, and nothing
        # above this in scheduler.py's _safe() catches a bare PermissionError, so it killed the
        # whole poll-fast process (exit=1) instead of just skipping one write. Widened to a much
        # more patient window (up to ~12s total, backing off) since this is a transient external
        # lock, not data corruption -- still raises if genuinely stuck past that.
        #
        # 8 Dec 2026 (Claude, real incident -- Ali's 3 open items after the Dec 2-4 funded loss):
        # pulled the real fast_watch.log history and found one of the 7 real retry events on
        # record succeeded on attempt 60/60 -- i.e. this already came within ~0.1-0.5s of
        # exhausting the window and crashing the whole process for real, on a genuine, not
        # hypothetical, run. A bigger number only pushes the same cliff out, it doesn't remove
        # it, and nothing upstream of this function catches a bare PermissionError (same gap the
        # 29 Nov fix already found), so exhausting it always took the entire process down with it
        # -- fast_watch, poll-fast, or shadow sim alike, whichever one happened to be writing.
        # Reads already never trust _LOCAL_CACHE for correctness (see the 6 Nov 2026 comment on
        # _local_load_all) -- they always re-read the file fresh -- so a failed write must NOT
        # update _LOCAL_CACHE: doing so would let this process believe an update it never actually
        # put on disk, directly reintroducing the stale-cache bug the 6 Nov fix removed.
        #
        # Fix: one full extra attempt, from a fresh tempfile, after the first ~12s window is
        # exhausted (an external lock outlasting 12s straight is rare; outlasting ~12s plus one
        # more full pass is far rarer still, and the cost of one more attempt is negligible next
        # to a full process crash-and-15s-restart). Only if that second pass also fails do we
        # raise -- as a distinct StateWriteExhausted (still a PermissionError, so nothing that
        # already catches PermissionError here needs to change) so a caller could choose to catch
        # it narrowly later; today it still propagates and the .bat restart loop is the final
        # safety net, same as before this fix, just reached far less often.
        def _attempt_replace_window(tmp_path: str, target_path: str, max_attempts: int = 60) -> bool:
            _delay = 0.05
            for attempt in range(max_attempts):
                try:
                    os.replace(tmp_path, target_path)
                    if attempt > 0:
                        print(f"[state] os.replace succeeded on retry (attempt {attempt + 1}/{max_attempts}) "
                              f"for {target_path!r}", flush=True)
                    return True
                except PermissionError:
                    if attempt == max_attempts - 1:
                        return False
                    time.sleep(_delay)
                    _delay = min(_delay * 1.15, 0.5)
            return False

        if not _attempt_replace_window(tmp, target):
            print(f"[state] os.replace FAILED after 60 retries (~12s) for {target!r} -- "
                  f"trying one more full window from a fresh tempfile before giving up", flush=True)
            fd2, tmp2 = tempfile.mkstemp(prefix=".gem_state_", suffix=".tmp", dir=directory)
            try:
                with os.fdopen(fd2, "w") as f2:
                    json.dump(data, f2)
                    f2.flush()
                    os.fsync(f2.fileno())
                with contextlib.suppress(OSError):
                    os.unlink(tmp)  # first tempfile is now orphaned; the second one is in play
                tmp = tmp2
                if not _attempt_replace_window(tmp, target):
                    print(f"[state] os.replace FAILED after a second full ~12s window for {target!r} "
                          f"-- giving up, raising StateWriteExhausted", flush=True)
                    raise StateWriteExhausted(
                        f"{target!r} stayed locked across two full ~12s retry windows (~24s total)"
                    )
            except Exception:
                # covers both: the json.dump/fsync above failing, and StateWriteExhausted raised
                # just above -- tmp2 is orphaned (os.replace never consumed it) in either case.
                with contextlib.suppress(OSError):
                    os.unlink(tmp2)
                raise
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    if target == LOCAL_STATE_FILE:
        _LOCAL_CACHE.update(path=LOCAL_STATE_FILE, sig=_local_sig(LOCAL_STATE_FILE), data=data)


def _local_get(key: str):
    # 6 Nov 2026 (Ali, found live): this used to read via _local_load_all() with NO lock at all --
    # only writers took _local_file_lock(). Now takes the same lock writers do. Safe to call from
    # inside an already-locked write (e.g. phase_target.check()'s _mutate(d) calling
    # combined_equity() -> ... -> get_value() while atomic_update() already holds the lock for
    # this same process) because _local_file_lock() is reentrant per-thread (see its own comment
    # above): the nested call just tracks depth and reuses the outer lock rather than deadlocking.
    # Against a genuinely separate OS process, this read now always waits for that process's write
    # to finish (or vice versa) instead of landing mid os.replace().
    #
    # 2 Dec 2026: a COLD_KEYS member now reads from COLD_STATE_FILE under ITS OWN separate lock --
    # never the hot file's lock -- so a slow/contended cold read can no longer block a hot read (or
    # vice versa). Every other key is completely unaffected: same file, same lock, same behavior.
    #
    # One-time migration runs here (before the branch below) so a process whose very first local-
    # state access happens to be a cold-key read still finds that key's existing real data, instead
    # of seeing an empty cold file because migration hadn't run yet.
    if not _COLD_MIGRATION_DONE:
        _migrate_cold_keys_once()
    if _is_cold_key(key):
        with _local_file_lock(path=_cold_state_file()):
            return copy.deepcopy(_local_read_file(_cold_state_file()).get(key))
    with _local_file_lock():
        return copy.deepcopy(_local_load_all().get(key))


def _local_set(key: str, value) -> bool:
    # 2 Dec 2026: same cold/hot split as _local_get() above, same reasoning -- a cold-key write
    # takes only the cold file's lock and rewrites only the (now much smaller) cold file, never
    # touching or waiting on the hot file at all. Same one-time migration trigger as _local_get().
    if not _COLD_MIGRATION_DONE:
        _migrate_cold_keys_once()
    if _is_cold_key(key):
        with _local_file_lock(path=_cold_state_file()):
            data = dict(_local_read_file(_cold_state_file()))
            data[key] = value
            _local_save_all(data, path=_cold_state_file())
        return True
    with _local_file_lock():
        data = dict(_local_read_file())          # always start from the newest file contents
        data[key] = value
        _local_save_all(data)
    return True


_COLD_MIGRATION_DONE = False


def _migrate_cold_keys_once():
    """2 Dec 2026: one-time move of any COLD_KEYS member already sitting in the live hot file
    (LOCAL_STATE_FILE) into COLD_STATE_FILE, so existing data (today's real trend_terms_v1,
    launch_archive, etc.) is carried over automatically -- nobody has to manually export/import
    anything, and nothing is lost.

    Safety:
    - Takes BOTH locks (hot then cold, always in that order, to avoid any possible lock-ordering
      deadlock against a future caller that might one day need both) for the whole move, so no
      other process can read a half-migrated state in between.
    - Pure move: writes each cold key into the cold file, then removes it from the hot file, in the
      same locked section -- a key is never briefly duplicated-and-then-vanished in a way a crash
      mid-way could lose data (a crash before the hot-file rewrite leaves the key safely in BOTH
      files, which is harmless -- the cold file wins per the guard below -- rather than in neither).
    - Idempotent and safe across concurrent processes: guarded by a module-level flag AND an
      on-disk marker file, so even if several real processes (worker_fast_watch.py, scheduler.py,
      etc.) all start at once after this patch ships, only the first one to win the hot-file lock
      actually performs the move; every other process sees the marker (or finds no cold keys left
      in the hot file) and does nothing.
    - Never touches any key outside COLD_KEYS -- every trading-state key in the hot file is left
      byte-for-byte as it was.
    - If the cold file somehow already has a newer/different value for a key than the hot file at
      migration time (shouldn't happen on a first run, but guarded anyway), the COLD file's value
      wins and is treated as authoritative, since it would only exist there if a previous migration
      attempt partially completed."""
    global _COLD_MIGRATION_DONE
    if _COLD_MIGRATION_DONE:
        return
    marker = _cold_state_file() + ".migrated"
    if os.path.exists(marker):
        _COLD_MIGRATION_DONE = True
        return
    with _local_file_lock():  # hot lock first
        hot_data = dict(_local_read_file())
        to_move = {k: v for k, v in hot_data.items() if k in COLD_KEYS}
        if not to_move:
            # Nothing to migrate (fresh install, or a previous run already moved everything) --
            # still write the marker so future startups skip this check instantly.
            with contextlib.suppress(OSError):
                with open(marker, "w", encoding="utf-8") as f:
                    f.write(f"no cold keys present in hot file at {time.time()}\n")
            _COLD_MIGRATION_DONE = True
            return
        with _local_file_lock(path=_cold_state_file()):
            cold_data = dict(_local_read_file(_cold_state_file()))
            for k, v in to_move.items():
                if k not in cold_data:        # cold file wins if it already has a value
                    cold_data[k] = v
            _local_save_all(cold_data, path=_cold_state_file())
        # Only remove from the hot file AFTER the cold file write above has succeeded.
        remaining_hot = {k: v for k, v in hot_data.items() if k not in COLD_KEYS}
        _local_save_all(remaining_hot)
        with contextlib.suppress(OSError):
            with open(marker, "w", encoding="utf-8") as f:
                f.write(f"migrated {len(to_move)} cold keys at {time.time()}: "
                        f"{sorted(to_move.keys())}\n")
    _COLD_MIGRATION_DONE = True


def atomic_update(key: str, fn):
    """6 Nov 2026 (Ali, found live via a repeating 'PermissionError: [WinError 5] Access is
    denied' crashing executor/phase_target.py's check() on Ali's PC, dozens of times over several
    hours, plus a confirmed lost-update race under concurrent load in an isolated test): get_value()
    and set_value() each take the file lock separately, so a read-modify-write sequence spanning
    both (read old value, compute a new one, write it back -- exactly what phase_target.check() and
    several similar functions do) is NOT atomic across two processes. Two processes doing this at
    once can both read the same old value, both compute their own new value from it, and the second
    write silently clobbers the first (confirmed: 6 threads x100 increments each landed at 100 final,
    not 600, with zero errors -- a classic lost-update race, not a crash). On Windows this can also
    surface as the PermissionError seen live, when a second process's os.replace() collides with the
    first's write mid-flight.

    atomic_update holds ONE _local_file_lock() across the whole read+modify+write, so two processes
    can never interleave on the same key. fn receives the key's current value (or None if unset) and
    must return the new value to store. Verified in isolation: 6 threads x100 calls -> exactly 600
    (zero lost updates); 5 real separate OS subprocesses x80 calls each -> exactly 400 (zero lost
    updates, zero errors), both run against this exact function before it was wired into anything.

    Only local_json uses real cross-process file locking at all (Upstash's REST calls are already
    atomic server-side per request), so this is a no-op passthrough on that backend -- callers that
    want this guarantee on Upstash too would need a different mechanism, not added here since
    nothing currently needs it there.

    2 Dec 2026: no current caller targets a COLD_KEYS member with this function (checked directly:
    every real caller is trading-state -- phase_target, cascade/ladder checks, position math), but
    routed correctly here anyway rather than silently writing a cold key into the wrong file if that
    ever changes."""
    if backend() == "upstash":
        cur = get_value(key)
        new = fn(cur)
        set_value(key, new)
        return new
    if not _COLD_MIGRATION_DONE:
        _migrate_cold_keys_once()
    target = _cold_state_file() if _is_cold_key(key) else LOCAL_STATE_FILE
    with _local_file_lock(path=target):
        data = dict(_local_read_file(target))
        cur = data.get(key)
        new = fn(cur)
        data[key] = new
        _local_save_all(data, path=target)
    if target == LOCAL_STATE_FILE:
        _LOCAL_CACHE.update(path=LOCAL_STATE_FILE, sig=_local_sig(LOCAL_STATE_FILE), data=data)
    return new


def atomic_multi_update(updates: dict):
    """6 Nov 2026 (Ali, same investigation as atomic_update() above): found a second, related gap
    after the phase_target.py fix -- executor/paper_ledger.py's trade-close paths (and a few spots
    in executor/books.py) write TWO related keys as separate set_value() calls each time a trade
    closes (OPEN_KEY then CLOSED_KEY; a bust/cashout record then BOOKS_KEY), guarded only by
    _OPEN_LOCK, a plain threading.RLock() that -- as paper_ledger.py's own comment at the top of
    the file already says -- does nothing across separate OS processes (scheduler.py's spawned
    subprocess and worker_fast_watch.py both read/write this state independently). A reader (like
    books.realized_pnl(), which reads the closed-trade rows) landing between those two writes sees
    a trade that vanished from OPEN_KEY but hasn't appeared in CLOSED_KEY yet (or vice versa) --
    confirmed live: Ali's own combined_equity() readings were flickering between the correct value
    and a wildly wrong one (e.g. $377.19 vs $77.19, a ~$300 swing) checked seconds apart, with no
    error raised either time, exactly the fingerprint of a multi-key torn read.

    This function applies several key writes as ONE locked read+modify+write, so no reader using
    atomic_update()/atomic_update()-style single-key reads can ever observe a half-applied version
    of a multi-key transaction. updates is {key: new_value}; every key listed is written together
    or (on a timeout) not at all -- never some-but-not-others. Verified in isolation before being
    wired into any live file: 3 real separate OS subprocesses, each repeatedly writing two related
    keys that must always sum to one known-correct total, hammered against a concurrent reader
    checking both keys together -- the OLD pattern (two separate set_value() calls) produced wrong
    reads on 604 of 966 checks (62.5%); the SAME test against atomic_multi_update produced 0 wrong
    reads out of 1,406 checks.

    Same backend split as atomic_update(): local_json gets the real lock; upstash (whose REST
    calls are already atomic per-request, but not across the two of them together) falls back to
    sequential set_value() calls, since nothing currently depends on true multi-key atomicity on
    that backend.

    2 Dec 2026: every real caller writes only trading-state keys together (OPEN_KEY+CLOSED_KEY,
    etc.) -- none mix in a COLD_KEYS member. If one ever did, this splits the updates by target
    file and locks/writes each file once, so a cold key never ends up written into the hot file (or
    vice versa); the two files are still updated as two separate atomic groups, not one combined
    transaction across both, since nothing today needs cross-file atomicity."""
    if backend() == "upstash":
        for k, v in updates.items():
            set_value(k, v)
        return
    if not _COLD_MIGRATION_DONE:
        _migrate_cold_keys_once()
    hot_updates = {k: v for k, v in updates.items() if not _is_cold_key(k)}
    cold_updates = {k: v for k, v in updates.items() if _is_cold_key(k)}
    if hot_updates:
        with _local_file_lock():
            data = dict(_local_read_file())
            data.update(hot_updates)
            _local_save_all(data)
        _LOCAL_CACHE.update(path=LOCAL_STATE_FILE, sig=_local_sig(LOCAL_STATE_FILE), data=data)
    if cold_updates:
        with _local_file_lock(path=_cold_state_file()):
            data = dict(_local_read_file(_cold_state_file()))
            data.update(cold_updates)
            _local_save_all(data, path=_cold_state_file())


def atomic_multi_fn(keys, fn):
    """6 Nov 2026 (Ali): atomic_multi_update(updates) above closes the "two separate writes" gap,
    but found a SECOND gap right after wiring it in and testing against real concurrent writers:
    if the CALLER computes its new values (e.g. CLOSED_KEY's new list = old list + this new row)
    by reading the old value BEFORE taking the lock, two concurrent callers can both read the same
    old list, both compute their own "old list + my row", and whichever writes last wins -- the
    other's row is silently gone, even though the write itself is now atomic. Confirmed live in an
    isolated test: 6 real OS subprocesses doing 322 real open+close cycles between them, using
    atomic_multi_update() exactly as first wired in, left only 71 of those 322 closed trades
    actually present in CLOSED_KEY afterward -- a lost-update race, just moved one level up from
    where atomic_update() first found it.

    atomic_multi_fn fixes this by computing the new values INSIDE the lock: fn receives a dict of
    {key: current_value_or_None} for every key in `keys`, read under the lock, and must return the
    dict of {key: new_value} to write -- also under the same lock, so no other process can read or
    write any of those keys in between. Verified in isolation before being wired into any live
    file: same 6-subprocess, 322-real-close test as above, rebuilt on this function -- 322 claimed
    closes, 322 survivors in CLOSED_KEY, 0 lost.

    2 Dec 2026: every real caller passes only trading-state keys (confirmed: open/closed-position
    pairs, books keys). If `keys` is ever all-cold or all-hot, this still routes to the right single
    file. A genuine MIX of cold and hot keys in one call isn't supported (would need true two-file
    atomicity nothing currently needs) and raises clearly instead of silently doing the wrong
    thing -- add real cross-file support here first if a future caller needs that."""
    if backend() == "upstash":
        cur = {k: get_value(k) for k in keys}
        new = fn(cur)
        for k, v in new.items():
            set_value(k, v)
        return new
    if not _COLD_MIGRATION_DONE:
        _migrate_cold_keys_once()
    is_cold = [_is_cold_key(k) for k in keys]
    if any(is_cold) and not all(is_cold):
        raise ValueError(
            f"atomic_multi_fn: keys mix COLD_KEYS and hot keys ({keys!r}) -- not supported, "
            f"would need real cross-file atomicity. Split into two calls or add that support."
        )
    target = _cold_state_file() if (is_cold and is_cold[0]) else LOCAL_STATE_FILE
    with _local_file_lock(path=target):
        data = dict(_local_read_file(target))
        cur = {k: data.get(k) for k in keys}
        new = fn(cur)
        data.update(new)
        _local_save_all(data, path=target)
    if target == LOCAL_STATE_FILE:
        _LOCAL_CACHE.update(path=LOCAL_STATE_FILE, sig=_local_sig(LOCAL_STATE_FILE), data=data)
    return new


# Checklist 5.4 (Sept 30 2026): per-process count of state commands, so each
# runner can report its real Upstash usage rate in its heartbeat note.
COMMAND_COUNTER = {"n": 0, "since": time.time()}


def _count(n: int = 1):
    COMMAND_COUNTER["n"] += n


def commands_per_minute() -> float:
    mins = max(1.0, (time.time() - COMMAND_COUNTER["since"]) / 60.0)   # no inflated rate at start-up
    return COMMAND_COUNTER["n"] / mins


# Oct 5 2026: short-TTL read cache (Upstash backend only). Measured with a
# counting fake Upstash: an idle fast-watch tick cost 10 commands (the same
# key read up to 4x inside one tick) and a dashboard refresh cost 25. The
# cache holds the raw JSON string and re-decodes on every hit, so callers
# that mutate what they read can never corrupt it. Writes go through to the
# cache, so a process always sees its own writes. Cross-process staleness is
# bounded by the TTL (default 20 s; STATE_READ_CACHE_TTL_SECONDS=0 turns the
# cache off). Failed calls are never cached.
_READ_CACHE: dict = {}


def _cache_ttl() -> float:
    try:
        return max(0.0, float(os.environ.get("STATE_READ_CACHE_TTL_SECONDS", "20")))
    except ValueError:
        return 20.0


def _decode(raw):
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def get_value(key: str):
    if backend() == "upstash":
        ttl = _cache_ttl()
        if ttl > 0:
            hit = _READ_CACHE.get(key)
            if hit is not None and time.time() - hit[0] < ttl:
                return _decode(hit[1])
        _count()
        ok, raw = _upstash_get_raw_ex(key)
        if ok and ttl > 0:
            _READ_CACHE[key] = (time.time(), raw)
        return _decode(raw)
    _count()
    return _local_get(key)


def get_values(keys: List[str]) -> dict:
    """Batch version of get_value() -- returns {key: decoded_value_or_None}.
    Uses one pipelined Upstash call instead of len(keys) separate ones (see
    _upstash_get_many_raw_ex's docstring). Cached keys are served from the
    read cache; only the rest go to Upstash. The command counter counts every
    key in the pipeline (Upstash bills one command per key)."""
    if backend() == "upstash":
        ttl = _cache_ttl()
        now = time.time()
        raw_map, missing = {}, []
        for k in keys:
            hit = _READ_CACHE.get(k) if ttl > 0 else None
            if hit is not None and now - hit[0] < ttl:
                raw_map[k] = hit[1]
            else:
                missing.append(k)
        if missing:
            _count(len(missing))
            ok, fetched = _upstash_get_many_raw_ex(missing)
            for k, raw in fetched.items():
                raw_map[k] = raw
                if ok and ttl > 0:
                    _READ_CACHE[k] = (now, raw)
        return {k: _decode(raw_map.get(k)) for k in keys}
    _count()
    # 6 Nov 2026 (Ali): same unlocked-read gap as _local_get() above -- this used to call
    # _local_load_all() directly with no lock. Now locked (reentrant-safe) for the same reason.
    #
    # 2 Dec 2026: split by COLD_KEYS same as _local_get() -- a batch that asks for a mix of hot and
    # cold keys now takes each file's lock separately (never both at once from a bare call like
    # this), reads each once, and merges the results. A batch of all-hot keys (the common case)
    # costs exactly what it did before -- one hot-file lock, one read.
    if not _COLD_MIGRATION_DONE:
        _migrate_cold_keys_once()
    hot_keys = [k for k in keys if not _is_cold_key(k)]
    cold_keys_req = [k for k in keys if _is_cold_key(k)]
    out = {}
    if hot_keys:
        with _local_file_lock():
            data = _local_load_all()
            out.update({k: copy.deepcopy(data.get(k)) for k in hot_keys})
    if cold_keys_req:
        with _local_file_lock(path=_cold_state_file()):
            data = _local_read_file(_cold_state_file())
            out.update({k: copy.deepcopy(data.get(k)) for k in cold_keys_req})
    return out


def set_value(key: str, value) -> bool:
    _count()
    encoded = json.dumps(value)
    if backend() == "upstash":
        ok = _upstash_set_raw(key, encoded)
        if ok and _cache_ttl() > 0:
            _READ_CACHE[key] = (time.time(), encoded)
        else:
            _READ_CACHE.pop(key, None)
        return ok
    return _local_set(key, value)


# --- Layer 6: wallet holdings snapshot ---

def save_snapshot(held_assets: list):
    set_value("wallet_snapshot_latest", {"ts": time.time(), "assets": held_assets})


def last_snapshot():
    return get_value("wallet_snapshot_latest")


def held_token_addresses() -> set:
    snap = last_snapshot()
    if not snap:
        return set()
    tokens = set()
    for a in snap.get("assets", []):
        addr = (a.get("asset", {}) or {}).get("contracts_balances") or (a.get("asset", {}) or {}).get("symbol")
        if addr:
            tokens.add(addr)
    return tokens


# --- Layer 8: rolling market-cap history per token ---

def record_mc_point(token: str, mc_usd: float, ts: Optional[float] = None):
    ts = ts if ts is not None else time.time()
    key = f"mc_history:{token}"
    history = get_value(key) or []
    history.append([ts, mc_usd])
    cutoff = time.time() - MC_HISTORY_MAX_AGE_SECONDS
    history = [p for p in history if p[0] >= cutoff][-MC_HISTORY_MAX_POINTS:]
    set_value(key, history)


def get_mc_history(token: str) -> List[Tuple[float, float]]:
    return [(p[0], p[1]) for p in (get_value(f"mc_history:{token}") or [])]


# --- Holder-count history per token (Sept 25, 2026) -- real wiring for
# Layer 0/0b's holder_growth_rate_per_hr signal, which was previously
# hardcoded to None everywhere (see layers/layer0_scoring.py's
# compute_holder_growth_rate_per_hr) -- 20% of every score's total weight
# was a fixed placeholder, not real per-token data, on every chain. Same
# append-only capped-list pattern as record_mc_point/get_mc_history above,
# just keyed on holder count instead of market cap -- deliberately generic
# (works for any chain that can supply a current holder count).
HOLDER_HISTORY_MAX_POINTS = 20
HOLDER_HISTORY_MAX_AGE_SECONDS = 2 * 60 * 60  # matches MC_HISTORY_MAX_AGE_SECONDS


def record_holder_point(token: str, holder_count: float, ts: Optional[float] = None):
    ts = ts if ts is not None else time.time()
    key = f"holder_history:{token}"
    history = get_value(key) or []
    history.append([ts, holder_count])
    cutoff = time.time() - HOLDER_HISTORY_MAX_AGE_SECONDS
    history = [p for p in history if p[0] >= cutoff][-HOLDER_HISTORY_MAX_POINTS:]
    set_value(key, history)


def get_holder_history(token: str) -> List[Tuple[float, float]]:
    return [(p[0], p[1]) for p in (get_value(f"holder_history:{token}") or [])]


# --- Deployer track record -- self-built reputation from OUR OWN closed
# trades (Sept 30 2026, Ali: "build that and also do that vice versa on if
# any of my trade made loss or the developer rugged to add that in that
# list to blacklist this developer and avoid coins launched from him").
#
# Keyed by deployer wallet address. Every entry here comes from a position
# THIS system actually opened and closed -- never an external/unverified
# claim about a wallet's history -- so "trusted"/"blacklisted" only ever
# reflects a wallet we've directly traded against and watched the real
# outcome of (see executor/position_state.py's close_position, which
# writes here automatically on every close that resolves a deployer wallet
# and a priced P&L). Same append-only capped-list pattern as
# mc_history/holder_history above.
DEPLOYER_HISTORY_MAX_POINTS = 50
DEPLOYER_BLACKLIST_RUG_THRESHOLD = 1  # any single confirmed rug is enough -- zero tolerance
DEPLOYER_TRUST_MIN_WINS = 2  # need repeat proof, not one lucky trade


def record_deployer_outcome(deployer_wallet: str, token: str, chain: str,
                             outcome: str, pnl_usd: Optional[float], ts: Optional[float] = None):
    """outcome: 'win' | 'loss' | 'rug'. 'rug' means Layer 6's own
    exit-risk detector fired a defensive sell on a position this deployer's
    token was behind (see defensive_sell.py) -- a directly observed event,
    not a guess."""
    ts = ts if ts is not None else time.time()
    key = f"deployer_history:{deployer_wallet}"
    history = get_value(key) or []
    history.append({"ts": ts, "token": token, "chain": chain, "outcome": outcome,
                     "pnl_usd": pnl_usd})
    history = history[-DEPLOYER_HISTORY_MAX_POINTS:]
    set_value(key, history)


def get_deployer_history(deployer_wallet: str) -> List[dict]:
    return get_value(f"deployer_history:{deployer_wallet}") or []


def get_deployer_reputation(deployer_wallet: str) -> dict:
    """Summarizes get_deployer_history into wins/losses/rugs/net P&L plus a
    tier label:
      - 'blacklisted': >=1 confirmed rug against us. Zero tolerance -- a rug
        here means our own Layer 6 exit-risk detector already fired a real
        defensive sell against this exact wallet, so one is enough.
      - 'trusted': zero rugs, 2+ real wins, net positive P&L -- repeat
        proof, not a single lucky trade.
      - 'neutral': not enough data yet, or a mixed record that clears
        neither bar.
    """
    history = get_deployer_history(deployer_wallet)
    wins = sum(1 for h in history if h.get("outcome") == "win")
    losses = sum(1 for h in history if h.get("outcome") == "loss")
    rugs = sum(1 for h in history if h.get("outcome") == "rug")
    net_pnl_usd = sum((h.get("pnl_usd") or 0.0) for h in history)
    if rugs >= DEPLOYER_BLACKLIST_RUG_THRESHOLD:
        tier = "blacklisted"
    elif rugs == 0 and wins >= DEPLOYER_TRUST_MIN_WINS and net_pnl_usd > 0:
        tier = "trusted"
    else:
        tier = "neutral"
    return {"wallet": deployer_wallet, "wins": wins, "losses": losses, "rugs": rugs,
            "net_pnl_usd": net_pnl_usd, "sample_size": len(history), "tier": tier}


def is_deployer_blacklisted(deployer_wallet: Optional[str]) -> bool:
    if not deployer_wallet:
        return False
    return get_deployer_reputation(deployer_wallet)["tier"] == "blacklisted"


def is_deployer_trusted(deployer_wallet: Optional[str]) -> bool:
    if not deployer_wallet:
        return False
    return get_deployer_reputation(deployer_wallet)["tier"] == "trusted"


# ---------------------------------------------------------------------------
# MadeOnSol daily call budget -- added Sept 25 2026, real production bug
# caught live: Ali's BASIC-tier key has a real, confirmed 200-calls/day cap
# ("Daily rate limit exceeded -- 200/day for BASIC tier. Resets at midnight
# UTC.", seen live running backtest.py). Layer 1 (poll-fast.yml, every 10
# min, 1 real MadeOnSol call/cycle after chain_for_cycle's alternation) is
# ~144 calls/day on its own. Layer 8's deep-scoring (poll-slow.yml, every 20
# min, up to LAYER8_MAX_DEEP_SCORES_PER_SLOW_CYCLE=3 tokens/chain * 3 calls
# each * up to 2 chains) can burst as high as 18 calls/cycle -- worst case,
# fully saturated every cycle, that alone is ~1296 calls/day. Extending cron
# cadence alone doesn't cap this (alert volume is bursty, not steady), so
# this is a real per-day budget gate every MadeOnSol-calling function checks
# before spending calls, not a guess based on timing.
#
# Bucketed by UTC calendar day to match MadeOnSol's own stated reset time
# exactly (confirmed live: "Resets at midnight UTC") -- so this tracker's
# reset always lines up with the real one, not an approximation.
# ---------------------------------------------------------------------------
MADEONSOL_DAILY_BUDGET = 190  # safety margin under the real, confirmed 200/day BASIC-tier cap


def _madeonsol_budget_key() -> str:
    day = time.strftime("%Y-%m-%d", time.gmtime())
    return f"madeonsol_calls:{day}"


def record_madeonsol_calls(n: int = 1):
    """Call once per REAL MadeOnSol HTTP request actually sent (success or
    failure -- a rejected/errored call still counts against the real quota,
    same as any other API rate limit)."""
    key = _madeonsol_budget_key()
    count = get_value(key) or 0
    set_value(key, count + n)


def madeonsol_calls_today() -> int:
    return get_value(_madeonsol_budget_key()) or 0


def madeonsol_budget_remaining() -> int:
    return max(0, MADEONSOL_DAILY_BUDGET - madeonsol_calls_today())


# --- MadeOnSol pacing (Sept 30 2026, checklist 5.7) ---
# REAL finding: by 12:37 UTC 160 of 190 calls were gone. One PC cycle uses
# ~7 calls and the job runs every 15 minutes (~670 calls wanted/day), so the
# budget ran out by mid-day and Layers 1/2/8/9 went blind until 00:00 UTC.
# The fix spreads the budget over the whole UTC day:
#   - ROUTINE calls (Layer 1 deployer alerts, Layer 2+9 wallet feed) may use
#     at most MADEONSOL_ROUTINE_SHARE of the budget, released evenly hour by
#     hour -- a routine scan skipped now just runs on a later cycle.
#   - PRIORITY calls (deep-scoring a real candidate) may use the whole budget
#     and run up to MADEONSOL_PRIORITY_LEAD_HOURS ahead of the even pace, so a
#     real candidate is almost never refused.
MADEONSOL_ROUTINE_SHARE = 0.5
MADEONSOL_PRIORITY_LEAD_HOURS = 2


def _madeonsol_routine_key() -> str:
    return f"madeonsol_routine_calls:{time.strftime('%Y-%m-%d', time.gmtime())}"


def _day_fraction_with_current_hour(now: Optional[float] = None) -> float:
    now = now if now is not None else time.time()
    secs = now % 86400
    return min(1.0, (int(secs // 3600) + 1) / 24.0)


def madeonsol_can_spend(n: int, priority: bool = False, now: Optional[float] = None) -> bool:
    """True if spending n MadeOnSol calls now stays inside the paced budget."""
    used = madeonsol_calls_today()
    if used + n > MADEONSOL_DAILY_BUDGET:
        return False
    frac = _day_fraction_with_current_hour(now)
    if priority:
        allowance = MADEONSOL_DAILY_BUDGET * min(1.0, frac + MADEONSOL_PRIORITY_LEAD_HOURS / 24.0)
        return used + n <= allowance
    routine_used = get_value(_madeonsol_routine_key()) or 0
    return routine_used + n <= MADEONSOL_DAILY_BUDGET * MADEONSOL_ROUTINE_SHARE * frac


def record_madeonsol_routine_calls(n: int = 1):
    """Counts n routine calls against BOTH the routine share and the total."""
    key = _madeonsol_routine_key()
    set_value(key, (get_value(key) or 0) + n)
    record_madeonsol_calls(n)


def madeonsol_pacing_status(now: Optional[float] = None) -> dict:
    frac = _day_fraction_with_current_hour(now)
    return {"used": madeonsol_calls_today(), "budget": MADEONSOL_DAILY_BUDGET,
            "routine_used": get_value(_madeonsol_routine_key()) or 0,
            "routine_allowance_now": int(MADEONSOL_DAILY_BUDGET * MADEONSOL_ROUTINE_SHARE * frac),
            "priority_allowance_now": int(MADEONSOL_DAILY_BUDGET * min(1.0, frac + MADEONSOL_PRIORITY_LEAD_HOURS / 24.0))}


# --- Layer 7: rolling alert-event log, for cross-layer correlation
# (Ali, Sept 23 2026: wired tonight). One list per TOKEN (not global) so a
# busy cycle across many tokens doesn't force scanning one huge shared list
# -- same sharding choice as mc_history above. Capped on both age and count,
# same two-sided cap pattern as record_mc_point, since a token that alerts
# constantly (e.g. a MEGA-ALERT feedback loop) shouldn't grow this key
# without bound. ---
ALERT_EVENT_MAX_AGE_SECONDS = 3600  # matches layer7_correlation.CORRELATION_WINDOW's upper bound
ALERT_EVENT_MAX_PER_TOKEN = 20


def log_alert_event(token: str, layer: str, ts: Optional[float] = None):
    ts = ts if ts is not None else time.time()
    key = f"alert_events:{token}"
    events = get_value(key) or []
    events.append([ts, layer])
    cutoff = time.time() - ALERT_EVENT_MAX_AGE_SECONDS
    events = [e for e in events if e[0] >= cutoff][-ALERT_EVENT_MAX_PER_TOKEN:]
    set_value(key, events)


def get_recent_alert_events(token: str) -> List[Tuple[float, str]]:
    cutoff = time.time() - ALERT_EVENT_MAX_AGE_SECONDS
    return [(e[0], e[1]) for e in (get_value(f"alert_events:{token}") or []) if e[0] >= cutoff]


# --- Dashboard: global rolling feed of full alert content (Ali, Sept 23
# 2026 -- "the dashboard should show the entire view... alerts coming").
# Separate from alert_events above on purpose: alert_events is per-TOKEN
# and stores only (ts, layer) for Layer 7's correlation math; this is one
# GLOBAL list storing the actual rendered alert (headline, tags, chain,
# layer) so the dashboard can show a real feed without re-deriving it from
# individual token keys. Capped the same two-sided way as mc_history. ---
ALERT_FEED_MAX_AGE_SECONDS = 24 * 3600
ALERT_FEED_MAX_ITEMS = 300
ALERT_FEED_KEY = "dashboard_alert_feed"
REPLAY_ARCHIVE_KEY = "replay_alert_archive"
REPLAY_ARCHIVE_MAX_AGE_SECONDS = 7 * 24 * 3600
REPLAY_ARCHIVE_MAX_ITEMS = 6000


def log_full_alert(layer: str, chain: str, token_symbol: str, token_address: str,
                    headline: str, tags: dict, ts: Optional[float] = None):
    ts = ts if ts is not None else time.time()
    feed = get_value(ALERT_FEED_KEY) or []
    feed.append({
        "ts": ts, "layer": layer, "chain": chain, "token_symbol": token_symbol,
        "token_address": token_address, "headline": headline, "tags": tags or {},
    })
    cutoff = time.time() - ALERT_FEED_MAX_AGE_SECONDS
    feed = [f for f in feed if f["ts"] >= cutoff][-ALERT_FEED_MAX_ITEMS:]
    set_value(ALERT_FEED_KEY, feed)
    # Replay archive (Sept 30 2026): the dashboard feed's 300-item cap only
    # covers ~2 h on a busy day -- too short to see how an alert played out.
    # Keep a compact 7-day record of the first alert per coin (band A/B/C and
    # moonshots) for backtest_alert_replay.py.
    score_tag = str((tags or {}).get("Score", ""))
    if token_address and ("band " in score_tag or layer.startswith("layer15")):
        arch = get_value(REPLAY_ARCHIVE_KEY) or []
        if not any(a.get("token_address") == token_address for a in arch[-2000:]):
            arch.append({"ts": ts, "layer": layer, "chain": chain, "token_address": token_address,
                         "tags": {"Score": score_tag}})
            cutoff7 = time.time() - REPLAY_ARCHIVE_MAX_AGE_SECONDS
            set_value(REPLAY_ARCHIVE_KEY, [a for a in arch if a["ts"] >= cutoff7][-REPLAY_ARCHIVE_MAX_ITEMS:])


FOMO_BUY_ARCHIVE_KEY = "fomo_buy_archive"


def append_fomo_buy_archive(items: list):
    arch = get_value(FOMO_BUY_ARCHIVE_KEY) or []
    seen = {(a.get("trader"), a.get("token_address")) for a in arch[-3000:]}
    for it in items:
        if (it.get("trader"), it.get("token_address")) not in seen:
            arch.append(it)
            seen.add((it.get("trader"), it.get("token_address")))
    cutoff = time.time() - REPLAY_ARCHIVE_MAX_AGE_SECONDS
    set_value(FOMO_BUY_ARCHIVE_KEY, [a for a in arch if (a.get("ts") or 0) >= cutoff][-REPLAY_ARCHIVE_MAX_ITEMS:])


LAUNCH_ARCHIVE_KEY = "launch_archive"


def append_launch_archive(chain: str, items: list):
    """New pools as first seen (address, pool creation time, liquidity)."""
    from datetime import datetime
    arch = get_value(LAUNCH_ARCHIVE_KEY) or []
    seen = {a.get("token_address") for a in arch[-4000:]}
    for it in items or []:
        addr, created = it.get("address"), it.get("pool_created_at")
        if not addr or addr in seen or not created:
            continue
        try:
            ts = datetime.fromisoformat(str(created).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        arch.append({"chain": chain, "token_address": addr, "ts": ts,
                     "liquidity_usd": it.get("liquidity_usd"), "fdv_usd": it.get("fdv_usd")})
        seen.add(addr)
    cutoff = time.time() - REPLAY_ARCHIVE_MAX_AGE_SECONDS
    set_value(LAUNCH_ARCHIVE_KEY, [a for a in arch if (a.get("ts") or 0) >= cutoff][-REPLAY_ARCHIVE_MAX_ITEMS:])


def get_launch_archive() -> list:
    v = get_value(LAUNCH_ARCHIVE_KEY)
    return v if isinstance(v, list) else []


def get_fomo_buy_archive() -> list:
    v = get_value(FOMO_BUY_ARCHIVE_KEY)
    return v if isinstance(v, list) else []


def get_replay_archive() -> list:
    v = get_value(REPLAY_ARCHIVE_KEY)
    return v if isinstance(v, list) else []


def get_alert_feed(limit: int = 100) -> list:
    feed = get_value(ALERT_FEED_KEY) or []
    return list(reversed(feed))[:limit]  # newest first


# --- Dashboard: global rolling trade log (Tasks Left #3/#6, Sept 25 2026 --
# "dashboard should show... records of buy, sell open positions realized
# profit"). Same shape/pattern as the alert feed above: one global
# append-only list, capped both by age and count, newest first on read. One
# entry per real execute_buy_*/execute_sell() attempt from swap_executor.py
# (see its _log_trade helper) -- success AND failure both logged, so the
# dashboard shows what was actually attempted, not just what worked. ---
TRADE_LOG_MAX_AGE_SECONDS = 30 * 24 * 3600
TRADE_LOG_MAX_ITEMS = 500
TRADE_LOG_KEY = "dashboard_trade_log"


def log_trade_event(side: str, chain: str, token: str, ok: bool, reason: str,
                     amount_tokens: Optional[float] = None, usd_amount: Optional[float] = None,
                     tx_signature: Optional[str] = None, ts: Optional[float] = None,
                     elapsed_seconds: Optional[float] = None):
    """15 Nov 2026 (Ali, explicit instruction -- real-time execution-speed visibility after a
    manual RHC test felt slow): elapsed_seconds is the REAL wall-clock time swap_executor.py's
    execute_buy_*/execute_sell measured for that trade's own submit-to-confirm window (see
    ExecutionResult.elapsed_seconds for exactly what it does/doesn't include). Feeds the
    dashboard's Trade History "Exec Time" column so every real trade's actual on-chain latency
    is visible live, not just inferred from a one-off manual test."""
    ts = ts if ts is not None else time.time()
    log = get_value(TRADE_LOG_KEY) or []
    log.append({
        "ts": ts, "side": side, "chain": chain, "token": token, "ok": ok, "reason": reason,
        "amount_tokens": amount_tokens, "usd_amount": usd_amount, "tx_signature": tx_signature,
        "elapsed_seconds": elapsed_seconds,
    })
    cutoff = time.time() - TRADE_LOG_MAX_AGE_SECONDS
    log = [t for t in log if t["ts"] >= cutoff][-TRADE_LOG_MAX_ITEMS:]
    set_value(TRADE_LOG_KEY, log)


def get_trade_log(limit: int = 100) -> list:
    log = get_value(TRADE_LOG_KEY) or []
    return list(reversed(log))[:limit]  # newest first


# --- Layer 2b: self-computed pump.fun "smart money" wallet tracker (Ali,
# Sept 23 2026 -- see layers/layer2b_pumpfun_smart_money.py's docstring for
# why this exists instead of a third-party leaderboard). One record per
# (wallet, mint): an OPEN position (buy seen, no matching sell yet) or,
# once a sell closes it, the realized SOL PnL rolls into that wallet's
# running stats. ---
def _pumpfun_position_key(wallet: str, mint: str) -> str:
    return f"pumpfun_pos:{wallet}:{mint}"


def _pumpfun_wallet_stats_key(wallet: str) -> str:
    return f"pumpfun_wallet_stats:{wallet}"


def record_pumpfun_trade(wallet: str, mint: str, direction: str,
                          sol_delta: Optional[float], ts: Optional[float] = None) -> Optional[dict]:
    """direction: 'buy' or 'sell'. A buy opens/adds to a position (sol_delta
    expected negative -- stored as spent = abs(sol_delta)). A sell against
    an open position closes it and rolls (sol_received - sol_spent) into
    the wallet's running stats, returning the updated stats dict. A sell
    with NO open position on that mint (this system started watching
    mid-position, or the matching buy used an undecoded instruction
    variant) is ignored for PnL purposes and returns None -- a PnL number
    built on half a trade would be actively misleading, not just
    incomplete."""
    ts = ts if ts is not None else time.time()
    pos_key = _pumpfun_position_key(wallet, mint)
    if direction == "buy":
        pos = get_value(pos_key) or {"sol_spent": 0.0, "opened_ts": ts}
        pos["sol_spent"] += abs(sol_delta) if sol_delta is not None else 0.0
        set_value(pos_key, pos)
        return None
    if direction == "sell":
        pos = get_value(pos_key)
        if not pos:
            return None
        sol_received = sol_delta if (sol_delta is not None and sol_delta > 0) else 0.0
        realized_pnl = sol_received - pos["sol_spent"]
        set_value(pos_key, None)
        stats = get_value(_pumpfun_wallet_stats_key(wallet)) or {"closed_trades": 0, "wins": 0, "total_realized_sol": 0.0}
        stats["closed_trades"] += 1
        stats["total_realized_sol"] += realized_pnl
        if realized_pnl > 0:
            stats["wins"] += 1
        set_value(_pumpfun_wallet_stats_key(wallet), stats)
        return stats
    return None


def get_pumpfun_wallet_stats(wallet: str) -> Optional[dict]:
    return get_value(_pumpfun_wallet_stats_key(wallet))


# --- Layer 9: prior balance per (wallet, token), for % of position sold ---

def record_balance(wallet: str, token: str, balance: float):
    set_value(f"balance:{wallet}:{token}", balance)


def get_prior_balance(wallet: str, token: str) -> Optional[float]:
    return get_value(f"balance:{wallet}:{token}")


def prior_balances_map(pairs: List[Tuple[str, str]]) -> dict:
    """Convenience for layer9_sell_mirror.detect_sell_events, which wants a
    {(wallet, token): balance} dict built up front rather than one lookup
    per event."""
    return {(w, t): get_prior_balance(w, t) for w, t in pairs if get_prior_balance(w, t) is not None}


# --- Layer 8 event-triggered re-scoring: last full score per token, and a
# pending queue of (token, chain) pairs waiting for the next slow-cycle deep
# score. Replaces a timer-based re-check (would either waste budget on quiet
# coins or miss a fast turnaround) with "re-score only when the token's own
# cheap metric -- market cap, the same series already recorded for Layer 8's
# momentum check -- has actually moved since the last full score." ---

def set_last_score(token: str, score: int, band: str, mc_usd: Optional[float] = None):
    set_value(f"last_score:{token}", {"score": score, "band": band, "mc": mc_usd, "ts": time.time()})


def get_last_score(token: str) -> Optional[dict]:
    return get_value(f"last_score:{token}")


def queue_rescan(token: str, chain: str, is_pregraduation: bool):
    """Adds (token, chain) to the pending deep-rescore queue, de-duped --
    queuing the same token twice before it's popped is a no-op."""
    pending = get_value("pending_deep_rescans") or []
    if not any(p.get("token") == token for p in pending):
        pending.append({"token": token, "chain": chain, "is_pregraduation": is_pregraduation})
        set_value("pending_deep_rescans", pending)


def pop_pending_rescans(limit: int) -> list:
    """Pops up to `limit` entries off the front of the queue (oldest first)
    and persists the remainder -- whatever doesn't fit this cycle's cap
    waits for the next one rather than being dropped."""
    pending = get_value("pending_deep_rescans") or []
    popped, remaining = pending[:limit], pending[limit:]
    if popped:
        set_value("pending_deep_rescans", remaining)
    return popped


def pending_rescan_count() -> int:
    return len(get_value("pending_deep_rescans") or [])


# --- Layer 1: alternating-chain discovery cadence (halves Layer 1's
# MadeOnSol calls/day, see layers.layer1_deployer.chain_for_cycle and the
# README's call-budget section for why). Each chain is only checked on
# roughly every other fast cycle now, so its last-successfully-checked
# timestamp is tracked here and passed back as MadeOnSol's `since` param on
# its next check -- otherwise an alert that fires during that chain's
# skipped cycle would be silently missed rather than just delayed. ---

def binance_seen_listings() -> set:
    """Layer 4's Binance new-listings feed has no dedup of its own -- every
    poll cycle it just returns whatever's currently in Binance's top-N
    recent-listings list, so without this, the same 1-3 articles get
    re-alerted on every single cycle until they fall out of that list
    (confirmed live, Sept 24 2026 -- this is what was flooding Ali's
    Telegram with repeat Binance alerts). Keyed by article code (falls
    back to title if code is missing), capped like layer0c's seen-set."""
    return set(get_value("binance_seen_listings") or [])


BINANCE_SEEN_CAP = 500


def mark_binance_seen(article_ids) -> None:
    existing = list(get_value("binance_seen_listings") or [])
    existing_set = set(existing)
    new_ones = [a for a in article_ids if a and a not in existing_set]
    merged = existing + new_ones
    if len(merged) > BINANCE_SEEN_CAP:
        merged = merged[-BINANCE_SEEN_CAP:]
    set_value("binance_seen_listings", merged)


def cryptopanic_seen_posts() -> set:
    """Layer 4's CryptoPanic rising-news feed has the same no-dedup problem
    Binance's listing feed had (see binance_seen_listings) -- filter=rising
    returns whatever is currently trending, so the same post would re-alert
    every cycle without this. Keyed by CryptoPanic's own post id."""
    return set(get_value("cryptopanic_seen_posts") or [])


CRYPTOPANIC_SEEN_CAP = 500


def mark_cryptopanic_seen(post_ids) -> None:
    existing = list(get_value("cryptopanic_seen_posts") or [])
    existing_set = set(existing)
    new_ones = [p for p in post_ids if p and p not in existing_set]
    merged = existing + new_ones
    if len(merged) > CRYPTOPANIC_SEEN_CAP:
        merged = merged[-CRYPTOPANIC_SEEN_CAP:]
    set_value("cryptopanic_seen_posts", merged)


def coindesk_seen_posts() -> set:
    """Same no-dedup problem as cryptopanic_seen_posts (see its docstring)
    -- CoinDesk's RSS feed always returns its current front page, so the
    same story would re-alert every cycle without this. Keyed by the RSS
    item's guid (falls back to link/title if a feed item is missing one --
    see parse_coindesk_rss)."""
    return set(get_value("coindesk_seen_posts") or [])


COINDESK_SEEN_CAP = 500


def mark_coindesk_seen(post_ids) -> None:
    existing = list(get_value("coindesk_seen_posts") or [])
    existing_set = set(existing)
    new_ones = [p for p in post_ids if p and p not in existing_set]
    merged = existing + new_ones
    if len(merged) > COINDESK_SEEN_CAP:
        merged = merged[-COINDESK_SEEN_CAP:]
    set_value("coindesk_seen_posts", merged)


def layer0c_seen_mints() -> set:
    """Layer 0c (StonkFun) has no documented 'since' cursor on
    /tokens?sort=newest, unlike Layer 1's MadeOnSol endpoint -- so dedup
    is done with a capped set of already-alerted mints instead of a
    timestamp. Capped at LAYER0C_SEEN_CAP so this never grows unbounded."""
    return set(get_value("layer0c_seen_mints") or [])


LAYER0C_SEEN_CAP = 1000


def mark_layer0c_seen(mints) -> None:
    """mints: iterable of mint strings just alerted on this cycle. Merges
    into the stored seen-set and truncates to the most recent
    LAYER0C_SEEN_CAP entries (oldest dropped first)."""
    existing = list(get_value("layer0c_seen_mints") or [])
    existing_set = set(existing)
    new_ones = [m for m in mints if m and m not in existing_set]
    merged = existing + new_ones
    if len(merged) > LAYER0C_SEEN_CAP:
        merged = merged[-LAYER0C_SEEN_CAP:]
    set_value("layer0c_seen_mints", merged)


def layer0c_momentum_checked_mints() -> set:
    """Separate from layer0c_seen_mints() (that's for the SOL-only
    structural-score alert path) -- this tracks which mints the momentum
    scan (poll_layer0c_momentum, cross-quote-type) has already spent a
    deep /tokens/{mint} lookup on, so re-checking the same recent launch
    every fast cycle doesn't burn the per-cycle deep-lookup cap for
    nothing."""
    return set(get_value("layer0c_momentum_checked_mints") or [])


LAYER0C_MOMENTUM_CHECKED_CAP = 2000


def mark_layer0c_momentum_checked(mints) -> None:
    existing = list(get_value("layer0c_momentum_checked_mints") or [])
    existing_set = set(existing)
    new_ones = [m for m in mints if m and m not in existing_set]
    merged = existing + new_ones
    if len(merged) > LAYER0C_MOMENTUM_CHECKED_CAP:
        merged = merged[-LAYER0C_MOMENTUM_CHECKED_CAP:]
    set_value("layer0c_momentum_checked_mints", merged)


def layer0c_snipe_bought_mints() -> set:
    """Mints the snipe worker has already bought (or already fired a
    stage1 trigger for) -- separate from the alert-only dedup sets above.
    Prevents the continuous worker from re-buying the same mint every poll
    cycle while it stays inside the lookback window."""
    return set(get_value("layer0c_snipe_bought_mints") or [])


LAYER0C_SNIPE_BOUGHT_CAP = 2000


def mark_layer0c_snipe_bought(mints) -> None:
    existing = list(get_value("layer0c_snipe_bought_mints") or [])
    existing_set = set(existing)
    new_ones = [m for m in mints if m and m not in existing_set]
    merged = existing + new_ones
    if len(merged) > LAYER0C_SNIPE_BOUGHT_CAP:
        merged = merged[-LAYER0C_SNIPE_BOUGHT_CAP:]
    set_value("layer0c_snipe_bought_mints", merged)


def get_layer1_last_checked(chain: str) -> Optional[str]:
    return get_value(f"layer1_last_checked:{chain}")


def set_layer1_last_checked(chain: str, iso_ts: str):
    set_value(f"layer1_last_checked:{chain}", iso_ts)


# --- Layer 3: Adanos monthly-quota tracking. Adanos's free tier is 250
# requests/month total (confirmed at adanos.org/pricing) -- far too tight to
# poll broadly, so layers.layer3_backing_check checks a short, already-
# interesting list of tokens rather than scanning everything, and reads
# Adanos's own X-RateLimit-Remaining-Monthly response header after every call
# so the NEXT call can be skipped pre-emptively once the quota's known to be
# at zero, instead of only finding out via a 429 after spending it. ---

def record_adanos_quota(remaining: Optional[int]):
    set_value("adanos_quota", {"remaining": remaining, "ts": time.time()})


def get_adanos_quota() -> Optional[dict]:
    return get_value("adanos_quota")


# --- Poll-fast self-loop lock (Sept 27 2026) -----------------------------
# GitHub's own `schedule:` cron trigger for poll-fast.yml is declared as
# every 10 minutes but was confirmed live (Sept 27 2026) to actually fire
# every 2.5-5.5 hours in practice -- a GitHub Actions platform throttle on
# scheduled events, not a bug in this code. Fix: poll-fast now loops
# internally with a real wall-clock sleep(600) instead of relying on
# GitHub to re-trigger it (see run_poll_fast_loop in scheduler.py). This
# lock stops two loops from running at once if GitHub's `schedule:` does
# fire again while a previous loop from an earlier run is still going --
# without it, a double-fire would silently double the MadeOnSol call rate.

def _upstash_set_raw_opts(key: str, value_str: str, query: str) -> Optional[dict]:
    """Low-level SET with Upstash REST query-string options (EX=, NX=, etc).
    Returns the parsed response body, or None if unreachable."""
    if upstash_blocked():
        return None
    try:
        url = f"{CONFIG.upstash_redis_rest_url}/set/{key}?{query}"
        result = post_json(url, headers=_upstash_headers(), data=value_str)
    except ApiUnreachable:
        return None
    if not result["ok"]:
        _note_upstash_failure(result)
        return None
    return result.get("json") or {}


def _local_acquire_lock(key: str, ttl_seconds: int, owner: str) -> bool:
    """Local-file equivalent of SET key owner EX ttl NX: grants the lock only if
    nobody holds an unexpired one (checked under the cross-process file lock)."""
    with _local_file_lock():
        data = dict(_local_read_file())
        cur = data.get(key)
        if isinstance(cur, dict) and (cur.get("_lock_exp") or 0) > time.time():
            return False
        data[key] = {"_lock_owner": owner, "_lock_exp": time.time() + int(ttl_seconds)}
        _local_save_all(data)
    return True


def acquire_lock(key: str, ttl_seconds: int, owner: str = "1") -> bool:
    """True if the lock was newly acquired (key didn't already exist).
    Local-file backend (Oct 6 2026) now honours it across processes via the
    state file lock, because local mode runs several runners on one PC."""
    if backend() != "upstash":
        return _local_acquire_lock(key, ttl_seconds, owner)
    body = _upstash_set_raw_opts(key, owner, f"EX={int(ttl_seconds)}&NX=true")
    if body is None:
        # Upstash unreachable -- fail open rather than silently never polling;
        # worst case is a rare double-run, not a stuck system.
        return True
    return body.get("result") is not None


def refresh_lock(key: str, ttl_seconds: int, owner: str = "1") -> bool:
    """Re-affirms the TTL on a lock this process already holds. Returns
    False on any failure to reach Upstash -- caller should treat that as
    lock-lost and stop looping rather than assume it still holds."""
    if backend() != "upstash":
        with _local_file_lock():
            data = dict(_local_read_file())
            data[key] = {"_lock_owner": owner, "_lock_exp": time.time() + int(ttl_seconds)}
            _local_save_all(data)
        return True
    body = _upstash_set_raw_opts(key, owner, f"EX={int(ttl_seconds)}")
    return body is not None


def release_lock(key: str):
    if backend() != "upstash":
        with _local_file_lock():
            data = dict(_local_read_file())
            if key in data:
                data.pop(key)
                _local_save_all(data)
        return
    try:
        get_json(f"{CONFIG.upstash_redis_rest_url}/del/{key}", headers=_upstash_headers())
    except ApiUnreachable:
        pass


# --- Soft-fail watch list (Ali, Sept 28 2026) -----------------------------
# Real gap Ali flagged live: a Solana/RHC token that fails Layer 0's
# structural score (band D) only gets a second look via
# scheduler._maybe_queue_rescan, which triggers ONLY when a fresh market-cap
# point comes in for it -- and the only source of fresh MC points today is
# Layer 2's tracked-KOL-wallet feed. A token no tracked wallet ever trades
# never gets a second MC point, so it silently never re-queues, even if it
# quietly becomes structurally clean (liquidity locked, concentration drops,
# real holder growth starts) within its first hours -- exactly the scenario
# Ali described: "our system not detecting it further as it had done the
# scan of the coin earlier."
#
# This tracks D-band Solana tokens independent of MC/KOL activity, so
# scheduler._run_soft_fail_watch_cycle can cheaply re-check them (via
# layer0_scoring.free_recheck_solana_signals -- ZERO MadeOnSol budget, only
# free RPC) on its own cadence and queue a real re-score (via the SAME
# queue_rescan/pop_pending_rescans path _maybe_queue_rescan already uses)
# only once a real improvement signal shows up. Bounded in both directions:
# capped item count (a busy night shouldn't grow this without bound, same
# philosophy as ALERT_FEED_MAX_ITEMS) and capped age -- Ali's own framing
# was "minutes and hours", not an indefinite hold, so a token that hasn't
# turned around within the window is dropped for good, same as a real
# hard-fail (mint/freeze authority live, honeypot) that was never likely to
# change in the first place.
SOFT_FAIL_WATCH_KEY = "soft_fail_watch"
SOFT_FAIL_WATCH_MAX_AGE_SECONDS = 12 * 3600
SOFT_FAIL_WATCH_MAX_ITEMS = 300


def watch_add(token: str, chain: str, is_pregraduation: bool, score: int, reasons: list,
              ts: Optional[float] = None, baseline_liq: Optional[float] = None, band: Optional[str] = None):
    """Adds a D-band token to the soft-fail watch list, deduped by token --
    an already-watched token keeps its original first_seen_ts (the age
    window is measured from when it FIRST failed, not refreshed on a repeat
    D score every cycle) but gets its last-known score/reasons updated."""
    ts = ts if ts is not None else time.time()
    watch = get_value(SOFT_FAIL_WATCH_KEY) or []
    existing = next((w for w in watch if w.get("token") == token), None)
    if existing:
        existing["last_score"] = score
        existing["last_reasons"] = reasons
    else:
        watch.append({
            "token": token, "chain": chain, "is_pregraduation": is_pregraduation,
            "first_seen_ts": ts, "last_checked_ts": ts,
            "last_score": score, "last_reasons": reasons, "free_checks_done": 0,
            # Layer 14 (Sept 30 2026): liquidity when it failed, so a later
            # liquidity add is measurable; band so C and D are told apart.
            "baseline_liq": baseline_liq, "band": band,
        })
    cutoff = ts - SOFT_FAIL_WATCH_MAX_AGE_SECONDS
    watch = [w for w in watch if w.get("first_seen_ts", 0) >= cutoff][-SOFT_FAIL_WATCH_MAX_ITEMS:]
    set_value(SOFT_FAIL_WATCH_KEY, watch)


def get_soft_fail_watch() -> list:
    """Returns the current watch list, pruned of anything past
    SOFT_FAIL_WATCH_MAX_AGE_SECONDS -- self-cleaning on read, same pattern
    as the other capped lists in this file, so a token that never turns
    around ages out on its own without a separate sweep job."""
    watch = get_value(SOFT_FAIL_WATCH_KEY) or []
    cutoff = time.time() - SOFT_FAIL_WATCH_MAX_AGE_SECONDS
    fresh = [w for w in watch if w.get("first_seen_ts", 0) >= cutoff]
    if len(fresh) != len(watch):
        set_value(SOFT_FAIL_WATCH_KEY, fresh)
    return fresh


def watch_remove(token: str):
    watch = get_value(SOFT_FAIL_WATCH_KEY) or []
    remaining = [w for w in watch if w.get("token") != token]
    if len(remaining) != len(watch):
        set_value(SOFT_FAIL_WATCH_KEY, remaining)


def watch_touch(token: str, ts: Optional[float] = None):
    """Bumps last_checked_ts/free_checks_done for a watched token after a
    free-signal recheck, regardless of outcome -- lets the scheduler's
    per-cycle cap round-robin across the whole list (oldest-checked-first)
    instead of the same few tokens (whatever sorts first) hogging every
    cycle."""
    ts = ts if ts is not None else time.time()
    watch = get_value(SOFT_FAIL_WATCH_KEY) or []
    changed = False
    for w in watch:
        if w.get("token") == token:
            w["last_checked_ts"] = ts
            w["free_checks_done"] = w.get("free_checks_done", 0) + 1
            changed = True
    if changed:
        set_value(SOFT_FAIL_WATCH_KEY, watch)


# --- Post-alert monitoring pass (Ali, Sept 28 2026 -- checklist item: "a
# flagged token that rugs 10 minutes later still shows as a live alert with
# no correction"). This is the mirror image of the soft-fail watch list
# above: that one catches a D-band token that quietly gets BETTER after
# being suppressed; this one catches an A/B-band (or HIGH-RISK MOMENTUM)
# token that gets WORSE after being alerted on. Every real per-token alert
# scheduler._handle_scored actually sends gets a one-time follow-up entry
# here; scheduler._run_post_alert_monitor_cycle re-checks it once real price
# history exists for the 15-60 min window (see that function's docstring
# for why it's a single pass, not a repeating watch) and sends a DOWNGRADE
# follow-up if the token craters. Bounded the same way as SOFT_FAIL_WATCH
# above: capped item count and capped age, since a token this old has
# already aged out of the window this pass cares about either way.
POST_ALERT_MONITOR_KEY = "post_alert_monitor"
POST_ALERT_MONITOR_MIN_AGE_SECONDS = 15 * 60   # per spec: don't check before 15 min
POST_ALERT_MONITOR_MAX_AGE_SECONDS = 60 * 60   # per spec: window closes at 60 min
POST_ALERT_MONITOR_MAX_ITEMS = 300


def post_alert_monitor_add(token: str, chain: str, headline: str, band: str, score: int,
                            ts: Optional[float] = None, price_at_alert: Optional[float] = None):
    """Adds a just-sent alert to the post-alert monitor queue, deduped by
    token -- a token that alerts again before its first follow-up check
    fires just gets its headline/band/score/price_at_alert refreshed, not a
    second entry (one follow-up check per token in flight is enough; a
    second real alert on the same token already tells Ali something
    changed).

    price_at_alert (Ali, Sept 28 2026 -- closing the RHC gap this pass
    launched with): the Birdeye-covered chains (solana/base/bsc/ethereum)
    don't need this -- scheduler._run_post_alert_monitor_cycle re-derives
    the whole price path from real historical OHLCV at check time. Robinhood
    Chain has no Birdeye mapping, so its check instead compares a real
    DexScreener price snapshot taken now (this field) against one taken
    again at check time -- see
    layers.layer0_scoring.fetch_dexscreener_token_price_usd's docstring.
    None for any chain/entry that doesn't use the snapshot-compare path."""
    ts = ts if ts is not None else time.time()
    queue = get_value(POST_ALERT_MONITOR_KEY) or []
    existing = next((q for q in queue if q.get("token") == token), None)
    if existing:
        existing["headline"] = headline
        existing["band"] = band
        existing["score"] = score
        existing["price_at_alert"] = price_at_alert
    else:
        queue.append({
            "token": token, "chain": chain, "headline": headline, "band": band, "score": score,
            "alert_ts": ts, "checked": False, "price_at_alert": price_at_alert,
        })
    cutoff = ts - POST_ALERT_MONITOR_MAX_AGE_SECONDS
    queue = [q for q in queue if q.get("alert_ts", 0) >= cutoff][-POST_ALERT_MONITOR_MAX_ITEMS:]
    set_value(POST_ALERT_MONITOR_KEY, queue)


def get_post_alert_monitor() -> list:
    """Returns the current post-alert monitor queue, pruned of anything past
    POST_ALERT_MONITOR_MAX_AGE_SECONDS -- self-cleaning on read, same
    pattern as get_soft_fail_watch above."""
    queue = get_value(POST_ALERT_MONITOR_KEY) or []
    cutoff = time.time() - POST_ALERT_MONITOR_MAX_AGE_SECONDS
    fresh = [q for q in queue if q.get("alert_ts", 0) >= cutoff]
    if len(fresh) != len(queue):
        set_value(POST_ALERT_MONITOR_KEY, fresh)
    return fresh


def post_alert_monitor_remove(token: str):
    queue = get_value(POST_ALERT_MONITOR_KEY) or []
    remaining = [q for q in queue if q.get("token") != token]
    if len(remaining) != len(queue):
        set_value(POST_ALERT_MONITOR_KEY, remaining)


# --- Layer 12 -- Telegram caller-channel signals (Ali, Sept 28 2026) ---
# See layers/layer12_caller_channels.py's module docstring for the full
# picture: a token address mentioned in a configured caller channel gets
# recorded here, and scheduler._handle_scored rides it as a "Caller" tag on
# a real alert if that token also independently passes structural scoring
# within CALLER_SIGNAL_WINDOW_SECONDS of the mention. Never a detection
# mechanism on its own -- corroborating color only, same as Backing/Buzz.
CALLER_SIGNALS_KEY = "caller_signals"
CALLER_SIGNAL_MAX_AGE_SECONDS = 2 * 3600
CALLER_SIGNAL_MAX_ITEMS = 500
CALLER_UPDATE_OFFSET_KEY = "caller_update_offset"


def record_caller_signal(token: str, channel_name: str, ts: Optional[float] = None):
    """Records that `token` was mentioned in `channel_name` at `ts` (default
    now). Deliberately does NOT dedupe by token -- the same token called in
    two different channels, or called twice, is itself a real signal (see
    get_caller_signal, which returns the single most recent match, not a
    count) -- callers wanting "was this token called more than once" can
    read every match themselves via get_value(CALLER_SIGNALS_KEY)."""
    ts = ts if ts is not None else time.time()
    signals = get_value(CALLER_SIGNALS_KEY) or []
    signals.append({"token": token, "channel": channel_name, "ts": ts})
    cutoff = ts - CALLER_SIGNAL_MAX_AGE_SECONDS
    signals = [s for s in signals if s.get("ts", 0) >= cutoff][-CALLER_SIGNAL_MAX_ITEMS:]
    set_value(CALLER_SIGNALS_KEY, signals)


def get_caller_signal(token: str) -> Optional[dict]:
    """Returns the most recent still-live caller-channel mention of `token`
    (within CALLER_SIGNAL_MAX_AGE_SECONDS), or None if it was never
    mentioned or its mention has aged out."""
    signals = get_value(CALLER_SIGNALS_KEY) or []
    cutoff = time.time() - CALLER_SIGNAL_MAX_AGE_SECONDS
    matches = [s for s in signals if s.get("token") == token and s.get("ts", 0) >= cutoff]
    if not matches:
        return None
    return max(matches, key=lambda s: s.get("ts", 0))


def get_caller_update_offset() -> Optional[int]:
    """Telegram getUpdates cursor -- the next update_id to request, so a
    poll cycle never reprocesses updates Telegram already delivered."""
    return get_value(CALLER_UPDATE_OFFSET_KEY)


def set_caller_update_offset(offset: Optional[int]):
    if offset is not None:
        set_value(CALLER_UPDATE_OFFSET_KEY, offset)


# --- Layer 13: Fomo copy-trading/thesis dashboard feed (Ali, Sept 30 2026
# -- "alert should show in my dashboard not on telegram"). Same
# append-only, age+count-capped, newest-first pattern as CALLER_SIGNALS_KEY
# above, kept in its own key so a Layer 12 (Telegram caller) reader never
# picks these up and vice versa. dashboard.py reads this directly --
# nothing here sends a Telegram alert; see layers/layer13_fomo_copytrade.py's
# module docstring for the full "corroborating signal, not a trigger" design.
FOMO_SIGNALS_KEY = "fomo_signals"
FOMO_SIGNAL_MAX_AGE_SECONDS = 48 * 3600
FOMO_SIGNAL_MAX_ITEMS = 300

FOMO_CANDIDATES_KEY = "fomo_new_trader_candidates"
FOMO_CANDIDATE_MAX_AGE_SECONDS = 7 * 24 * 3600
FOMO_CANDIDATE_MAX_ITEMS = 100

FOMO_ALERTS_SINCE_KEY = "fomo_alerts_since_ts"


def record_fomo_signal(kind: str, trader: str, tier: str, token_symbol: str,
                        token_address: str, chain: str, detail: str,
                        score: Optional[int] = None, band: Optional[str] = None,
                        thesis_text: Optional[str] = None, thesis_link: Optional[str] = None,
                        pnl_24h: Optional[float] = None, pnl_7d: Optional[float] = None,
                        pnl_30d: Optional[float] = None, ts: Optional[float] = None,
                        signal_id: Optional[str] = None):
    """One dashboard-only Fomo signal: kind is "buy" or "thesis". Never
    sent to Telegram -- Ali's explicit call (Sept 30 2026). score/band are
    this coin's own Layer 0 structural score, run independently of the
    Fomo signal itself (see layers/layer13_fomo_copytrade.py) -- None
    means scoring hasn't completed or failed this cycle, not that the coin
    scored zero; dashboard.py must render that distinction, not collapse
    it to a number. pnl_24h/7d/30d (Ali, Sept 30 2026 ask) are the
    triggering TRADER's own track record at the moment this signal fired,
    from fomoapi.io's /v2/users/{handle} -- None means the lookup failed,
    never $0."""
    ts = ts if ts is not None else time.time()
    signals = get_value(FOMO_SIGNALS_KEY) or []
    if signal_id and any(x.get("signal_id") == signal_id for x in signals):
        return  # already recorded (overlapping cursor / both runners saw it)
    signals.append({
        "signal_id": signal_id,
        "kind": kind, "trader": trader, "tier": tier, "token_symbol": token_symbol,
        "token_address": token_address, "chain": chain, "detail": detail,
        "score": score, "band": band, "thesis_text": thesis_text, "thesis_link": thesis_link,
        "pnl_24h": pnl_24h, "pnl_7d": pnl_7d, "pnl_30d": pnl_30d,
        "ts": ts,
    })
    cutoff = ts - FOMO_SIGNAL_MAX_AGE_SECONDS
    signals = [s for s in signals if s.get("ts", 0) >= cutoff][-FOMO_SIGNAL_MAX_ITEMS:]
    set_value(FOMO_SIGNALS_KEY, signals)


def get_fomo_signal_feed(limit: int = 100) -> list:
    signals = get_value(FOMO_SIGNALS_KEY) or []
    cutoff = time.time() - FOMO_SIGNAL_MAX_AGE_SECONDS
    signals = [s for s in signals if s.get("ts", 0) >= cutoff]  # real-time re-filter, not just
    return list(reversed(signals))[:limit]  # write-time trim -- see get_caller_signal's own pattern


def record_fomo_candidate(handle: str, display_name: str, balance_usd: float,
                           pnl_usd: Optional[float] = None, volume_usd: Optional[float] = None,
                           pnl_24h: Optional[float] = None, pnl_7d: Optional[float] = None,
                           pnl_30d: Optional[float] = None, ts: Optional[float] = None,
                           **extra):
    """A trader NOT on Ali's roster who cleared the $5k balance threshold
    (Ali's locked number, Sept 30 2026) -- surfaced for Ali to approve
    adding to the roster, never auto-added (roster.py's own docstring:
    curation is Ali's judgment call, this codebase doesn't guess trust).
    Deduped by handle -- a repeat sighting refreshes the existing entry's
    numbers/ts rather than piling up duplicates. pnl_24h/7d/30d (Ali,
    Sept 30 2026 ask) supplement the leaderboard's single-window pnl_usd
    with the trader's full track record from fomoapi.io's /v2/users/{handle}."""
    ts = ts if ts is not None else time.time()
    candidates = get_value(FOMO_CANDIDATES_KEY) or []
    candidates = [c for c in candidates if c.get("handle") != handle]
    candidates.append({
        "handle": handle, "display_name": display_name, "balance_usd": balance_usd,
        "pnl_usd": pnl_usd, "volume_usd": volume_usd,
        "pnl_24h": pnl_24h, "pnl_7d": pnl_7d, "pnl_30d": pnl_30d, "ts": ts,
        **extra,  # insider/insider_detail/wallet/promoted/promotion_reason (Sept 30 2026)
    })
    cutoff = ts - FOMO_CANDIDATE_MAX_AGE_SECONDS
    candidates = [c for c in candidates if c.get("ts", 0) >= cutoff][-FOMO_CANDIDATE_MAX_ITEMS:]
    set_value(FOMO_CANDIDATES_KEY, candidates)


def get_fomo_candidates(limit: int = 50) -> list:
    candidates = get_value(FOMO_CANDIDATES_KEY) or []
    cutoff = time.time() - FOMO_CANDIDATE_MAX_AGE_SECONDS
    candidates = [c for c in candidates if c.get("ts", 0) >= cutoff]  # real-time re-filter
    return list(reversed(candidates))[:limit]  # newest first


def get_fomo_alerts_since() -> Optional[str]:
    """ISO timestamp cursor for GET /v2/alerts?since= -- so a poll cycle
    only asks fomoapi.io for events newer than the last one already
    processed, same purpose as get_caller_update_offset above."""
    return get_value(FOMO_ALERTS_SINCE_KEY)


def set_fomo_alerts_since(iso_ts: Optional[str]):
    if iso_ts:
        set_value(FOMO_ALERTS_SINCE_KEY, iso_ts)


# --- Auto-buy verdict per token (Sept 30 2026) ---
# Ali: "if we would have the funds and system would have been live would
# these trades on these alerts have been executed". Every Stage 1/Stage 2
# trigger decision on an alert-worthy token is recorded here -- fired or
# not, and the exact reason -- so the dashboard's Alerts tab can show the
# real answer per row instead of anyone having to reconstruct it.

def _autobuy_key(token: str) -> str:
    return f"autobuy_verdict:{token}"


def record_autobuy_verdict(token: str, chain: str, result: dict, ts: Optional[float] = None):
    if not token or not isinstance(result, dict):
        return
    buy = result.get("buy") or {}
    set_value(_autobuy_key(token), {
        "chain": chain, "stage": result.get("stage"), "fired": bool(result.get("fired")),
        "reason": result.get("reason"), "position_usd": result.get("position_usd"),
        "buy_ok": buy.get("ok") if buy else None, "buy_reason": buy.get("reason") if buy else None,
        "ts": ts if ts is not None else time.time(),
    })


def get_autobuy_verdicts(tokens: List[str]) -> dict:
    """{token: verdict_or_None} in one batched read."""
    tokens = [t for t in dict.fromkeys(tokens) if t]
    if not tokens:
        return {}
    raw = get_values([_autobuy_key(t) for t in tokens])
    return {t: raw.get(_autobuy_key(t)) for t in tokens}


# --- Layer 13 support (Sept 30 2026 roster-matching fix) ---
FOMO_HANDLE_MAP_KEY = "fomo_handle_map"
FOMO_PROMOTED_KEY = "fomo_promoted_traders"
FOMO_UNMATCHED_KEY = "fomo_unmatched_handles"
FOMO_ROSTER_BUYS_KEY = "fomo_roster_buys"
FOMO_LAST_RUN_KEY = "fomo_layer13_last_run"


def fomo_signal_ids() -> set:
    return {x.get("signal_id") for x in (get_value(FOMO_SIGNALS_KEY) or []) if x.get("signal_id")}


def get_fomo_handle_map() -> dict:
    """normalized fomoapi.io handle -> canonical roster name, learned from
    leaderboard rows whose displayName matched the roster."""
    v = get_value(FOMO_HANDLE_MAP_KEY)
    return v if isinstance(v, dict) else {}


def set_fomo_handle_map(mapping: dict):
    set_value(FOMO_HANDLE_MAP_KEY, mapping)


def get_fomo_promoted() -> dict:
    """normalized handle -> {handle, display_name, reason, ts} for
    new-trader candidates auto-promoted onto the tracked list."""
    v = get_value(FOMO_PROMOTED_KEY)
    return v if isinstance(v, dict) else {}


def set_fomo_promoted(promoted: dict):
    set_value(FOMO_PROMOTED_KEY, promoted)


def note_fomo_unmatched_handles(counts: dict, ts: Optional[float] = None):
    """Rolling tally of fomoapi.io traders whose buys/theses did NOT match
    the roster -- visible on the dashboard/diag so a name mismatch can't
    hide behind "zero roster buys" again."""
    ts = ts if ts is not None else time.time()
    cur = get_value(FOMO_UNMATCHED_KEY) or {}
    for handle, n in counts.items():
        e = cur.get(handle) or {"count": 0}
        cur[handle] = {"count": e["count"] + n, "last_ts": ts}
    if len(cur) > 300:
        cur = dict(sorted(cur.items(), key=lambda kv: kv[1].get("last_ts", 0))[-300:])
    set_value(FOMO_UNMATCHED_KEY, cur)


def get_fomo_unmatched_handles() -> dict:
    v = get_value(FOMO_UNMATCHED_KEY)
    return v if isinstance(v, dict) else {}


def record_fomo_roster_buy(chain: str, mint: str, trader: str, ts: Optional[float] = None,
                           window_seconds: int = 3600) -> Tuple[int, list]:
    """Records one roster trader's buy of (chain, mint); returns (distinct
    roster traders who bought it inside the window, their names)."""
    now = time.time()
    ts = ts if ts is not None else now
    data = get_value(FOMO_ROSTER_BUYS_KEY) or {}
    key = f"{chain}:{mint}"
    entries = [e for e in data.get(key, []) if e.get("ts", 0) >= now - window_seconds]
    if not any(e.get("trader") == trader for e in entries):
        entries.append({"trader": trader, "ts": ts})
    data[key] = entries
    data = {k: v for k, v in data.items() if v and max(e.get("ts", 0) for e in v) >= now - 6 * 3600}
    set_value(FOMO_ROSTER_BUYS_KEY, data)
    traders = sorted({e["trader"] for e in entries})
    return len(traders), traders


def set_fomo_last_run(info: dict):
    set_value(FOMO_LAST_RUN_KEY, {**info, "ts": time.time()})


def get_fomo_last_run() -> Optional[dict]:
    return get_value(FOMO_LAST_RUN_KEY)


# --- Runner heartbeats (Sept 30 2026) ---
# Every poll cycle (poll-fast / poll-slow on GitHub Actions, --poll-madeonsol
# on Ali's PC) stamps its completion here, so "is the PC Task Scheduler job
# actually running?" is a fact on the dashboard, not a question.
RUNNER_HEARTBEATS_KEY = "runner_heartbeats"


UPSTASH_DAILY_COMMAND_BUDGET = 16000   # 500K/month free tier / ~31 days
_CMD_FLUSHED = {"n": 0}


def _cmd_usage_key(now: Optional[float] = None) -> str:
    return "cmd_usage:" + time.strftime("%Y-%m-%d", time.gmtime(now if now is not None else time.time()))


def flush_command_usage(now: Optional[float] = None):
    """Oct 5 2026 (checklist 10.6): add this process's not-yet-reported command
    count into today's shared total (UTC day). Called once per heartbeat, so it
    costs 2 commands per runner cycle. Several runners can race on the
    read-add-write and drop a few counts; this is a gauge, not an invoice."""
    if backend() != "upstash" or upstash_blocked():
        return
    delta = COMMAND_COUNTER["n"] - _CMD_FLUSHED["n"]
    if delta <= 0:
        return
    key = _cmd_usage_key(now)
    cur = get_value(key)
    cur = cur if isinstance(cur, (int, float)) else 0
    if set_value(key, int(cur) + delta) is not False:
        _CMD_FLUSHED["n"] += delta


def command_usage_today(now: Optional[float] = None) -> dict:
    v = get_value(_cmd_usage_key(now))
    used = int(v) if isinstance(v, (int, float)) else 0
    return {"used": used, "budget": UPSTASH_DAILY_COMMAND_BUDGET,
            "pct": round(100.0 * used / UPSTASH_DAILY_COMMAND_BUDGET)}


def record_runner_heartbeat(name: str, where: str = "", note: str = "", ts: Optional[float] = None):
    beats = get_value(RUNNER_HEARTBEATS_KEY) or {}
    beats[name] = {"ts": ts if ts is not None else time.time(), "where": where, "note": note}
    set_value(RUNNER_HEARTBEATS_KEY, beats)
    try:
        flush_command_usage()
    except Exception:
        pass


def get_runner_heartbeats() -> dict:
    v = get_value(RUNNER_HEARTBEATS_KEY)
    return v if isinstance(v, dict) else {}


# --- Small TTL cache for paid third-party lookups (Sept 30 2026) ---
def cache_get(key: str, max_age_seconds: float):
    v = get_value(f"cache:{key}")
    if not isinstance(v, dict) or "ts" not in v:
        return None
    if time.time() - v["ts"] > max_age_seconds:
        return None
    return v.get("value")


def cache_set(key: str, value):
    set_value(f"cache:{key}", {"ts": time.time(), "value": value})


FOMO_CREDIT_STATE_KEY = "fomo_credit_state"


def get_fomo_credit_state() -> dict:
    v = get_value(FOMO_CREDIT_STATE_KEY)
    return v if isinstance(v, dict) else {}


def set_fomo_credit_state(v: dict):
    set_value(FOMO_CREDIT_STATE_KEY, v)


def watch_mark_revived(token: str, ts: Optional[float] = None):
    """Layer 14: a revived coin is re-scored once, then left alone for
    REVIVAL_COOLDOWN_SECONDS so the same move isn't re-fired every cycle."""
    watch = get_value(SOFT_FAIL_WATCH_KEY) or []
    for w in watch:
        if w.get("token") == token:
            w["revived_ts"] = ts if ts is not None else time.time()
    set_value(SOFT_FAIL_WATCH_KEY, watch)


def watch_touch_many(tokens: list, ts: Optional[float] = None):
    ts = ts if ts is not None else time.time()
    want = set(tokens)
    watch = get_value(SOFT_FAIL_WATCH_KEY) or []
    for w in watch:
        if w.get("token") in want:
            w["last_checked_ts"] = ts
    set_value(SOFT_FAIL_WATCH_KEY, watch)
