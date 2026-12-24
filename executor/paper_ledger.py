"""
Paper-trading ledger -- the win-rate engine (GO_LIVE_CHECKLIST Phase 2,
Sept 30 2026).

Every time a buy SIGNAL fires -- whether or not real execution is on, and
even when the real budget or position cap would block it -- a paper position
opens at the real current market cap, with the same estimated round-trip
cost the compound scalper uses (executor.compound_scalper.
estimate_round_trip_cost_pct). Each management cycle it is re-priced from
DexScreener and runs EXACTLY the logic real money runs:
executor.exit_rules.evaluate_exit (stop-loss, breakeven lock, trailing stop,
time stop) plus the moonbag profit ladder, rescaled after a lock the same way.

Closed paper trades feed scoreboard(): win rate, average win/loss,
expectancy and total P&L -- overall and per signal type, chain, band and
source. That is how the 80% win-rate target gets MEASURED instead of
assumed, and signal_allowed() lets executor.triggers keep real money away
from any signal whose measured record is poor (checklist 2.3), while it
keeps paper-trading so it can earn its way back.

Honesty rules: a coin DexScreener can no longer price for
UNPRICEABLE_CYCLES_BEFORE_WRITE_OFF cycles in a row, or whose liquidity
collapses below DEAD_LIQUIDITY_USD, is closed at ~zero -- a rug counts as a
full loss, never silently dropped from the stats.
"""
import os
import time
from typing import Callable, Optional

import state
import reasoning_log
from executor import exit_rules
from executor.moonbag import DEFAULT_TRIM_LADDER

# 9 Nov 2026 (Ali, CHANGES_9NOV2026.md item 5): off by default -- opt-in flag, same pattern as
# every other 9 Nov addition (EARLY_TRIM_MULT, LIQ_VELOCITY_DROP_PCT), so this never changes
# behavior until explicitly turned on via env var.
# 2 Dec 2026 (Claude, same real bug class as COLD_STATE_FILE's own fix -- see that function's
# comment in state.py): this used to be a plain module-level constant, frozen the FIRST time
# executor/paper_ledger.py was imported anywhere in the process. Confirmed live on Ali's real
# machine: dashboard.py's module-level load_dotenv() call (which already leaks his real
# production .env into os.environ for the rest of the pytest PROCESS, not just one test file --
# see tests/conftest.py's own long-standing docstring on this exact hazard) sets
# PROBATION_SIZING_ENABLED=true from his real .env. Whichever test file happens to import
# dashboard.py (directly or transitively, e.g. via scheduler.py) BEFORE paper_ledger.py is first
# imported in that process determines whether this constant freezes True or False for every
# single test that runs afterward -- a genuinely order-dependent test bug, not a flaky one.
# Confirmed: test_momentum_lane.py triggers this before test_paper_ledger.py in file order,
# silently halving every robinhood_chain/base paper position's usd via
# probation_sizing.PROBATION_INITIAL_FRACTION (0.5) for every test that runs after it in the same
# process -- exactly matching the test failures Ali reported (-250.0 instead of -500.0, etc).
# Converted to a function that re-reads os.environ live on every call, same fix shape as
# state._cold_state_file(). tests/conftest.py now also resets this to the safe "false" test
# default before every test (same pattern already used there for CONFIG/EXECUTOR_CONFIG), so an
# individual test can still monkeypatch os.environ itself to exercise the True path on purpose.
def _probation_sizing_enabled() -> bool:
    return os.environ.get("PROBATION_SIZING_ENABLED", "false").lower() == "true"


def _f_env(name: str, default: float) -> float:
    try:
        v = os.environ.get(name, "").strip()
        return float(v) if v else default
    except ValueError:
        return default

OPEN_KEY = "paper_open_positions"
CLOSED_KEY = "paper_closed_positions"
MAX_OPEN = 80                      # bounds DexScreener calls per cycle
MAX_CLOSED_KEPT = 3000
UNPRICEABLE_CYCLES_BEFORE_WRITE_OFF = 3      # AND at least UNPRICEABLE_MINUTES_BEFORE_WRITE_OFF
# 26 Oct 2026: all 11 written_off exits in the post-liquidity-fix batch sat unpriced for the
# full ~30 min before being booked -- the coin is dead within the first few unpriced cycles
# (3 cycles already means no price for 60s+ on a 20s ticker); the other ~29 minutes just tied
# up an open-position slot a live signal could have used. Cut to 8 min -- still generous
# against a brief data-provider hiccup, no longer generous against an actually-dead pool.
UNPRICEABLE_MINUTES_BEFORE_WRITE_OFF = _f_env("UNPRICEABLE_MINUTES_BEFORE_WRITE_OFF", 8.0)
# 28 Oct 2026 (Ali): robinhood_chain paper trades were dying at a 96% rate (23/24 post-restart) --
# ALL of them with last_mcap=None, meaning not one single price update ever landed, not even once,
# the entire 8 minutes before write-off. A position that was priced fine for an hour and then briefly
# loses its feed is a totally different situation from one that NEVER got priced even a single time
# since entry -- the first is a data hiccup worth waiting out, the second means the entry signal fired
# on a pool thin/new enough that no price source (DexScreener here) had indexed it yet, which is itself
# the risk signal. The uniform 8-min/3-cycle grace period treated both the same, tying up a book's
# capital against a coin with zero price visibility for the full 8 minutes before finally giving up.
# Never-priced-since-entry now gets a much shorter leash -- still enough cycles to rule out a one-tick
# indexing lag, nowhere near enough to hold a slot hostage on a pool that was never going to resolve.
NEVER_PRICED_CYCLES_BEFORE_WRITE_OFF = _f_env("NEVER_PRICED_CYCLES_BEFORE_WRITE_OFF", 3.0)
NEVER_PRICED_MINUTES_BEFORE_WRITE_OFF = _f_env("NEVER_PRICED_MINUTES_BEFORE_WRITE_OFF", 2.0)
# 7 Nov 2026 (Ali): overnight PumpPortal/DNS outage (websocket reconnects climbed
# 43 -> 79 across the night, thousands of getaddrinfo failures) caused 16 real
# robinhood_chain positions to go unpriced simultaneously and get written off as
# "no longer priceable (delisted/rugged)" within the normal 8-min grace window --
# net -$268.28 on positions that most likely were never actually rugged, just
# unreachable because OUR feed was down, not because their pools died. A handful
# of coins losing their price feed at the same moment as dozens of others is a
# feed-outage signature; a real rug does not cluster like that. When enough of
# this cycle's positions come back unpriced at once, treat it as our feed being
# down and PAUSE the write-off clock (freeze unpriced_cycles/unpriced_since
# instead of advancing them) for every position this cycle, rather than mark
# them to zero. A single coin still truly dying on its own (the normal case)
# never trips this -- it requires both a minimum position count and a minimum
# fraction of this cycle's book to be unpriced at the same time.
FEED_OUTAGE_MIN_POSITIONS = int(_f_env("FEED_OUTAGE_MIN_POSITIONS", 3))
FEED_OUTAGE_UNPRICED_FRACTION = _f_env("FEED_OUTAGE_UNPRICED_FRACTION", 0.6)
DEAD_LIQUIDITY_USD = 500.0
EXECUTABLE_CHAINS = {"solana", "bsc", "robinhood_chain"}
# 3 Nov 2026 (Ali): Base now HAS a real buy path (swap_executor.execute_buy_base) --
# the "no buy path yet" comment this line used to carry is stale and removed.
# Left as its own union rather than folded into EXECUTABLE_CHAINS above because
# nothing outside this file reads this EXECUTABLE_CHAINS constant (confirmed via
# grep) -- PAPER_CHAINS is what every paper-tracking check in this module actually
# uses, and it already includes base.
PAPER_CHAINS = EXECUTABLE_CHAINS | {"base"}
PAPER_SCALP_USD = 25.0   # compound-scalper paper size (the pool's seed scale)

# 23 Dec 2026 (Ali, explicit request: "fix all" -- the corrupted-PnL bug flagged in
# reasons_summary.py's solana section): 3 real closes in logs/trade_reasons.jsonl showed
# pnl_usd in the millions off stakes of $14-91 (e.g. $27.01 -> $4,637,251.46, a 171,686x
# "return" on a 13.9s hold) -- confirmed root cause via replay: _sell()'s
# `mult = mcap / pos["entry_mcap"]` has NO upper bound once price_sanity.accept_dict() lets
# a read through. accept_dict's own MAX_SKIPS=3 rule is explicitly designed to eventually
# accept a persistent jump "as real (a genuine rug or a genuine run)" -- so a price-feed
# glitch that happens to repeat 4+ cycles in a row (confirmed: both corrupted tokens were
# opened by two sniper modules within 5s of each other at an identical entry_mcap=4194.0,
# consistent with a feed glitch at the exact entry moment) sails straight through the jump
# filter and then has nothing stopping it here. The single legitimate biggest real win in
# the full history (294 closes) is 204.6x (20,459.74%, a written-off/delisted rug-pull
# multibagger) -- MAX_SELL_MULT below is set far above every real observed outcome and far
# below the corrupted rows, so it can never clip a genuine moonshot but always catches a
# feed-glitch payout like these three.
MAX_SELL_MULT = 1000.0   # absolute ceiling on mcap/entry_mcap inside _sell(); see comment above


def _cost_pct(chain: str, usd: float, liquidity_usd: Optional[float]) -> float:
    from executor.compound_scalper import estimate_round_trip_cost_pct
    return estimate_round_trip_cost_pct(chain, usd, liquidity_usd)


def classify_stage1_signal(score_band: Optional[str], deployer_tier: Optional[str],
                           convergence_count: int, signal_coverage: Optional[float] = None) -> Optional[str]:
    """Which Stage 1 signal a candidate carries, independent of budget/caps.
    Mirrors executor.triggers.evaluate_stage1's fire conditions and its
    real-data coverage gate."""
    from executor.triggers import STAGE1_MIN_SIGNAL_COVERAGE
    if deployer_tier in ("elite", "good"):
        return "deployer_trusted"
    if convergence_count >= 2:
        return "wallet_convergence"
    if score_band in ("A", "B"):
        if signal_coverage is not None and signal_coverage < STAGE1_MIN_SIGNAL_COVERAGE:
            return None
        return f"score_band_{score_band}"
    return None


def _open() -> dict:
    v = state.get_value(OPEN_KEY)
    return v if isinstance(v, dict) else {}


def _closed_raw() -> list:
    v = state.get_value(CLOSED_KEY)
    return v if isinstance(v, list) else []


# 1 Nov 2026 (Ali audit): manage() is called from scheduler.py, worker_early_watch.py, and
# worker_fast_watch.py -- separate OS processes on Windows, not threads, so _OPEN_LOCK (a plain
# threading.RLock) provides zero cross-process protection. When two of these processes' manage()
# calls overlap on the same open position (both read it as open, both independently decide to
# close it, both append their own closed-row copy), the read-modify-write on CLOSED_KEY below lets
# BOTH appends land -- confirmed in production state: one eETH position (same id, same opened_ts)
# appears 3x in paper_closed_positions with closed_ts seconds apart, inflating win/loss counts and
# total_pnl in every stats report built from this list. Dedupe on write by (id, opened_ts) -- the
# true position identity -- keeping the first-seen close (whichever process won the race first).
def _dedupe_closed(rows: list) -> list:
    seen = set()
    out = []
    for r in rows:
        key = (r.get("id"), r.get("opened_ts"))
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


# Paper trades opened before the entry-price fix (PR #13, Sept 30 2026 ~15:35
# UTC) were priced against an entry mcap from a different source/unit: the
# dashboard showed 8 closed at 0% wins / -49.5%, with -93..-96% "stops" on
# coins whose real candles were only -5%. They are kept (for history) but
# excluded from every win-rate number and the auto-disable gate.
# Oct 1 2026 ~05:45 UTC: moved again -- trades before the price-jump filter
# (executor/price_sanity.py) include fake +2,000% "wins" from data glitches.
STATS_SINCE_TS = float(os.environ.get("PAPER_STATS_SINCE_TS", "1790833500"))


def _heal(r: dict) -> dict:
    """A rug / drained-pool exit can never be a profit. Rows closed before the Oct 13 2026 fix booked a
    glitched mcap read as a fake gain (+$505 on a $30 stake); count them as the total loss they were."""
    if r.get("exit_type") == "rug_liquidity" and float(r.get("pnl_usd") or 0) > 0:
        r = dict(r)
        r["pnl_usd"] = -float(r.get("usd") or 0)
        r["pnl_pct"] = -100.0
        r["win"] = False
        r["healed"] = True
    return r


def _closed() -> list:
    return [_heal(r) for r in _closed_raw() if (r.get("opened_ts") or 0) >= STATS_SINCE_TS]


import threading as _threading

_OPEN_LOCK = _threading.RLock()     # 14 Oct: concurrent act() threads lost positions (read-modify-write on the whole open book)


def open_paper(*a, **k):
    with _OPEN_LOCK:
        return _open_paper_unlocked(*a, **k)


def ensure_open(pos: dict) -> bool:
    """Re-inserts a position that vanished from the open book (lost write). True when it had to be restored."""
    with _OPEN_LOCK:
        book = _open()
        if pos["id"] in book:
            return False
        book[pos["id"]] = pos
        state.set_value(OPEN_KEY, book)
        return True


def _open_paper_unlocked(chain: str, token: str, source: str, signal: str, usd: float,
               entry_mcap: Optional[float], band: Optional[str] = None,
               liquidity_usd: Optional[float] = None, tags: Optional[dict] = None,
               now: Optional[float] = None, strategy: str = "stage",
               guard: Optional[str] = None, exit_profile: Optional[str] = None,
               module: Optional[str] = None, live: bool = False,
               volume_usd: Optional[float] = None) -> Optional[dict]:
    """Opens one paper position; no-op if the same (chain, token, source) is
    already open, the chain has no buy path, or the price is unknown."""
    if chain not in PAPER_CHAINS or not token or not entry_mcap or entry_mcap <= 0 or not usd:
        return None
    # Oct 13 2026 (Ali: "retire"): the legacy stage1 / scalper / quick paper traders opened $22-25 positions
    # outside the books and lost $2,298 on 1,045 trades. Sniper entries (strategy "early") are unaffected;
    # LEGACY_PAPER_ENABLED=true brings the old traders back. Positions already open are still managed.
    if strategy in ("stage", "scalper", "quick") and os.environ.get("LEGACY_PAPER_ENABLED", "false").lower() != "true":
        return None
    now = now if now is not None else time.time()
    book = _open()
    pid = f"{source}:{chain}:{token}"
    if pid in book or len(book) >= MAX_OPEN:
        return None
    try:
        from layers import modules as _mods
        module = module or _mods.for_paper(source, signal)
    except Exception:  # noqa: BLE001
        module = module or "own"
    # 11 Nov 2026 (Claude, Ali's core1/core2 pile-in review): real-data finding -- every single
    # historical case where core1 AND core2 both opened the exact same coin (4/4 cases, all same
    # chain+entry_mcap within seconds of each other) ended in either a double loss or a split
    # result (one side wins small, the other loses) -- never a double win. Unlike sprint+compound's
    # own frequent same-coin overlap (which is mostly profitable on BOTH sides and is deliberately
    # left untouched -- see CHANGES_11NOV2026.md), core1/core2 doubling up on each other adds
    # redundant risk with no offsetting upside in the data so far. This does NOT block sprint or
    # compound from entering the same coin as anyone, including core1/core2 -- only core1<->core2
    # mutual pile-ins are blocked, and only for CORE12_MUTUAL_BLOCK_MIN minutes (short -- this is
    # about the same-instant pile-in case, not a long-lived re-entry ban like NO_POP_REENTRY_BLOCK_MIN).
    if module in ("core1", "core2"):
        _other = "core2" if module == "core1" else "core1"
        _block_min = float(os.environ.get("CORE12_MUTUAL_BLOCK_MIN", "3"))
        if state.cache_get(f"core12_open_recent:{_other}:{chain}:{token}", _block_min * 60):
            return None
        state.cache_set(f"core12_open_recent:{module}:{chain}:{token}", True)
    # 13 Nov 2026 (Claude, Ali's cross-module rug-pile-in review -- Sakura/inuhao incident):
    # real-data finding -- when a rug hits one module on a coin, the OTHER modules (including
    # sprint/compound, which are never blocked by the core1/core2 rule above) were still opening
    # or holding that same coin seconds later. Confirmed from real timestamps on today's incident:
    # core1 closed Sakura as rug_liquidity at ts=...572, but compound didn't even OPEN its own
    # Sakura position until ts=...596 -- 24 seconds after core1 had already seen it collapse.
    # That gap means a simple "any module saw a confirmed rug on this exact token, block
    # everyone (including sprint/compound) from entering it" check has real lead time to work
    # with here, unlike the instant-collapse case probation_sizing.py already documents as
    # structurally uncatchable. Unlike the core1/core2 mutual block above, this is NOT symmetric
    # by module pairing -- ANY module's confirmed rug blocks ALL modules (itself included, in
    # case of a stale/duplicate signal) from re-entering, for RUG_SIBLING_BLOCK_MIN minutes.
    # This only fires on a CONFIRMED rug close (see the two rug_liquidity close sites in
    # manage() below) -- never on a routine stop-loss/no-pop exit, which is a normal trade
    # outcome, not evidence the coin itself is dangerous for other modules to hold.
    _rug_block_min = float(os.environ.get("RUG_SIBLING_BLOCK_MIN", "10"))
    if state.cache_get(f"rug_seen:{chain}:{token}", _rug_block_min * 60):
        return None
    pos = {"id": pid, "module": module, "chain": chain, "token": token, "source": source, "signal": signal,
           "band": band, "tags": tags or {}, "usd": float(usd), "entry_mcap": float(entry_mcap),
           "peak_mcap": float(entry_mcap), "peak_set_ts": now, "opened_ts": now, "remaining": 1.0,
           # 10 Nov 2026 (Claude, Ali's finding-gap close-out): price_trace -- a capped,
           # append-only {ts, mult} list sampled once per live management cycle (same cycle
           # that already updates peak_mcap below, zero extra network/API calls). Fills the
           # exact data gap found during the EARLY_NO_POP_MIN backtest: entry_mcap/peak_mcap/
           # close-reason text gave no way to see WHERE a coin's price actually was between
           # entry and exit, only its whole-life peak and its value at the single cut moment.
           # Capped at PRICE_TRACE_MAX_POINTS (default 200 -- ~20min of history at the 6s
           # EARLY_MANAGE_SECONDS cadence, plenty for every observed no-pop/hard-stop cut,
           # which all closed within 7min) so this can never grow unbounded on a long-lived
           # core2 moonshot runner. Oldest points drop off the front once the cap is hit.
           "price_trace": [], "breakeven_locked": False, "ladder_scale": 1.0, "rungs_fired": [],
           "proceeds_usd": 0.0, "cost_pct": _cost_pct(chain, usd, liquidity_usd),
           # 27 Oct 2026: liquidity_usd was accepted as a parameter and used ONCE internally to compute
           # cost_pct, then thrown away -- never saved on the position record itself. Result: every single
           # closed trade in the whole history (253/253 sampled on core1) shows liquidity_usd as missing,
           # even on trades that died as rug_liquidity/written_off moments after entry. There was no way
           # to tell, after the fact, whether a losing trade had thin liquidity at entry or not -- which
           # defeats the actual point of paper testing (find the pattern that predicts losers). Now stored
           # so every future trade carries its real entry liquidity for analysis.
           "liquidity_usd": liquidity_usd,
           "unpriced_cycles": 0, "events": [], "strategy": strategy, "tp_done": False,
           "guard": guard or "n/a", "exit_profile": exit_profile, "live": bool(live)}
    if strategy == "early":
        # pre-early coins: fills are slower/worse than the quoted price (curve moves, priority fee, 1% venue fee)
        pos["cost_pct"] = max(pos["cost_pct"], float(os.environ.get("EARLY_PAPER_COST_PCT", "0.10")))
    # 9 Nov 2026 (Ali, CHANGES_9NOV2026.md item 5 -- real incident: a robinhood_chain position lost
    # $416.52 (-99.1%) when liquidity collapsed from $27,472 to $0.2 between two consecutive 6s
    # management cycles -- confirmed structurally uncatchable by any cycle-based detection, since
    # the collapse completes before a second reading exists to compare against. Probation sizing
    # opens new robinhood_chain/base positions at a REDUCED fraction of their intended stake and
    # tops up to full size only after liquidity reads stable for 2 consecutive cycles (~12s) -- see
    # probation_sizing.py's own module docstring for the full mechanism and honesty flags. Ali's
    # explicit design requirement: gradual, evidence-based scale-up, not a permanent haircut, so a
    # confirmed-good entry still captures full upside from the point it proves itself onward.
    if _probation_sizing_enabled():
        from probation_sizing import start_probation
        start_probation(pos, full_usd=pos["usd"])
    book[pid] = pos
    state.set_value(OPEN_KEY, book)
    # 16 Dec 2026 (Ali, explicit request): per-trade REASONING LOG -- every opened
    # position (paper or real-mirrored) gets one OPEN row in logs/trade_reasons.jsonl,
    # carrying the same id (pos["id"], already unique per chain:token:source) the
    # matching CLOSE row will reuse. Logging-only, wrapped in try/except so a failure
    # here can never break a real position open -- the position above is already fully
    # committed to the book before this runs.
    try:
        # 25 Dec 2026 (Ali, explicit request): pass liquidity_usd/volume_usd through to the
        # reasoning log too. liquidity_usd was already accepted here and stored on pos[] since
        # 27 Oct 2026 (see the comment above) but was never forwarded into this specific log
        # call -- it's in scope, so this is a zero-risk one-line addition, not a new fetch.
        # volume_usd is new: solana's own entry code (worker_early_watch.py) already computes a
        # live 5-min volume figure at the decision point but had nowhere to hand it off to; this
        # parameter is optional/default-None so base/robinhood_chain callers that never pass it
        # are completely unaffected.
        reasoning_log.log_open(pos["id"], chain, token, module, (tags or {}).get("name"),
                               pos["usd"], pos["entry_mcap"], signal, (tags or {}).get("confirmations"),
                               f"opened via {module} on signal={signal!r}, band={band!r}, "
                               f"confirmations={(tags or {}).get('confirmations')}", now=now,
                               liquidity_usd=liquidity_usd, volume_usd=volume_usd)
    except Exception:  # noqa: BLE001
        pass
    return pos


def update_live_fields(pos: dict) -> bool:
    """8 Nov 2026 (Ali, live-wiring build): persists the live_* fields (live, live_attempted,
    live_ok, live_reason, live_tx, live_amount_tokens, live_amount_tokens_original) that
    multichain_sniper.act()'s real-buy hook sets on a just-opened position's in-memory dict,
    back onto the SAME position inside OPEN_KEY's book. open_paper() already returns before
    this hook runs (it has to -- the real buy itself can take a few seconds and must never hold
    _OPEN_LOCK while a network call is in flight, the same reasoning swap_out()/manage() already
    follow for their own real-money mirror calls), so this is a second, deliberately separate,
    short read-modify-write under the same lock. Re-reads the book fresh (not the caller's
    possibly-stale snapshot) and does nothing if the position is no longer open (closed/evicted
    between the buy attempt and this call) rather than resurrecting it. True if the update was
    applied."""
    with _OPEN_LOCK:
        book = _open()
        current = book.get(pos.get("id"))
        if current is None:
            return False
        for field in ("live", "live_attempted", "live_ok", "live_reason", "live_tx",
                      "live_amount_tokens", "live_amount_tokens_original"):
            if field in pos:
                current[field] = pos[field]
        book[pos["id"]] = current
        state.set_value(OPEN_KEY, book)
        return True


def _sell(pos: dict, pct_of_original: float, mcap: float, why: str, now: float, mechanism: Optional[str] = None):
    # 9 Nov 2026 (Claude, Option1/Option2 test build): optional `mechanism` tag --
    # "option1_fast_trim" / "option2_liquidity_trigger" / None (baseline/unmodified
    # behavior) -- recorded on the event so an 8-10h combined live run can be split
    # into "what Option 1 alone contributed" / "what Option 2 alone contributed" /
    # the real combined result, all from ONE run. Does not change any dollar math;
    # every existing call site that doesn't pass mechanism behaves byte-for-byte as
    # before (mechanism=None, same event shape plus one extra always-present key).
    pct = min(pct_of_original, pos["remaining"])
    if pct <= 0:
        return
    mult = mcap / pos["entry_mcap"]
    if mult > MAX_SELL_MULT:
        # 23 Dec 2026 (Ali, "fix all" -- corrupted-PnL fix, see MAX_SELL_MULT comment above):
        # this mult is impossible for a real exit at this point -- log it plainly (so it stays
        # visible/auditable rather than silently vanishing) and clamp it rather than letting a
        # feed glitch book a multi-million-dollar paper "win".
        try:
            print(f"[paper_ledger] MULT CAPPED: {pos.get('id')} raw_mult={mult:.2f} "
                  f"clamped_to={MAX_SELL_MULT:.2f} mcap={mcap!r} entry_mcap={pos.get('entry_mcap')!r}")
        except Exception:  # noqa: BLE001
            pass
        mult = MAX_SELL_MULT
    proceeds = pos["usd"] * pct * mult * (1.0 - pos["cost_pct"])
    if pos.get("live"):
        # 8 Nov 2026 (Ali, live-wiring build): FIXED -- this used to always call
        # pumpportal_exec.sell(), which is Solana/pump.fun-ONLY (gated on PUMPPORTAL_API_KEY).
        # Every position this hook actually arms is robinhood_chain/base (see
        # multichain_sniper.act()'s buy-side hook -- solana/bsc are never live-armed), so the
        # old call silently did nothing for every real position that could ever reach here: no
        # exception (pumpportal_exec.sell() fails soft with {"ok": False, "reason": "no key"}
        # rather than raising), so this was never visibly broken, just quietly a no-op. Routed
        # now through swap_executor.execute_sell(chain, ...), the correct chain-generic real
        # sell, using a REAL token quantity derived from live_amount_tokens (the actual filled
        # amount from the buy) rather than the paper position's fractional "remaining" field --
        # execute_sell() needs real tokens to sell, not a fraction of a paper USD stake.
        try:                                   # mirror the exit on the real position (sell is never blocked by the kill switch)
            # pct is a fraction of the ORIGINAL stake (same convention _sell() has always used
            # for the paper usd/proceeds math above) -- so it must be multiplied against the
            # ORIGINAL real token quantity, never against whatever's currently left. live_amount_tokens
            # is mutated after every real sell (see below) to track what's CURRENTLY held for
            # reporting/audit, so it is the wrong number to multiply pct against here -- doing so
            # (an earlier version of this fix did exactly that) silently oversold every rung after
            # the first, scaling each fraction against an already-shrunk base instead of the fixed
            # original one. live_amount_tokens_original is set once by the buy hook and NEVER
            # mutated again, specifically so this calculation always has the correct fixed base.
            live_tokens_original = pos.get("live_amount_tokens_original")
            if live_tokens_original and pos["chain"] in ("robinhood_chain", "base"):
                tokens_to_sell = float(live_tokens_original) * pct
                if tokens_to_sell > 0:
                    from executor import swap_executor
                    _result = swap_executor.execute_sell(pos["chain"], pos["token"], tokens_to_sell, why)
                    pos["live_last_sell_ok"] = bool(_result.ok)
                    pos["live_last_sell_reason"] = _result.reason
                    if _result.ok and _result.filled_amount_tokens:
                        # live_amount_tokens tracks what's CURRENTLY held, for reporting only --
                        # never read back into this calculation (see live_tokens_original above).
                        current_held = pos.get("live_amount_tokens")
                        if current_held is not None:
                            pos["live_amount_tokens"] = max(0.0, float(current_held) - float(_result.filled_amount_tokens))
        except Exception as _live_sell_exc:  # noqa: BLE001
            try:
                pos["live_last_sell_ok"] = False
                pos["live_last_sell_reason"] = f"live sell hook raised: {_live_sell_exc}"
            except Exception:  # noqa: BLE001
                pass
    pos["proceeds_usd"] += proceeds
    pos["remaining"] = max(0.0, pos["remaining"] - pct)
    pos["events"].append({"ts": now, "why": why, "pct": round(pct, 4), "mult": round(mult, 3),
                          "usd": round(proceeds, 2), "mechanism": mechanism})


def _close(pos: dict, exit_type: str, reason: str, now: float) -> dict:
    pos["closed_ts"] = now
    pos["exit_type"] = exit_type
    pos["close_reason"] = reason
    pos["pnl_usd"] = round(pos["proceeds_usd"] - pos["usd"], 4)
    pos["pnl_pct"] = round(pos["pnl_usd"] / pos["usd"] * 100, 2) if pos["usd"] else 0.0
    pos["win"] = pos["pnl_usd"] > 0
    # 16 Dec 2026 (Ali, explicit request): per-trade REASONING LOG -- every closed position
    # (win or loss, no filtering to winners only) gets one CLOSE row in
    # logs/trade_reasons.jsonl, same "id" as its OPEN row so the two can be joined.
    # Logging-only, wrapped in try/except so a failure here can never break a real close --
    # every field on pos above is already final by this point.
    try:
        reasoning_log.log_close(pos.get("id"), pos.get("chain"), pos.get("token"), pos.get("module"),
                                exit_type, reason, pos["pnl_usd"], pos["pnl_pct"],
                                pos.get("opened_ts"), now=now)
    except Exception:  # noqa: BLE001
        pass
    return pos


def _force_close_rug_siblings(book: dict, chain: str, token: str, rugged_module: str, now: float) -> list:
    """13 Nov 2026 (Claude, Ali's Sakura/inuhao incident review): called the instant any module
    closes a position as rug_liquidity or rug_liquidity_early. Finds every OTHER module's
    position still open on this exact (chain, token) in the current book and force-closes it
    too, instead of leaving it to that module's own independent liquidity check to eventually
    catch up -- which is exactly what let sprint and compound both ride Sakura/inuhao down after
    core1 had already seen liquidity collapse to near-zero (confirmed from real timestamps: core1
    closed Sakura ~24s before compound even opened its own position on it).

    Prices the forced close at the rugged position's OWN entry_mcap * 0.01, the same convention
    the dead-liquidity rug_liquidity close already uses just above -- a drained pool cannot be
    sold into for real value, so this does not pretend the sibling got a better exit than the
    position that actually detected the rug. Tagged exit_type="rug_liquidity_sibling" (distinct
    from "rug_liquidity"/"rug_liquidity_early") specifically so this is never confused in the
    data with a position that independently detected its own rug -- it is always clear from the
    exit_type alone that this close was triggered BY a sibling's rug, not by this position's own
    liquidity reading.

    HONEST LIMITATION: this only helps when the siblings' entries/exits are spread out enough in
    time for this to matter (confirmed true for Sakura/inuhao: 9-30s real spread) -- an instant,
    single-tick collapse that catches every module in the exact same cycle is still uncatchable
    by this or any other cycle-based mechanism, same limitation probation_sizing.py already
    documents for the entry side."""
    closed = []
    for sibling_pid, sibling_pos in list(book.items()):
        if sibling_pos.get("chain") != chain or sibling_pos.get("token") != token:
            continue
        if sibling_pos.get("module") == rugged_module:
            continue  # the position that already closed itself above; nothing left to do here
        fallback_mcap = sibling_pos.get("entry_mcap", 0) * 0.01
        _sell(sibling_pos, sibling_pos["remaining"], fallback_mcap,
              f"sibling module '{rugged_module}' saw this token rug", now,
              mechanism="rug_sibling_force_close")
        closed.append(_close(sibling_pos, "rug_liquidity_sibling",
                              f"force-closed: {rugged_module} detected rug on same token", now))
        # 13 Nov 2026 (Claude, real incident found live by Ali the same night this shipped):
        # this mutates the SAME book dict manage()'s outer loop is iterating (over a
        # list(book.items()) snapshot taken before this ran). If the outer loop later reaches
        # one of the keys just removed here -- e.g. that position's own independent liquidity
        # check also firing in this same pass -- its own "del book[pid]" raised KeyError and
        # crashed manage() entirely, silently skipping every remaining position in that cycle
        # (confirmed from logs/local_early-watch.log: dozens of these KeyError tracebacks,
        # one per cycle, for hours -- the real reason 12 robinhood_chain/base positions stayed
        # last_mcap=None long after the GeckoTerminal/PumpPortal fixes shipped: manage() never
        # got far enough into the book to price them). Fixed by making every "del book[x]" in
        # this function and in manage() below a book.pop(x, None) instead -- same removal when
        # the key is present, a safe no-op when a sibling-close already removed it, no change
        # to any actual close/exit/write-off decision.
        book.pop(sibling_pid, None)
    return closed


EARLY_RUNG_PCT = {
    "sprint": {1.2: 0.20, 1.6: 0.20, 2.5: 0.15, 5: 0.10},
    "core1": {1.3: 0.10, 2: 0.15, 4: 0.15, 10: 0.10},
    "core2": {1.5: 0.05, 3: 0.10, 8: 0.10, 20: 0.10},
    "compound": {1.3: 0.15, 2: 0.10, 3: 0.10},
}  # mirrors EARLY_RULES's ladder (fraction of ORIGINAL stake sold at each rung) -- kept as its
   # own lookup since EARLY_RULES bundles in stop/trail too and smart_swap_out() only needs this.


def _secured_profit_score(pos: dict, module_id: str) -> float:
    """8 Nov 2026 (Ali, compound cash-lock fix): how much of this position's OWN profit-taking
    design is already banked, weighted against how far it's giving back from its peak -- Ali's
    own criterion: 'the swap out should be done to that position which has secured likely the
    most of the profit... and you are assessing that it will not go any further... a SMART
    swap out, not just the oldest position.' Higher score = more already secured + more sign
    of having topped out = safer and more sensible to close now. pct_sold: fraction of the
    ORIGINAL stake already banked via rungs_fired (a position at the 2x+ rung has only 15-25%
    of itself still actually at risk/reward, vs 75-100% for one that's only hit its first rung).
    giveback: how far current price has pulled back from this position's own peak (an actively
    retracing position has more real evidence of having topped out than one still sitting flat
    at its high, even though peak_mult alone looks identical for both)."""
    entry = pos.get("entry_mcap") or 0
    last = pos.get("last_mcap") or 0
    peak = pos.get("peak_mcap") or 0
    if not entry or not last or not peak:
        return -1.0
    ladder = EARLY_RUNG_PCT.get(module_id, {})
    rungs = [float(r) for r in (pos.get("rungs_fired") or [])]
    pct_sold = sum(ladder.get(r, 0.0) for r in rungs)
    giveback = max(0.0, (peak - last) / peak) if peak else 0.0
    # Weighted toward pct_sold (the real, already-locked-in signal) with giveback as a secondary
    # tiebreaker among positions at the same rung depth -- a position that has given back more
    # from its peak has more real evidence of having topped out than one still sitting at it.
    return pct_sold + giveback * 0.25


def _smart_swap_candidate(book: dict, module_id: str):
    """8 Nov 2026 (Ali): picks the single best position to close when NO stale/dead loser
    qualifies in swap_out()'s original pass -- used for compound only (see swap_out()'s
    docstring). Ranks every open, non-live, early-strategy position in this module by
    _secured_profit_score() (highest = most profit already locked in + most sign of having
    topped out) and returns the single best (pid, pos) tuple, or None if nothing is open.
    Ali's own words: 'the position which has secured likely the most of the profit... and you
    are assessing that it will not go any further... a smart swap out, not just the oldest.'"""
    best = None
    best_score = None
    for pid, pos in book.items():
        if pos.get("strategy") != "early" or _module_of(pos) != module_id or pos.get("live"):
            continue
        if not pos.get("last_mcap") or not pos.get("entry_mcap"):
            continue  # never priced yet -- nothing to score
        score = _secured_profit_score(pos, module_id)
        if best_score is None or score > best_score:
            best, best_score = (pid, pos), score
    return best


def swap_out(module_id: str, now: Optional[float] = None) -> Optional[dict]:
    """Slot swap (Oct 13 2026): frees a slot for a STRONG new signal by closing this module's stalest flat position.
    Only a position that is old (>= SWAP_MIN_AGE_MIN, default 45), never ran (peak < 1.5x) and is not deep in the
    red (>= SWAP_MIN_MULT, default 0.75x -- anything lower is left to its own stop) qualifies; the oldest goes first.
    The loss is bounded (<= 25% + cost) and the stake goes back to the book. Returns the closed row or None.

    8 Nov 2026 (Ali): for compound ONLY, falls through to smart_swap_out() when no stale/dead loser
    qualifies above -- compound's real problem is being cash-locked behind several already-
    profitable positions (all with rungs_fired, which permanently excludes them from the ORIGINAL
    logic above), not dead coins. sprint/core1/core2 keep the original losers-only behavior
    unchanged -- they have no separately-proven positive edge yet, so closing a winner early to
    free a slot for them is not justified the way it is for compound."""
    now = now if now is not None else time.time()
    min_age = float(os.environ.get("SWAP_MIN_AGE_MIN", "45")) * 60.0
    min_mult = float(os.environ.get("SWAP_MIN_MULT", "0.75"))
    book = _open()
    best = None
    for pid, pos in book.items():
        if pos.get("strategy") != "early" or _module_of(pos) != module_id or pos.get("live"):
            continue
        last = pos.get("last_mcap")
        if not last or now - pos["opened_ts"] < min_age:
            continue
        if pos["peak_mcap"] / pos["entry_mcap"] >= 1.5 or last / pos["entry_mcap"] < min_mult or pos.get("rungs_fired"):
            continue
        if best is None or pos["opened_ts"] < best[1]["opened_ts"]:
            best = (pid, pos)
    swap_reason = "slot_swap"
    allow_weak = os.environ.get("COMPOUND_SWAP_ALLOW_WEAK", "1") not in ("0", "false", "False")
    if best is None and module_id == "compound" and allow_weak:
        best = _smart_swap_candidate(book, module_id)
        swap_reason = "smart_slot_swap"
    if best is None:
        return None
    pid, pos = best
    mult = pos["last_mcap"] / pos["entry_mcap"]
    _sell(pos, pos["remaining"], pos["last_mcap"], swap_reason, now)
    row = _close(pos, swap_reason, f"swapped out at {mult:.2f}x to free a slot for a stronger signal", now)
    book.pop(pid, None)
    # 6 Nov 2026: OPEN_KEY and CLOSED_KEY must be read, modified, AND written as one atomic unit --
    # see state.atomic_multi_fn()'s docstring for the full investigation (two separate writes lost
    # trades to a torn read; even one combined write still lost trades because the NEW closed-list
    # value was computed from a pre-lock read, so two concurrent closers could clobber each other).
    def _apply(cur):
        closed_now_list = cur.get(CLOSED_KEY) or []
        return {OPEN_KEY: book, CLOSED_KEY: _dedupe_closed(list(closed_now_list) + [row])[-MAX_CLOSED_KEPT:]}
    state.atomic_multi_fn([OPEN_KEY, CLOSED_KEY], _apply)
    return row


def _manage_scalper(pos: dict, mcap: float, now: float) -> bool:
    """Compound-scalper exits (executor.compound_scalper.scalp_exit_decision)
    on a paper position. Returns True when the position closed."""
    from executor.compound_scalper import scalp_exit_decision
    mult = mcap / pos["entry_mcap"]
    peak = pos["peak_mcap"] / pos["entry_mcap"]
    d = scalp_exit_decision(mult, peak, (now - pos["opened_ts"]) / 60.0, pos.get("tp_done", False),
                            pos.get("exit_profile"))
    if not d.should_exit:
        return False
    if d.exit_type == "take_profit_partial":
        _sell(pos, d.pct_to_sell, mcap, d.exit_type, now)
        pos["tp_done"] = True
        return False
    _sell(pos, pos["remaining"], mcap, d.exit_type, now)
    _close(pos, d.exit_type, d.reason, now)
    return True


# 20 Oct 2026: the "trail" fraction below is how close to peak we REQUIRE
# before selling (mult <= peak * trail), so giveback = 1 - trail. Checked
# against 215 closed trailing_stop trades: configured giveback was 30-55%,
# but the ACTUAL giveback (peak vs. what we sold at) was a median of 64% --
# these coins move in violent jumps between our 20s/60s polls and thin
# liquidity means the price we see often isn't fully sellable anyway. A
# tighter trigger can't fix the poll-gap/liquidity gap, but it narrows how
# far price has to fall before we even START trying to sell, which is the
# one lever available without redesigning the monitor. Tightened +8-10pts
# per lane (fast_moon left alone -- it's the explicit lottery/runner lane).
# 31 Oct 2026 (Ali): added a sub-2x rung at 1.3x to sprint/core1/core2/compound (dev_list/
# leaderboard/fast_* untouched -- no evidence pulled for those yet). Root cause found while
# diagnosing why sprint lost money today while compound won on the SAME filtered coin pool: sprint's
# one loss (-$99.17, a robinhood_chain coin that ran to 1.81x peak then rugged to $0 liquidity) and
# 8 of compound's 10 rug losses today ALSO peaked between 1.0x-1.96x -- below the OLD first rung
# (2x), so every one of them got ZERO profit protection despite running up first. Backtest across
# all 246 historical sprint/compound/core1/core2 "early"-strategy trades (entry/peak/final-pnl
# replay -- an approximation, not a tick-by-tick resim, since that's the data actually stored):
# a 1.3x rung affects 29 trades (11 for compound alone), only 2 of which are made (trivially) worse
# off, for a total backtested improvement of +$342-393 depending on take-fraction, and flips
# sprint's own historical total from -$15.43 to a small positive. Take-fraction kept PER-MODULE
# rather than flat, matching each book's existing risk design: compound's existing ladder already
# takes much more at 2x (60%) than sprint/core1/core2 (20%), so its new sub-rung takes more too
# (25%, not flat 20% -- the backtest kept improving past 25% up to 35%+, but that is overfit to a
# small 11-trade compound sample, 3 of which are already-winners whose upside would get trimmed
# harder than the evidence justifies; 25% captures most of the benefit, +$341 of the available
# +$393, without choking compound's actual profit engine). Sprint/core1/core2 use the more
# conservative 15%, consistent with their own existing first-rung weighting and their role as the
# more aggressive/moonshot-oriented books where more should still ride past 1.3x.
EARLY_RULES = {
    # 2 Nov 2026 (Ali audit): rebalanced core1/core2/sprint's early rungs from
    # (0.15, 0.20, 0.15, 0.10) -- which sold 60% by 10x, leaving only 40% to ride a real
    # moonshot -- to (0.10, 0.15, 0.15, 0.10), selling 50% by 10x and leaving 50% to ride.
    # Real data (63 closed trades, 1.5 days): a $50 stake needs its runner alone to hit
    # ~50,000x to reach $1M -- no single realistic coin move gets there, so the fix isn't
    # "ride more of one coin," it's "keep slightly more of every real winner so repeated
    # trades compound faster." See EARLY_TRAIL_RATCHET below for the matching trail change.
    # 7 Nov 2026 (Ali): sprint/core1/core2 previously shared this EXACT ladder despite having
    # different targets/horizons/stake sizes -- same coin, same signal, same exit, so all three
    # moved together instead of actually differentiating. Ali: "what's the point of having all
    # these three modules when they have everything identical... There should be some difference
    # in them." Redesigned each to match its already-stated identity (see BOOKS in executor/books.py):
    #   sprint (4-day target, now $20k, shot_pct 0.30 -- biggest stakes, fastest horizon): take
    #     MORE profit earlier so frequent wins compound the book quickly, matching its "sprint" role.
    #   core1 (30-day, $125k, shot_pct 0.20): kept close to the original balanced ladder --
    #     the genuine middle ground between sprint's speed and core2's patience.
    #   core2 (180-day, $1M, shot_pct 0.10 -- smallest/most conservative stakes, lowest
    #     TIER_BOOK_SCALE 0.6): take LESS profit on the early rungs, reserving more of the
    #     position for a real moonshot attempt -- see the uncapped carve-out in _manage_early()
    #     below (core2 only), which lets 20-25% of a position that proves itself past 8x ride with
    #     NO trailing stop at all, exiting only via the dead-coin/24h-hold safety nets.
    "sprint": ({1.2: 0.20, 1.6: 0.20, 2.5: 0.15, 5: 0.10}, 0.40, 0.50),
    # lane: (take-profit ladder {mult: fraction of original}, hard stop mult, trail-from-peak mult after 2x -- unused when a ratchet is defined below, kept as the fallback)
    "core1": ({1.3: 0.10, 2: 0.15, 4: 0.15, 10: 0.10}, 0.35, 0.50),
    "core2": ({1.5: 0.05, 3: 0.10, 8: 0.10, 20: 0.10}, 0.45, 0.50),  # tighter hard stop (0.45, not wider) -- small conservative stakes, cut losers fast, reserve risk tolerance for proven winners via the carve-out instead
    "dev_list": ({2: 0.40, 4: 0.25, 10: 0.15}, 0.55, 0.68),
    # FAST module (14 Oct 2026): earlier first slice, trail starts at 1.4x (see EARLY_TRAIL_AFTER), big runner
    "fast_sprint": ({1.4: 0.30, 2.5: 0.20, 6: 0.15, 15: 0.10}, 0.55, 0.65),
    "fast_core": ({1.5: 0.20, 3: 0.20, 8: 0.10}, 0.45, 0.60),
    "fast_moon": ({5: 0.10, 20: 0.10}, 0.50, 0.50),                 # lottery: 80% rides, trail starts at 3x -- left as-is
    "compound": ({1.3: 0.15, 2: 0.10, 3: 0.10}, 0.70, 0.78),
    "leaderboard": ({2: 0.50, 3: 0.50}, 0.65, 0.78),
}


EARLY_TRAIL_AFTER = {"fast_sprint": 1.4, "fast_core": 1.5, "fast_moon": 3.0}      # peak multiple from which the trailing stop replaces the hard stop (default 2.0)

# 2 Nov 2026 (Ali audit): core1/core2/sprint's flat 50%-giveback trailing stop was confirmed (real
# closed-trade replay) to flush genuine moonshots before their own ladder's 4x/10x rungs could fire
# -- e.g. one real ELONPAD trade peaked 8.23x and exited at 3.64x, giving back 56%. The 2x-4x band
# is NOT changed (37% of the sample peaks there and that band is working fine as-is); only runs that
# prove themselves past 4x get a tighter, ratcheting giveback, so a confirmed real mover keeps more
# of its gain the higher it climbs, instead of one flat percentage applying everywhere.
# 7 Nov 2026 (Ali): differentiated to match each book's role (see EARLY_RULES comment above for
# the full reasoning) -- sprint locks profit tightest (fast-compounding role), core1 unchanged
# (the genuine middle), core2 gives a proving coin the most early room since its whole point is
# patience, then hands a slice of anything that clears 8x to the uncapped carve-out below instead
# of ratcheting it at all past that point.
EARLY_TRAIL_RATCHET = {
    "sprint": ((1.8, 0.55), (3.0, 0.65), (6.0, 0.75)),
    "core1": ((2.0, 0.50), (4.0, 0.60), (8.0, 0.70)),
    "core2": ((2.5, 0.45), (5.0, 0.55)),   # no 8x+ band -- CORE2_MOONSHOT_CARVEOUT_PCT takes over there instead
    # 23 Nov 2026 (Ali, robinhood_chain/base compound review): compound had NO ratchet at all --
    # it fell back to its flat EARLY_RULES trail (0.78, i.e. a constant 22% giveback-from-peak)
    # no matter how high the peak went. Verified against real paper_closed_positions: zero closed
    # RHC/Base compound trades exist yet to calibrate against (real compound trading on those
    # chains has not produced a single closed position), so this is sized off the ONLY evidence
    # that exists -- the shadow_compound_sim RHC/Base results. 4 real sim trades peaked >3x; a
    # ratchet at these bands would have captured roughly +$225-$282 more across them combined
    # (computed directly from each trade's logged peak_mcap/last_mcap, not estimated). Bands
    # mirror core1's proven pattern (compound sits closest to core1 in risk profile) rather than
    # inventing new numbers with no real-data backing.
    # 24 Nov 2026 (Ali: "investigate the losses, propose a fix, give me the real number"):
    # added the missing 2.0x band. Before this, compound's trail armed at 2.0x (EARLY_TRAIL_AFTER)
    # but the ratchet's first tightening band didn't start until 3.0x -- so every position peaking
    # between 2.0x and 3.0x (several real robinhood_chain/base trades, 23-24 Nov) fell back to the
    # flat EARLY_RULES giveback (0.78, i.e. a 22% giveback from peak) with no ratchet protection at
    # all in that whole band. 0.82 is a modest 4-point tightening in the same step-size as the
    # existing bands (0.85->0.90->0.93, each ~2-5 points tighter) -- not an aggressive guess.
    # NOTE: a precise before/after dollar figure for this exact change was explicitly NOT estimated
    # from the pre-24-Nov close log -- that log only records entry/peak/last/pnl per position, not
    # remaining%% or the live price path after peak, so for a laddered position (partial rungs
    # already sold) a dollar estimate built from pnl alone would be fabricated, not measured. The
    # logging added in this same change (remaining_pct_at_trail_check, price_trace_tail) exists
    # specifically so the next review of this band change has real numbers instead of a guess.
    "compound": ((2.0, 0.82), (3.0, 0.85), (5.0, 0.90), (8.0, 0.93)),
}   # (activation_peak_mult, giveback_lock_pct) bands, checked highest-first; a book not listed keeps its flat trail from EARLY_RULES


def _ratchet_trail(exit_profile: str, peak_mult: float, fallback_trail: float) -> float:
    """Returns the giveback-lock fraction (how much of PEAK the trailing-stop exit price
    locks in) for the current peak. Higher peak -> tighter lock (more of the real gain is
    protected), matching EARLY_TRAIL_RATCHET's bands for this profile; unlisted profiles or a
    peak below the lowest band fall back to the book's flat EARLY_RULES trail unchanged."""
    bands = EARLY_TRAIL_RATCHET.get(exit_profile)
    if not bands:
        return fallback_trail
    lock = fallback_trail
    for activation, pct in bands:
        if peak_mult >= activation:
            lock = pct
    return lock


PRICE_TRACE_MAX_POINTS = int(os.environ.get("PRICE_TRACE_MAX_POINTS", "200"))


def _manage_early(pos: dict, mcap: float, now: float) -> bool:
    """Exit engine for sniper entries (strategy 'early'): partial take-profits,
    hard stop, trailing stop on the runner after 2x, dead-coin time stop.
    Returns True when the position closed."""
    ladder, stop, trail = EARLY_RULES.get(pos.get("exit_profile") or "", EARLY_RULES["core1"])
    stop = float(os.environ.get("EARLY_STOP_MULT", stop)) if not str(pos.get("exit_profile") or "").startswith("fast_") else stop
    ta = EARLY_TRAIL_AFTER.get(pos.get("exit_profile") or "", 2.0)
    mult = mcap / pos["entry_mcap"]
    peak = pos["peak_mcap"] / pos["entry_mcap"]
    age_min = (now - pos["opened_ts"]) / 60.0
    # 2 Dec 2026 (Ali: "investigate thoroughly, is the no-pop explosion caused by a code
    # change, A/B test it against the full dataset") -- confirmed root cause via replay
    # against 83 real closes with both entry prices logged: the 29 Nov 2026 confirm-fresh-
    # entry fix (944cd302, shadow_compound_sim_v3.py's _confirm_entry_price /
    # executor/compound_scalper.py's _confirm_entry_mcap) correctly fixed the 0.70x
    # hard-stop blow-through problem it targeted, but as an unintended side effect it also
    # moved the NO-POP yardstick: entry_mcap is now the freshest, often-already-elevated
    # price at the literal moment of opening (median +12.23$ vs scan-time price across
    # all opens; the coin's real pre-entry move already happened). Measuring "did it pop"
    # from that already-high entry point systematically mislabels real (if modest) pumps as
    # "never moved" -- confirmed on 22 of 83 testable historical closes (26.5$), 8 of
    # which cleared compound's actual first take-profit rung (1.5x) under the fairer
    # scan-time yardstick. Zero cases found where this makes a genuinely dead coin look
    # falsely alive (one-directional, safe by construction -- scan_mcap is the earlier/lower
    # price in the large majority of cases, never a LATER one). Fix: the NO-POP CHECK ONLY
    # uses entry_scan_mcap (the pre-confirm scan-time price that actually triggered the
    # entry signal) when present on pos, falling back to entry_mcap unchanged for any
    # position that predates this field or never went through a confirm-fresh path (i.e.
    # every real-system early-lane position opened via multichain_sniper.py's open_paper(),
    # which was NEVER on the confirm-fresh path to begin with -- this fix is a no-op for all
    # of those, verified by the pos.get() default below). PnL, the hard stop, and the
    # take-profit ladder all keep using the confirm-fresh entry_mcap unchanged -- only the
    # no-pop pop-test's own denominator changes.
    _no_pop_entry_mcap = pos.get("entry_scan_mcap") or pos["entry_mcap"]
    _no_pop_peak = pos["peak_mcap"] / _no_pop_entry_mcap
    _no_pop_mult = mcap / _no_pop_entry_mcap
    # 9 Nov 2026 (Claude, Option 1 test build -- Ali: "smart fix to secure profits" after the
    # core1/core2/sprint rug-loss review): EARLY_TRIM_MULT multiplies each ladder rung's
    # take-profit fraction (default 1.0 = baseline, no change -- verified via backtest
    # sanity check against 167 real trades, $0.33 total diff). Backtested at 2.0 (double
    # every rung's sell fraction, still capped at what's left of the original stake) across
    # all 4 books: +$1,090.88 vs baseline $850.68 combined, 24/24 cross-validation splits
    # agreed in direction. Tagged "option1_fast_trim" only when the multiplier is actually
    # inflating the sale (>1.0) and it's genuinely selling MORE than the untouched rung would
    # have -- a baseline-rate sell (trim_mult<=1.0) is never tagged, so turning this on/off
    # via env var cannot retroactively relabel historical baseline behavior.
    # 9 Nov 2026 (Claude, after real-data cross-validation): applying EARLY_TRIM_MULT=2.0
    # uniformly to core2 lost money on at least one real historical moonshot (-$34 on a
    # +$138.73 trade) -- doubling core2's EARLY rungs (1.5x/3x/8x/20x) sells more of the
    # position BEFORE it reaches CORE2_MOONSHOT_TRIGGER_MULT (8x default), starving the
    # carve-out of exactly the position size it's designed to let ride. Ali's call (9 Nov
    # 2026): apply Option 1 fully on compound/sprint/core1, but on core2 only secure a
    # little extra profit on the EARLY rungs and leave the moonshot-adjacent rungs alone.
    # core2's ladder is {1.5: 0.05, 3: 0.10, 8: 0.10, 20: 0.10} -- CORE2_EARLY_TRIM_MULT
    # (separate, smaller-default knob) applies only to rungs strictly BELOW the moonshot
    # trigger (default 8.0x, same constant _manage_early() uses for the carve-out below),
    # so the 8x/20x rungs -- the ones immediately adjacent to/past the carve-out point --
    # always sell at their original, untouched fraction regardless of this setting.
    profile_name = pos.get("exit_profile") or ""
    if profile_name == "core2":
        # 9 Nov 2026: cross-validated sweep on real data (60 core2 trades, chronological
        # split) -- 1.0x=no change (halves disagree, net $0), 1.25x=+$34.84 (agrees),
        # 1.5x=+$46.42 (agrees, best net result that still agrees), 1.75x/2.0x flip to
        # disagreeing again (the moonshot-conflict problem returns). 1.5 is the default.
        _trim_mult = float(os.environ.get("CORE2_EARLY_TRIM_MULT", "1.5"))
        _moonshot_trigger = float(os.environ.get("CORE2_MOONSHOT_TRIGGER_MULT", "8.0"))
    else:
        # 9 Nov 2026: default stays 1.0 (safe no-op) in CODE -- Ali's decision ("apply
        # option 1...compound sprint core1") is deployed via .env (EARLY_TRIM_MULT=2.0),
        # not by changing this default, so the file itself never silently changes
        # behavior for ANY profile (including fast_sprint/fast_core/fast_moon/dev_list/
        # leaderboard, which were never part of this discussion) just by being copied in.
        _trim_mult = float(os.environ.get("EARLY_TRIM_MULT", "1.0"))
        _moonshot_trigger = None
    for tier, frac in sorted(ladder.items()):
        if str(tier) not in pos["rungs_fired"] and mult >= tier and pos["remaining"] > 1e-6:
            _rung_trim = _trim_mult if (_moonshot_trigger is None or tier < _moonshot_trigger) else 1.0
            sell_frac = min(frac * _rung_trim, pos["remaining"])
            _mech = "option1_fast_trim" if _rung_trim > 1.0 and sell_frac > frac else None
            _sell(pos, sell_frac, mcap, f"take profit {tier}x", now, mechanism=_mech)
            pos["rungs_fired"].append(str(tier))
    if pos["remaining"] <= 1e-6:
        _close(pos, "fully_sold", "every slice sold", now)
        return True
    why = None
    # 28 Oct 2026 (Ali): full-history solana pattern analysis -- 305 stop_loss trades, $5,924.39
    # lost, 55.1% of them ($3,829.03) NEVER moved above 1.05x even once in their entire life before
    # eventually crashing to the -65% hard stop at a median 89 seconds after entry. These coins show
    # no real buying pressure materializing at all post-entry -- the entry signal fired on a coin
    # that was already fading, not building momentum. Waiting the full distance to the hard stop
    # only matters on paper; with real capital it means riding a coin that was never going anywhere
    # all the way down instead of cutting it fast and freeing the slot/capital. EARLY_NO_POP_* lets
    # a coin that has shown zero upward movement within a short early window get cut well before the
    # hard stop would fire -- the data says these coins essentially never recover from "hasn't moved
    # yet" into a winner (every trailing_stop winner had already reached >=1.43x peak by the time its
    # exit fired, vs 1.05x median peak on the never-moved stop_loss population).
    no_pop_min = float(os.environ.get("EARLY_NO_POP_MIN", "1.5"))
    no_pop_mult = float(os.environ.get("EARLY_NO_POP_MULT", "1.05"))
    if why is None and age_min >= no_pop_min and _no_pop_peak < no_pop_mult and _no_pop_mult < no_pop_mult:
        why = ("stop_loss", f"no pop after {age_min:.1f} min ({_no_pop_mult:.2f}x, never reached {no_pop_mult}x)")
        # 11 Nov 2026 (Claude, Ali's "cut the 28 losses down" overnight review): real-data finding
        # -- of 26 no-pop losses in one overnight window, only 9 were genuinely unique dead coins;
        # the other 17 (65%, -$237.10 of -$328.59 total no-pop loss) were the SAME coin re-entered
        # by a DIFFERENT module within 1-5 minutes of the first module watching it fail to pop
        # (e.g. ZOLVA/WETH entered 6 times across sprint/core1/core2/compound, every single re-entry
        # under 5 minutes after the prior one's no-pop close). multichain_sniper.act() already has
        # a cross-book cache for "dead on arrival" (unpriceable) coins -- this extends the same
        # pattern to "proved itself a no-pop dead coin AFTER a normal priceable entry", a case the
        # dead-on-arrival check never covers (the coin WAS priceable, it just never moved). Tags the
        # coin the moment any module closes it as no-pop, so every other module refuses re-entry on
        # it for NO_POP_REENTRY_BLOCK_MIN minutes -- same TTL style as DEAD_ON_ARRIVAL_CACHE_TTL_SEC,
        # just shorter by default (these coins are not permanently dead the way an unpriceable pool
        # is, just unlikely to suddenly move again within the same short window every other book
        # would otherwise re-enter it in).
        try:
            state.cache_set(f"no_pop_recent:{pos['chain']}:{pos['token']}", True)
        except Exception:
            pass  # never let cache bookkeeping break the real close path below
    # 7 Nov 2026 (Ali): core2 moonshot carve-out -- "20-25% should bypass the ratchet entirely
    # and aim for that moonshot attempt." Once a core2 position proves itself past
    # CORE2_MOONSHOT_TRIGGER_MULT (default 8x -- the same point EARLY_TRAIL_RATCHET's old 8x band
    # used to start tightening for core2), carve CORE2_MOONSHOT_CARVEOUT_PCT (default 22%, i.e.
    # roughly the 20-25% Ali asked for) of the ORIGINAL position out of the normal trailing-stop
    # path entirely, one time only (moonshot_carved flag). That carved slice has no trailing stop
    # at all from this point on -- the only things that can still close it are the existing
    # dead-coin time-stop and the 24h max-hold safety net below, both unchanged and still real
    # protection against a position that reverses to zero and never recovers. The rest of the
    # position (remaining minus the carve-out) keeps being managed by core2's own (tighter, no
    # 8x+ band) EARLY_TRAIL_RATCHET exactly as before, so a real pullback after 8x still banks
    # real profit on the non-carved majority of the position.
    profile = pos.get("exit_profile") or ""
    if (profile == "core2" and not pos.get("moonshot_carved")
            and peak >= float(os.environ.get("CORE2_MOONSHOT_TRIGGER_MULT", "8.0"))):
        carve_pct = min(pos["remaining"], float(os.environ.get("CORE2_MOONSHOT_CARVEOUT_PCT", "0.22")))
        pos["moonshot_carved"] = True
        pos["moonshot_carve_pct"] = carve_pct
        pos["events"].append({"ts": now, "type": "moonshot_carveout", "peak_mult": round(peak, 2), "carved_pct": carve_pct})
    carved = pos.get("moonshot_carve_pct", 0.0) if pos.get("moonshot_carved") else 0.0
    fully_carved = carved > 0 and pos["remaining"] - carved <= 1e-6
    if why is None and peak < ta and mult <= stop:
        why = ("stop_loss", f"hard stop at {mult:.2f}x")
    elif peak >= ta and mult <= peak * _ratchet_trail(pos.get("exit_profile") or "", peak, trail):
        _trail = _ratchet_trail(pos.get("exit_profile") or "", peak, trail)
        if carved > 0 and not fully_carved:
            # Sell only the non-carved portion -- the carved slice rides on, untouched, no trailing stop.
            _sell(pos, pos["remaining"] - carved, mcap, "trailing_stop (non-carved portion)", now)
            return False
        elif carved <= 0:
            why = ("trailing_stop", f"{mult:.1f}x is {int((1 - _trail) * 100)}% below the {peak:.1f}x peak")
        # else: fully carved already (remaining == carved) -- no trailing-stop close here; the
        # dead-coin/24h-hold safety nets just below (checked with "if", not "elif", specifically
        # so a fully-carved position reaching this branch doesn't skip them) are the only things
        # that can still close it.
    # 20 Oct 2026: every time_stop exit in 1,090 paper trades fired at exactly
    # ~90 min (never earlier, never later -- it's a hard flush, not catching
    # a real reversal) with a median loss of -35% (range -9% to -67%), zero
    # wins out of 128. Cut the window in half: a coin that hasn't shown signs
    # of life by 45 min isn't going to recover by 90, and leaving it running
    # the extra 45 min only lets the loss drift further before the flush.
    # 7 Nov 2026 (Ali): these two safety-net checks were "elif" off the branch above, which made
    # them UNREACHABLE for a fully-carved core2 position whenever the trailing-stop condition was
    # also true (peak>=ta is permanent once set, so this was true almost always) -- the 24h
    # max_hold net could never fire on a carved slice, leaving it able to ride forever with zero
    # exit path. Changed to independent "if" checks (still only evaluated when why is still None)
    # so they always run regardless of which branch above matched.
    if why is None and age_min >= float(os.environ.get("EARLY_DEAD_MIN", "45")) and peak < 1.5 and mult < 1.2:
        why = ("time_stop", f"no move after {age_min:.0f} min")
    # 28 Nov 2026 (Ali: "coins sitting between 1x-1.4x going nowhere, freeing capital for
    # profitable signals" -- real finding: a coin that pops past 1.5x ONCE, even briefly/by
    # noise, permanently disqualifies the EARLY_DEAD_MIN check above forever (peak is a
    # one-way ratchet, never resets) -- even if it then goes flat for hours with no new
    # high and no real profit banked. It's not down enough for stop_loss, not fallen back
    # far enough from peak for trailing_stop (peak*trail only triggers on an actual pullback,
    # not on "never climbed further"), so the ONLY thing that could still close it was the
    # 24h max_hold safety net -- hours of capital tied up in a going-nowhere coin while real
    # signals get skip_no_capital'd. This is independent of the above (own "if", not "elif")
    # so it applies regardless of whether EARLY_DEAD_MIN already ruled itself out on peak.
    # Deliberately narrow: only fires once BOTH (a) a meaningful time has passed since the
    # coin's own last new high (not just since entry -- a real moonshot that peaked 10min ago
    # and is still near that peak should NOT be cut), AND (b) current price is itself flat/near
    # entry (mult < FLAT_COIN_MULT_CEILING), so a position still meaningfully above entry even
    # off its peak is left to the normal trailing_stop/hard_stop logic, never force-closed here.
    if why is None and peak >= 1.5:
        _stale_min = (now - pos.get("peak_set_ts", pos["opened_ts"])) / 60.0
        _flat_ceiling = float(os.environ.get("FLAT_COIN_MULT_CEILING", "1.4"))
        _flat_min = float(os.environ.get("FLAT_COIN_STALE_MIN", "60"))
        if _stale_min >= _flat_min and mult < _flat_ceiling:
            why = ("time_stop", f"flat {mult:.2f}x for {_stale_min:.0f}min since last new high "
                                 f"(peaked {peak:.2f}x, never fell back far enough for trailing_stop, "
                                 "never dropped enough for stop_loss -- real capital freed instead of "
                                 "waiting out the 24h cap)")
    if why is None and age_min >= float(os.environ.get("EARLY_MAX_HOLD_MIN", "1440")):
        why = ("max_hold", "24h hold limit")
    if why:
        _sell(pos, pos["remaining"], mcap, why[0], now)
        _close(pos, why[0], why[1], now)
        return True
    return False


def _batch_snapshots(book: dict, batch_fn) -> dict:
    """{(chain, token): snapshot} via ONE DexScreener batch call per chain
    per 30 tokens (Sept 30 2026: the 20-second fast watcher would otherwise
    make one call per paper position -- up to ~240/min, near DexScreener's
    limit)."""
    by_chain = {}
    for pos in book.values():
        by_chain.setdefault(pos["chain"], []).append(pos["token"])
    out = {}
    for chain, tokens in by_chain.items():
        try:
            pairs = batch_fn(chain, list(dict.fromkeys(tokens))) or {}
        except Exception:
            pairs = {}
        for tok, pair in pairs.items():
            mcap = pair.get("marketCap") or pair.get("fdv")
            out[(chain, tok)] = {"mcap_usd": float(mcap) if mcap else None,
                                 "liquidity_usd": (pair.get("liquidity") or {}).get("usd")}
    return out


def manage(snapshot_fn: Optional[Callable[[str, str], Optional[dict]]] = None, now: Optional[float] = None,
           batch_fn: Optional[Callable] = None, source_prefix: Optional[str] = None) -> dict:
    """Re-price every open paper position and apply exits. Pass batch_fn
    (layers.layer14_revival.fetch_dexscreener_batch) in production; the
    per-token snapshot_fn is kept for tests and as a fallback."""
    now = now if now is not None else time.time()
    book = _open()
    _orig_ids = set(book)
    if not book:
        return {"open": 0, "closed_now": 0}
    batched = _batch_snapshots({k: v for k, v in book.items() if not source_prefix or
                                str(v.get("source", "")).startswith(source_prefix)}, batch_fn) if batch_fn else None
    closed_now = []
    # 7 Nov 2026 (Ali): detect a feed-wide outage BEFORE the write-off loop below, by
    # checking what fraction of this cycle's managed positions came back unpriced at
    # once. One coin losing its price is normal (a real rug); most/all of them losing
    # price in the same cycle means OUR feed is down, not that a dozen+ pools all died
    # in the same 20-second tick. See FEED_OUTAGE_* constants above for the full story.
    #
    # 10 Nov 2026 (Ali): REAL INCIDENT -- this outage check was silently disabled for
    # the entire early_ watcher. worker_early_watch.py calls manage(snap, source_prefix=
    # "early_") with a per-token snapshot_fn, never batch_fn -- so `batched` was always
    # None on that path, which made this block fall into its "snapshot_fn path (tests/
    # fallback) is per-call and already resilient" branch and hardcode _n_unpriced=0,
    # i.e. feed_outage was ALWAYS False for every early_ position, no matter how bad a
    # real outage got. That assumption was wrong: snapshot_fn is also a real production
    # path, not just tests. A real brief feed outage on 10 Nov wrote off 17 long-held
    # early_ positions (-$1,129.42) that this detector should have frozen instead.
    # Fix: build a per-token snapshot cache up front (one snapshot_fn call per managed
    # position, same cost as before -- just moved earlier) so the outage fraction is
    # computed the same way on BOTH paths, and the loop below reuses the cached snap
    # instead of calling snapshot_fn a second time.
    _managed = [pos for pos in book.values()
                if not source_prefix or str(pos.get("source", "")).startswith(source_prefix)]
    _n_managed = len(_managed)
    _snapshot_cache = None
    if batched is None and snapshot_fn is not None:
        _snapshot_cache = {}
        for pos in _managed:
            key = (pos["chain"], pos["token"])
            if key in _snapshot_cache:
                continue
            try:
                _snapshot_cache[key] = snapshot_fn(pos["chain"], pos["token"])
            except Exception:
                _snapshot_cache[key] = None
    if _n_managed >= FEED_OUTAGE_MIN_POSITIONS:
        if batched is not None:
            _n_unpriced = sum(1 for pos in _managed
                               if (batched.get((pos["chain"], pos["token"])) or {}).get("mcap_usd") is None)
        elif _snapshot_cache is not None:
            _n_unpriced = sum(1 for pos in _managed
                               if (_snapshot_cache.get((pos["chain"], pos["token"])) or {}).get("mcap_usd") is None)
        else:
            _n_unpriced = 0  # no snapshot source at all (shouldn't happen in practice)
        feed_outage = (_n_unpriced / _n_managed) >= FEED_OUTAGE_UNPRICED_FRACTION
    else:
        feed_outage = False
    for pid, pos in list(book.items()):
        if source_prefix and not str(pos.get("source", "")).startswith(source_prefix):
            continue
        if batched is not None:
            snap = batched.get((pos["chain"], pos["token"]))
        elif _snapshot_cache is not None:
            snap = _snapshot_cache.get((pos["chain"], pos["token"]))
        else:
            try:
                snap = snapshot_fn(pos["chain"], pos["token"])
            except Exception:
                snap = None
        mcap = (snap or {}).get("mcap_usd")
        liq = (snap or {}).get("liquidity_usd")
        if mcap is None:
            if feed_outage:
                # Our feed is down for most of the book this cycle -- freeze this
                # position's write-off clock rather than advance it. The position
                # stays open, unmanaged, exactly as it was last priced; nothing is
                # sold, nothing is marked to zero. Once the feed recovers and a real
                # price comes back, normal management (and the write-off clock, if
                # it genuinely never recovers) resumes from where it left off.
                pos.setdefault("feed_outage_paused_cycles", 0)
                pos["feed_outage_paused_cycles"] += 1
                continue
            pos["unpriced_cycles"] = pos.get("unpriced_cycles", 0) + 1
            pos.setdefault("unpriced_since", now)
            never_priced = pos.get("last_mcap") is None
            cycles_needed = NEVER_PRICED_CYCLES_BEFORE_WRITE_OFF if never_priced else UNPRICEABLE_CYCLES_BEFORE_WRITE_OFF
            minutes_needed = NEVER_PRICED_MINUTES_BEFORE_WRITE_OFF if never_priced else UNPRICEABLE_MINUTES_BEFORE_WRITE_OFF
            if (pos["unpriced_cycles"] >= cycles_needed
                    and now - pos["unpriced_since"] >= minutes_needed * 60):
                reason = ("never priceable since entry (pool not indexed / dead on arrival)" if never_priced
                          else "no longer priceable (delisted/rugged)")
                # 1 Dec 2026 (Ali: "what happens to a REAL $1,000 stake in a feed outage -- I
                # dont want it just vanishing, I want minimum damage, no manual approval, no
                # open-ended wait"): a never-priced coin is still refused a real sell below
                # (DexScreener/GeckoTerminal never confirmed it was ever a real, tradeable pool,
                # so there is nothing to attempt a swap against -- same posture as before this
                # fix). A coin that WAS priced and then lost its feed is different: the price
                # dashboards (DexScreener/GeckoTerminal) and the DEX pool that actually executes
                # a swap are two SEPARATE things -- a dashboard can go blind while the pool itself
                # is still perfectly tradeable. For exactly that case, and ONLY for a real
                # (live_ok=True) robinhood_chain/base position with real tokens actually held,
                # attempt one real sell via swap_executor.execute_sell() -- the exact same proven
                # path every normal stop-loss/trailing-stop exit already uses -- BEFORE accepting
                # a write-off. Whatever price the DEX router's own quote returns at that moment
                # IS the true floor the market can currently offer; nothing this bot could compute
                # from a dashboard would ever beat the pool's own live number, so this is the
                # minimum-damage outcome by construction, not a guess. If the swap itself genuinely
                # fails (no route / zero liquidity -- a hard fact from the chain, not an API being
                # slow), THAT is real, distinct confirmation the pool is dead, logged as
                # "sell_attempt_failed_pool_dead" so it is never again confused in the data with
                # today's catch-all "no price data" reason, which conflated a dead pool with a
                # merely-blind dashboard. No manual approval anywhere in this path -- it fires
                # automatically the instant the existing (unchanged) unpriced-timeout fires, same
                # as every other automatic exit rule in this file.
                _live_tokens_original = pos.get("live_amount_tokens_original")
                _attempted_real_sell = False
                if (not never_priced and pos.get("live") and pos.get("live_ok")
                        and _live_tokens_original and pos["chain"] in ("robinhood_chain", "base")):
                    _live_tokens_held = pos.get("live_amount_tokens") or 0.0
                    if _live_tokens_held > 0:
                        _attempted_real_sell = True
                        try:
                            from executor import swap_executor
                            _sell_result = swap_executor.execute_sell(
                                pos["chain"], pos["token"], _live_tokens_held,
                                "feed outage write-off -- minimum-damage real sell attempt")
                        except Exception as _sell_exc:  # noqa: BLE001
                            _sell_result = None
                            _sell_exc_reason = f"real sell attempt raised: {_sell_exc}"
                        if _sell_result is not None and _sell_result.ok:
                            _real_proceeds = _sell_result.filled_usd or 0.0
                            pos["proceeds_usd"] = pos.get("proceeds_usd", 0.0) + _real_proceeds
                            pos["remaining"] = 0.0
                            pos["live_amount_tokens"] = 0.0
                            pos["live_last_sell_ok"] = True
                            pos["live_last_sell_reason"] = _sell_result.reason
                            closed_now.append(_close(
                                pos, "feed_outage_real_sell",
                                f"feed lost for {minutes_needed:.0f}+min; real sell executed at the "
                                f"pool's own live quote (minimum-damage exit, not a write-off): "
                                f"{_sell_result.reason}", now))
                            book.pop(pid, None)
                            continue
                        else:
                            _fail_reason = (_sell_result.reason if _sell_result is not None
                                             else _sell_exc_reason)
                            reason = (f"sell attempted at feed-outage write-off and FAILED "
                                      f"(pool confirmed dead, not just an unpriced dashboard): "
                                      f"{_fail_reason}")
                            pos["live_last_sell_ok"] = False
                            pos["live_last_sell_reason"] = _fail_reason
                            closed_now.append(_close(pos, "sell_attempt_failed_pool_dead", reason, now))
                            book.pop(pid, None)
                            continue
                closed_now.append(_close(pos, "written_off", reason, now))
                book.pop(pid, None)
            continue
        pos["unpriced_cycles"] = 0
        pos["last_mcap"] = mcap          # dashboard shows the live multiple
        pos.pop("unpriced_since", None)
        pos.pop("feed_outage_paused_cycles", None)
        # Same entry sanity check as real positions (position_state.
        # sanity_rebase_entry): an entry >5x away from the first live read
        # within 20 min is a data-source mismatch, not a trade -- otherwise it
        # books fake 1000x wins (or fake -99% losses) into the win rate.
        # 27 Oct 2026: REAL incident -- this used to rebase onto "mcap" unconditionally, with no check
        # that the new read itself was sane. One core1 trade got entry_mcap rebased from a real
        # ~$59,303 down to $0.04 (a garbled/near-zero read), turning a $10.76 stake into a fictional
        # $10,152,470 "win" the moment any real price came back in against that near-zero base. A bad
        # read is worse than keeping the original -- only rebase onto a plausible new read
        # (position_state.ENTRY_SANITY_MIN_MCAP_USD, same floor as the real-money path).
        if not pos.get("entry_checked"):
            pos["entry_checked"] = True
            r = mcap / pos["entry_mcap"]
            from executor.position_state import ENTRY_SANITY_MIN_MCAP_USD
            if now - pos["opened_ts"] <= 20 * 60 and (r > 5.0 or r < 0.2) and mcap >= ENTRY_SANITY_MIN_MCAP_USD:
                pos["entry_mcap_original"] = pos["entry_mcap"]
                pos["entry_mcap"] = mcap
                pos["peak_mcap"] = mcap
        # 9 Nov 2026 (Claude, Option 2 test build -- Ali: "smart fix...detecting this sort of a
        # rug risk"): the DEAD_LIQUIDITY_USD check below only ever catches a pool AFTER it has
        # already collapsed below $500 -- a one-shot level check with no memory of the prior
        # cycle's reading, so it cannot catch a liquidity DROP in progress. Checked feasibility
        # first (Ali: "check out the scope of our prediction tool...in that 20-second poll
        # cycle"): fetch_dexscreener_batch() already pulls liquidity_usd every single 20s cycle
        # regardless of this feature, and 71% of real historical rug_liquidity trades (17/24) had
        # 153-1,400 seconds of lead time between a sharp liquidity drop and final collapse --
        # enough cycles for this check to fire before the position is a near-total loss. The
        # other 29% drop near-instantly and are uncatchable by any cycle-based scheme, Option 2
        # included -- this does not and cannot claim to catch those.
        # prev_liquidity_usd is set unconditionally below so the check always has a real prior
        # reading to compare against from the SECOND cycle a position is managed onward (the
        # first cycle has nothing to compare to and is skipped, by design -- can't detect a
        # "drop" with only one data point).
        _prev_liq = pos.get("prev_liquidity_usd")
        # 9 Nov 2026 (Ali, CHANGES_9NOV2026.md item 5): per-cycle probation update, BEFORE Option
        # 2's velocity check -- a position still in probation is already sized smaller, so if this
        # same cycle's liquidity reading also trips Option 2 or the dead-liquidity floor below,
        # the loss is naturally capped at the smaller probation size already. Only acts on
        # positions with pos.get("probation") True (set at open time, see open path above) --
        # a complete no-op for every position opened before this flag existed or on an
        # out-of-scope chain.
        if _probation_sizing_enabled() and pos.get("probation"):
            from probation_sizing import update_probation
            update_probation(pos, liq, _prev_liq, mcap, now=now)
        _velocity_drop_pct = float(os.environ.get("LIQ_VELOCITY_DROP_PCT", "0.0"))  # 0.0 = disabled (baseline)
        if (liq is not None and _prev_liq is not None and _prev_liq > 0 and _velocity_drop_pct > 0
                and liq >= DEAD_LIQUIDITY_USD  # not already caught by the existing dead-liquidity check below
                and (1.0 - (liq / _prev_liq)) >= _velocity_drop_pct):
            # Backtested (liq_catch_frac=0.5, modeling "catch roughly halfway through the real
            # eventual collapse mult rather than riding it all the way down") across all 4 books:
            # +$595.57 vs baseline $850.68 combined, 24/24 cross-validation splits agreed.
            # Caution (told to Ali explicitly): this backtest BLENDS the real collapse mult
            # toward break-even by a fixed fraction -- it does not simulate the exact mcap this
            # check would have sold at historically, since no cycle-by-cycle liquidity history
            # was ever recorded until now. Treat the backtest as directionally verified, not as
            # an exact dollar prediction of this live mechanism's real result.
            _sell(pos, pos["remaining"], mcap, "liquidity velocity drop", now, mechanism="option2_liquidity_trigger")
            closed_now.append(_close(pos, "rug_liquidity_early",
                                      f"liquidity ${_prev_liq:,.0f} -> ${liq:,.0f} ({(1-liq/_prev_liq)*100:.0f}% drop)", now))
            pos["prev_liquidity_usd"] = liq
            book.pop(pid, None)
            # 13 Nov 2026 (Claude, cross-module rug kill switch): mark this token as rugged so
            # _open_paper_unlocked refuses new entries from any module, AND force-close any
            # sibling module still holding this exact (chain, token) right now in this same
            # pass -- see _force_close_rug_siblings below for the real reasoning/caveats.
            state.cache_set(f"rug_seen:{pos['chain']}:{pos['token']}", True)
            closed_now.extend(_force_close_rug_siblings(book, pos['chain'], pos['token'], pos['module'], now))
            continue
        if liq is not None:
            pos["prev_liquidity_usd"] = liq
        if liq is not None and liq < DEAD_LIQUIDITY_USD:
            # Oct 13 2026: this used to sell at the (glitched) mcap read -- a pool with no liquidity
            # booked a fake +$505 on one sprint coin and inflated every stake after it. A drained pool
            # cannot be sold into: the remaining slice is worth ~nothing.
            _sell(pos, pos["remaining"], pos["entry_mcap"] * 0.01, "liquidity collapsed", now)
            closed_now.append(_close(pos, "rug_liquidity", f"liquidity ${liq:,.0f}", now))
            book.pop(pid, None)
            # 13 Nov 2026 (Claude, cross-module rug kill switch): same as the rug_liquidity_early
            # site above -- mark the token rugged and force-close any sibling module still
            # holding it, instead of waiting for that module's own independent check to catch up.
            state.cache_set(f"rug_seen:{pos['chain']}:{pos['token']}", True)
            closed_now.extend(_force_close_rug_siblings(book, pos['chain'], pos['token'], pos['module'], now))
            continue
        from executor.price_sanity import accept_dict
        if not accept_dict(pos, mcap):
            continue            # data glitch (pair/field switch), not a real move -- see price_sanity
        if mcap > pos["peak_mcap"]:
            pos["peak_set_ts"] = now
        pos["peak_mcap"] = max(pos["peak_mcap"], mcap)
        # 10 Nov 2026: see price_trace comment at open time. One append per managed cycle,
        # same cycle/same lock that already writes peak_mcap -- no new network call, no new
        # lock, no new state key (rides the existing book write this function already does).
        trace = pos.setdefault("price_trace", [])
        trace.append({"ts": round(now, 1), "mult": round(mcap / pos["entry_mcap"], 4)})
        if len(trace) > PRICE_TRACE_MAX_POINTS:
            del trace[: len(trace) - PRICE_TRACE_MAX_POINTS]

        if pos.get("strategy") == "runner":
            d = exit_rules.evaluate_exit(pos["entry_mcap"], mcap, pos["peak_mcap"], pos["opened_ts"], now,
                                         exit_rules.runner_pct_for(pos.get("exit_profile")), True, pos["cost_pct"],
                                         profile=pos.get("exit_profile"))
            if d.action == "exit_all":
                _sell(pos, pos["remaining"], mcap, d.exit_type, now)
                closed_now.append(_close(pos, d.exit_type, d.reason, now))
                book.pop(pid, None)
            continue
        if pos.get("strategy") == "early":
            if _manage_early(pos, mcap, now):
                closed_now.append(pos)
                book.pop(pid, None)
            continue
        if pos.get("strategy") in ("scalper", "quick"):
            if _manage_scalper(pos, mcap, now):
                closed_now.append(pos)
                book.pop(pid, None)
            continue
        d = exit_rules.evaluate_exit(pos["entry_mcap"], mcap, pos["peak_mcap"], pos["opened_ts"], now,
                                     pos["remaining"], pos["breakeven_locked"], pos["cost_pct"],
                                     profile=pos.get("exit_profile"))
        if d.action == "exit_all":
            _sell(pos, pos["remaining"], mcap, d.exit_type, now)
            closed_now.append(_close(pos, d.exit_type, d.reason, now))
            book.pop(pid, None)
            continue
        if d.action == "sell_partial":
            _sell(pos, d.pct_of_original, mcap, d.exit_type, now)
            if d.exit_type == "breakeven_lock":
                pos["breakeven_locked"] = True
                pos["ladder_scale"] = max(0.0, 1.0 - d.pct_of_original)
            else:
                # Only the moonshot runner is left: score the trade now
                # (runner marked to market), and track the runner on its own
                # so the win rate isn't held open by a free ride.
                runner_frac = pos["remaining"]
                runner_value = pos["usd"] * runner_frac * (mcap / pos["entry_mcap"]) * (1.0 - pos["cost_pct"])
                pos["proceeds_usd"] += runner_value
                closed_now.append(_close(pos, d.exit_type, d.reason + " (runner marked to market)", now))
                book.pop(pid, None)
                book["runner:" + pid] = {
                    **{k: pos[k] for k in ("chain", "token", "signal", "band", "tags", "entry_mcap",
                                           "peak_mcap", "cost_pct", "guard")},
                    "exit_profile": pos.get("exit_profile"), "entry_checked": True,
                    "id": "runner:" + pid, "source": "runner", "strategy": "runner",
                    "usd": pos["usd"] * runner_frac, "opened_ts": now, "remaining": 1.0,
                    "breakeven_locked": True, "ladder_scale": 1.0, "rungs_fired": [], "proceeds_usd": 0.0,
                    "unpriced_cycles": 0, "events": [], "tp_done": False}
                continue

        mult = mcap / pos["entry_mcap"]
        for tier, pct in DEFAULT_TRIM_LADDER:
            if str(tier) in pos["rungs_fired"] or mult < tier:
                continue
            _sell(pos, pct * pos["ladder_scale"], mcap, f"moonbag {tier}x", now)
            pos["rungs_fired"].append(str(tier))
            break  # one rung per cycle, same as moonbag.check_and_trim
        if pos["remaining"] <= 1e-6:
            closed_now.append(_close(pos, "fully_sold", "every slice sold", now))
            book.pop(pid, None)

    with _OPEN_LOCK:
        # Positions opened while we were pricing the book must survive this write.
        for _pid, _p in _open().items():
            if _pid not in _orig_ids and _pid not in book:
                book[_pid] = _p
        # 6 Nov 2026: same fix as the slot-swap close above -- read-modify-write of CLOSED_KEY now
        # happens INSIDE the lock (via atomic_multi_fn), not before it, so a concurrent closer in
        # another process can never clobber these closes.
        if closed_now:
            def _apply(cur, _book=book, _closed_now=closed_now):
                closed_now_list = cur.get(CLOSED_KEY) or []
                return {OPEN_KEY: _book,
                        CLOSED_KEY: _dedupe_closed(list(closed_now_list) + _closed_now)[-MAX_CLOSED_KEPT:]}
            state.atomic_multi_fn([OPEN_KEY, CLOSED_KEY], _apply)
        else:
            state.set_value(OPEN_KEY, book)
    return {"open": len(book), "closed_now": len(closed_now)}


def _stats(rows: list) -> dict:
    n = len(rows)
    if not n:
        return {"n": 0}
    wins = [r for r in rows if r.get("win")]
    losses = [r for r in rows if not r.get("win")]
    total = sum(r["pnl_usd"] for r in rows)
    return {
        "n": n, "wins": len(wins), "win_rate": round(len(wins) / n, 3),
        "avg_win_pct": round(sum(r["pnl_pct"] for r in wins) / len(wins), 1) if wins else None,
        "avg_loss_pct": round(sum(r["pnl_pct"] for r in losses) / len(losses), 1) if losses else None,
        "expectancy_pct": round(sum(r["pnl_pct"] for r in rows) / n, 1),
        "total_pnl_usd": round(total, 2),
    }


def scoreboard(since_ts: Optional[float] = None) -> dict:
    allrows = [r for r in _closed() if since_ts is None or r.get("closed_ts", 0) >= since_ts]
    rows = [r for r in allrows if r.get("strategy") != "runner"]
    runners = [r for r in allrows if r.get("strategy") == "runner"]
    book = _open()
    out = {"overall": _stats(rows), "open_count": len(book),
           # Moonshot runners: each is the free-ride slice of a trade already
           # scored above; P&L is vs the original entry price.
           "runners": {**_stats(runners), "riding": sum(1 for p in book.values() if p.get("strategy") == "runner"),
                       "best_multiple": round(max([r["peak_mcap"] / r["entry_mcap"] for r in runners]
                                                  + [p["peak_mcap"] / p["entry_mcap"] for p in book.values()
                                                     if p.get("strategy") == "runner"] + [0]), 1)}}
    for field in ("signal", "chain", "band", "source", "exit_type", "guard"):
        groups = {}
        for r in rows:
            groups.setdefault(str(r.get(field) or "-"), []).append(r)
        out[f"by_{field}"] = {k: _stats(v) for k, v in sorted(groups.items())}
    out["recent"] = [{k: r.get(k) for k in ("chain", "token", "signal", "band", "pnl_pct", "pnl_usd",
                                             "exit_type", "closed_ts", "opened_ts")}
                     for r in rows[-25:]][::-1]
    return out


def _module_of(r: dict) -> str:
    from layers import modules as mods
    return r.get("module") or mods.for_paper(r.get("source"), r.get("signal"))


def module_rows(module_id: str, include_runners: bool = False) -> list:
    return [r for r in _closed() if _module_of(r) == module_id and (include_runners or r.get("strategy") != "runner")]


def module_open_cost(module_id: str) -> float:
    """USD still at risk in this module's open positions (cost x remaining)."""
    return sum(float(p.get("usd") or 0) * float(p.get("remaining", 1.0))
               for p in _open().values() if p.get("strategy") != "runner" and _module_of(p) == module_id)


def module_open_cost_real(module_id: str) -> float:
    """14 Nov 2026 (Ali, explicit instruction): REAL dollars still at risk in this module's open
    positions, mirroring module_open_cost() above but counting only real, successfully-executed
    buys (live_ok is True) at their real sent amount (live_usd_amount), not paper's `usd`/`stake`.
    A position whose real buy was attempted but failed (live_ok=False) contributes $0 here -- no
    real money actually left the wallet for it. Used by books.can_open() to gate compound's real
    capacity off real committed capital instead of paper bookkeeping (the root cause of compound
    silently refusing real-eligible entries while real wallet balance still had room -- paper's
    committed_usd/free_equity had "filled up" on numbers with no connection to the real wallet).
    Same `remaining` scaling as module_open_cost -- a partially-trimmed moonbag position has
    genuinely less real capital at risk than its original entry size."""
    return round(sum(float(p.get("live_usd_amount") or 0) * float(p.get("remaining", 1.0))
                      for p in _open().values()
                      if p.get("strategy") != "runner" and _module_of(p) == module_id and p.get("live_ok") is True), 2)


def committed_usd_by_book_for_coin(chain: str, addr: str) -> dict:
    """8 Nov 2026 (Ali, fix #2 backtest-confirmed): per-coin committed USD broken down by book, for
    the cross-book exposure cap in books.tier_stake_usd()/stake_usd(). Real audit found 11 of 35
    sprint/core1/core2 real closed trades (31%) were the SAME coin hit by 2-3 of those 3 books at
    once, tripling the damage of one bad pick. Only strategy!="runner" positions count (matches
    module_open_cost's own exclusion) -- a runner split-off is risk already counted once under its
    parent entry. compound is deliberately NOT excluded here (this just reports real committed $
    per book for a coin); the CALLER (tier_stake_usd/stake_usd) decides compound is exempt from the
    cap itself, same separation as every other book-scoped rule in this file."""
    out: dict = {}
    for p in _open().values():
        if p.get("strategy") == "runner":
            continue
        if p.get("chain") != chain or p.get("addr") != addr:
            continue
        b = _module_of(p)
        out[b] = out.get(b, 0.0) + float(p.get("usd") or 0) * float(p.get("remaining", 1.0))
    return {b: round(v, 2) for b, v in out.items()}


def module_open_count(module_id: str, chain: str = None) -> int:
    # 7 Nov 2026 (Ali): optional chain filter -- lets a book's position-count LIMIT be evaluated
    # separately per chain (e.g. robinhood_chain and base each get their own slot allowance
    # within the same book) instead of all chains competing for one shared count. chain=None
    # (the default, used by every pre-existing caller) is the original, unfiltered behavior --
    # completely unchanged. Capital gating (module_open_cost/free_equity) is NOT chain-filtered
    # and stays whole-book real dollars, exactly as before -- only the position-count limit
    # becomes chain-aware, never how much real capital a book can commit.
    return sum(1 for p in _open().values() if p.get("strategy") != "runner" and _module_of(p) == module_id
               and (chain is None or p.get("chain") == chain))


def module_open_count_real(module_id: str, chain: str = None) -> int:
    """14 Nov 2026 (Ali, explicit instruction -- "I don't want paper trades anymore... why would
    I even need paper trades when paper trades blocks at times the max open count to my real
    trading"): REAL on-chain open-position count, mirroring module_open_count() above but
    counting only positions with a confirmed real buy (live_ok is True), the same filter
    module_open_cost_real() already uses for real committed-$ gating. A paper-only entry (no
    real buy attempted, or attempted and refused/failed) contributes 0 here -- it never actually
    put real money or a real open slot at risk, so it must never count against the real
    position-count ceiling either. This is the count-side half of the real-capital gate; the
    cost/capital side (module_open_cost_real) was already fixed earlier tonight -- this closes
    the other half of the same bug (books.can_open()'s position-COUNT limit was still reading
    the paper count, so compound could show "10 open positions" and refuse new real-eligible
    entries while the real wallet had only 3 real fills and plenty of room)."""
    return sum(1 for p in _open().values() if p.get("strategy") != "runner" and _module_of(p) == module_id
               and p.get("live_ok") is True
               and (chain is None or p.get("chain") == chain))


def module_scoreboard() -> dict:
    """Per-module paper record: {module_id: {open, n, wins, win_rate, total_pnl_usd, recent[]}}.
    Positions opened before modules existed are classified on read."""
    from layers import modules as mods

    def mid(r):
        return r.get("module") or mods.for_paper(r.get("source"), r.get("signal"))

    out = {}
    rows = [r for r in _closed() if r.get("strategy") != "runner"]
    for m in mods.MODULES:
        mine = [r for r in rows if mid(r) == m["id"]]
        st = _stats(mine)
        out[m["id"]] = {"open": 0, "stats": st,
                        "recent": [{k: r.get(k) for k in ("chain", "token", "signal", "pnl_pct", "pnl_usd", "closed_ts")}
                                   for r in mine[-5:]][::-1]}
    for p in _open().values():
        if p.get("strategy") == "runner":
            continue
        out.setdefault(mid(p), {"open": 0, "stats": _stats([]), "recent": []})["open"] += 1
    return out


def min_signal_win_rate() -> float:
    try:
        return float(os.environ.get("MIN_SIGNAL_WIN_RATE", "0.5"))
    except ValueError:
        return 0.5


def min_trades_for_verdict() -> int:
    try:
        return int(os.environ.get("MIN_TRADES_FOR_VERDICT", "20"))
    except ValueError:
        return 20


def signal_allowed(signal: Optional[str]) -> tuple:
    """Checklist 2.3: a signal whose paper record over >= MIN_TRADES_FOR_VERDICT
    closed trades has a win rate below MIN_SIGNAL_WIN_RATE, or negative
    expectancy, is kept away from real money (it keeps paper-trading, so it
    can earn its way back). Too little data -> allowed."""
    if not signal:
        return True, "no signal"
    rows = [r for r in _closed() if r.get("signal") == signal and r.get("strategy") != "runner"][-200:]
    st = _stats(rows)
    if st["n"] < min_trades_for_verdict():
        return True, f"{signal}: {st['n']} paper trades so far (verdict at {min_trades_for_verdict()})"
    if st["win_rate"] < min_signal_win_rate() or st["expectancy_pct"] <= 0:
        return False, (f"{signal} paper record {st['wins']}/{st['n']} wins "
                       f"({st['win_rate'] * 100:.0f}%, expectancy {st['expectancy_pct']:+.1f}%) "
                       f"below the {min_signal_win_rate() * 100:.0f}% bar")
    return True, f"{signal} paper win rate {st['win_rate'] * 100:.0f}% over {st['n']}"
