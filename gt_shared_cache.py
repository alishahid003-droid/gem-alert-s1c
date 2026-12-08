"""
8 Dec 2026 (Claude, real finding): multichain_sniper.py's real discovery loop and
layer16_catalyst_radar.py's paper-only radar (run_poll_radar, "run every few minutes" per
its own docstring, never real orders) were both independently calling GeckoTerminal's
new_pools endpoint for the SAME 3 chains (solana/base/bsc overlap with robinhood_chain),
competing for the same small per-minute budget confirmed last night to already sit at the
server's real ceiling (~4-5 calls/min, api_budget.py LIMITS["geckoterminal"]). Real cycle
data this morning showed individual chain fetches still hitting gate()'s 75s wait ceiling
even after yesterday's threading fix, because the cap itself can't go higher without
bringing back the 429s that were just fixed -- the only honest fix left is fewer real
callers, not a bigger number.

This is a small, dedicated, file-based cache -- deliberately NOT routed through
state.cache_get/cache_set, because those write through _local_save_all() into the main
~1.7MB state file (the exact file whose write contention was hardened last night); adding
large raw GeckoTerminal response bodies to every write there would undo that work. This
file is independent of state.py entirely: multichain_sniper.py writes each chain's raw,
already-fetched response body here right after fetching it (adding zero new GeckoTerminal
calls of its own), and layer16_catalyst_radar.py's _gt_coins() reads from here first,
falling back to its own real fetch only when no fresh-enough entry exists -- so if
multichain_sniper hasn't run recently, or a chain is disabled there, the radar still gets
real data, just via its own call as before. Read-only consumers can never block a writer:
every write is its own atomic os.replace, same pattern as state.py's, but to its own file,
so this adds no contention to the path already hardened last night.
"""
import json
import os
import time
import tempfile

CACHE_FILE = os.path.join("logs", "gt_shared_cache.json")
DEFAULT_MAX_AGE_SECONDS = 60.0  # one multichain_sniper cycle's target is 45s; 60s gives slack
                                 # for a cycle that ran a little long, without serving data so
                                 # stale the radar would rather just fetch it fresh itself.


def _read_all() -> dict:
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def put(chain: str, body) -> None:
    """Store one chain's raw GeckoTerminal new_pools body. Never raises -- a failure here
    must never affect multichain_sniper's own real discovery loop, which is the one real
    consumer of this data that actually matters."""
    try:
        data = _read_all()
        data[chain] = {"ts": time.time(), "body": body}
        directory = os.path.dirname(os.path.abspath(CACHE_FILE)) or "."
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".gt_cache_", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, CACHE_FILE)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except Exception:  # noqa: BLE001
        pass


def get(chain: str, max_age_seconds: float = DEFAULT_MAX_AGE_SECONDS):
    """Returns the cached body for chain if it exists and is fresh enough, else None (the
    caller's own real-fetch fallback path). Never raises."""
    try:
        entry = _read_all().get(chain)
        if not isinstance(entry, dict) or "ts" not in entry:
            return None
        if time.time() - entry["ts"] > max_age_seconds:
            return None
        return entry.get("body")
    except Exception:  # noqa: BLE001
        return None
