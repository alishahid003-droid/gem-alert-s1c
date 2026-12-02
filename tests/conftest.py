"""Sept 30 2026 -- safety net found while adding tests/test_dashboard_execution_status.py.

Importing dashboard.py (module-level, before `import state`) calls
load_dotenv(), which loads Ali's REAL production .env -- including his
current live UPSTASH_REDIS_REST_URL/TOKEN and TOTAL_WALLET_USD -- into
os.environ for the rest of the pytest PROCESS, not just the one test file
that imported it. Because config.py's CONFIG and executor/config.py's
EXECUTOR_CONFIG are both singletons built from os.environ AT IMPORT TIME,
any test file collected after dashboard.py (pytest collects alphabetically,
so almost everything) can silently inherit:
  - CONFIG.upstash_redis_rest_url/token pointing at the REAL production
    Upstash database instead of an isolated local file (a genuine safety
    hazard for a live trading system's test suite, not just flakiness).
  - EXECUTOR_CONFIG.total_wallet_usd = Ali's real current bankroll (as low
    as single-digit dollars) instead of the test suite's assumed $50
    baseline, shrinking every budget-dependent trigger test's headroom
    until legitimate fires get wrongly rejected as "budget exhausted."

This autouse, function-scoped fixture resets both singletons to their safe
test baseline before every single test, regardless of what any module
import anywhere in the session may have loaded into them. A test that
wants to exercise a different value (real-Upstash pipeline logic, a
specific bankroll tier) sets it back itself via its own monkeypatch,
same as always -- this only fixes what every OTHER test can assume as
its safe starting point.
"""
import pytest

from config import CONFIG
from executor.config import EXECUTOR_CONFIG, bankroll_tier

_SAFE_TOTAL_WALLET_USD = 50.0
_SAFE_TIER = bankroll_tier(_SAFE_TOTAL_WALLET_USD)
_SAFE_STAGE1_POSITION_USD = round(_SAFE_TOTAL_WALLET_USD * _SAFE_TIER["position_pct"], 2)
_SAFE_STAGE2_POSITION_USD = round(_SAFE_STAGE1_POSITION_USD * 0.85, 2)


@pytest.fixture(autouse=True)
def _clean_state_cache():
    """Oct 5 2026: state.py now keeps a short-TTL read cache and an Upstash
    quota-block flag at module level; neither may leak between tests."""
    import state as _state
    _state._READ_CACHE.clear()
    _state._UPSTASH_BLOCK.update({"until": 0.0, "reason": "", "last_print": 0.0})
    yield
    _state._READ_CACHE.clear()
    _state._UPSTASH_BLOCK.update({"until": 0.0, "reason": "", "last_print": 0.0})


@pytest.fixture(autouse=True)
def _reset_probation_sizing_env():
    """2 Dec 2026 (Claude, same real incident as _cold_state_file()/_reset_cold_migration_flag()
    above): executor/paper_ledger.py's PROBATION_SIZING_ENABLED used to be a module-level
    constant frozen at import time from os.environ. Whichever test file's import chain happened
    to trigger dashboard.py's load_dotenv() (which leaks Ali's real .env, where
    PROBATION_SIZING_ENABLED=true, into os.environ for the rest of the pytest PROCESS -- see this
    file's own module docstring above) BEFORE paper_ledger.py was first imported in that process
    decided, for every test afterward, whether every robinhood_chain/base paper position opened
    in the whole rest of the suite silently got its usd halved by probation_sizing's
    PROBATION_INITIAL_FRACTION. Fixed at the source (paper_ledger.py now reads this live, every
    call, via _probation_sizing_enabled()) -- this fixture is this constant's equivalent of the
    CONFIG/EXECUTOR_CONFIG reset above: it guarantees every test starts from the same safe "off"
    default regardless of what any earlier test's imports left in os.environ, same as Ali's real
    .env default would be if PROBATION_SIZING_ENABLED were simply unset. A test that wants to
    exercise the True path sets it back itself via monkeypatch.setenv, same as always."""
    import os as _os
    _prev = _os.environ.get("PROBATION_SIZING_ENABLED")
    _os.environ["PROBATION_SIZING_ENABLED"] = "false"
    yield
    if _prev is None:
        _os.environ.pop("PROBATION_SIZING_ENABLED", None)
    else:
        _os.environ["PROBATION_SIZING_ENABLED"] = _prev


@pytest.fixture(autouse=True)
def _reset_cold_migration_flag():
    """2 Dec 2026 (Claude, same real incident as _cold_state_file() in
    state.py -- see that function's own comment): _migrate_cold_keys_once()
    only ever runs once per PROCESS, guarded by the module-level
    _COLD_MIGRATION_DONE flag. Correct and harmless for a real deployment
    (one real process, migration genuinely only needs to happen once) but
    wrong for a test suite where many tests each point LOCAL_STATE_FILE at
    their own fresh, empty tmp_path file and expect migration's own
    first-run behavior to apply to THEM too, not just whichever test
    happened to run first in the whole pytest process. Resetting this flag
    before every test (COLD_STATE_FILE itself is also now resolved live
    from the current LOCAL_STATE_FILE, so this pairs with that fix) makes
    every test see a consistent, correct first-run migration check against
    its own isolated files."""
    import state as _state
    _state._COLD_MIGRATION_DONE = False
    yield
    _state._COLD_MIGRATION_DONE = False


@pytest.fixture(autouse=True)
def _clean_shared_singletons(monkeypatch):
    monkeypatch.setattr(CONFIG, "upstash_redis_rest_url", None)
    monkeypatch.setattr(CONFIG, "upstash_redis_rest_token", None)

    monkeypatch.setattr(EXECUTOR_CONFIG, "total_wallet_usd", _SAFE_TOTAL_WALLET_USD)
    monkeypatch.setattr(EXECUTOR_CONFIG, "bankroll_tier_info", _SAFE_TIER)
    monkeypatch.setattr(EXECUTOR_CONFIG, "stage1_position_usd", _SAFE_STAGE1_POSITION_USD)
    monkeypatch.setattr(EXECUTOR_CONFIG, "stage2_position_usd", _SAFE_STAGE2_POSITION_USD)
    yield


# 1 Nov 2026 (Ali): found live -- adding SPRINT_SEED_USD=50 / COMPOUND_SEED_USD=50 to the real
# .env (for the go_live.py $50 reseed flow) leaked through the SAME dashboard.py load_dotenv()
# path the docstring above already warns about, except into executor/books.py's cfg() function,
# which reads os.environ directly on every call rather than through a singleton -- so the existing
# _clean_shared_singletons fixture above (which only resets CONFIG/EXECUTOR_CONFIG) didn't catch
# it. 7 tests across test_router_books.py and test_sprint.py failed on a real run, all expecting
# the old $100 default seed and getting $50 instead -- not a code regression, a test-isolation gap
# that only surfaced once .env's actual seed values diverged from the suite's hardcoded $100
# assumption. Strips every *_SEED_USD / *_TARGET_USD / *_DAYS book-config override pytest's own
# process may have inherited from a real .env, before each test, same autouse pattern as above.
_BOOK_ENV_VARS_TO_CLEAR = (
    "SPRINT_SEED_USD", "SPRINT_TARGET_USD", "SPRINT_DAYS",
    "COMPOUND_SEED_USD", "COMPOUND_BANK_PCT",
    "CORE1_SEED_USD", "CORE1_TARGET_USD", "CORE1_DAYS",
    "CORE2_SEED_USD", "CORE2_TARGET_USD", "CORE2_DAYS",
    # ADDED 14 Nov 2026 (Claude, found while fixing stale multichain_sniper tests): same leak
    # class as the vars above -- Ali's real .env sets LIVE_BOOKS=compound (the current real go-live
    # state, compound-only until it banks $500 and the Nov 13 cascade seeds sprint/core1/core2),
    # and executor/books.py's _live_books_from_env() reads os.environ directly on every call, not
    # through a singleton this fixture file already resets. Left uncleared, every test in this
    # file that evaluates a pool through core1/core2/sprint/compound silently inherited the REAL
    # live-armed state and got refused with "paused -- compound is live and no trades ... until
    # the cross-module cascade seeds this book" -- not a code bug, a test-isolation gap, same
    # shape as the *_SEED_USD leak documented above it.
    "LIVE_BOOKS",
)


@pytest.fixture(autouse=True)
def _clean_book_env_overrides(monkeypatch):
    for k in _BOOK_ENV_VARS_TO_CLEAR:
        monkeypatch.delenv(k, raising=False)
    yield


# 1 Nov 2026 (Ali audit): FOMOAPI_DAILY_CREDIT_BUDGET=0 is now set in the real .env (Fomo
# intentionally paused while credits are repaced over a month -- see layer13_fomo_copytrade.py's
# _daily_budget()). That function reads os.environ DIRECTLY on every call, same leak class as the
# *_SEED_USD vars above, and nothing reset it -- so every test that exercises _fomo_get()'s success
# path (fetch_trader_pnl, fetch_trader_profile, fetch_fomo_alerts, etc.) got silently refused with
# "daily credit budget reached (0/0)" no matter what the test's own get_json mock returned. Looked
# like file-order-dependent flakiness (passed when a file ran alone and had already monkeypatched
# its own temporary budget via setenv; failed once collected with other files that hadn't) but the
# real cause was this single inherited env var, present for the whole pytest process regardless of
# order. Giving tests a real, non-zero default budget here removes the false "flake" entirely --
# any test that specifically wants to exercise the 0-budget/exhausted path still sets it itself via
# monkeypatch.setenv, same as test_layer13_fomo_copytrade.py already does for its 402 test.
_FOMO_ENV_VARS_TO_CLEAR = ("FOMOAPI_DAILY_CREDIT_BUDGET", "FOMO_ALERTS_MIN_INTERVAL_SECONDS",
                           "FOMO_LEADERBOARD_INTERVAL_SECONDS")


@pytest.fixture(autouse=True)
def _clean_fomo_env_overrides(monkeypatch):
    for k in _FOMO_ENV_VARS_TO_CLEAR:
        monkeypatch.delenv(k, raising=False)
    yield


# 15 Nov 2026 (Claude, found while running the full suite before committing the Base/RHC
# pre-approve speed fix -- Ali: "fix them, each and every one... I don't want these blame
# games"): SAME leak class as _BOOK_ENV_VARS_TO_CLEAR/_FOMO_ENV_VARS_TO_CLEAR above --
# executor/paper_ledger.py's _manage_early() reads EARLY_TRIM_MULT/CORE2_EARLY_TRIM_MULT/
# CORE2_MOONSHOT_TRIGGER_MULT/EARLY_STOP_MULT/EARLY_NO_POP_MIN/EARLY_NO_POP_MULT directly from
# os.environ on every call, never through a singleton this file already resets elsewhere. Ali's
# real .env sets EARLY_TRIM_MULT=2.0 and CORE2_EARLY_TRIM_MULT=1.5 for live trading (9 Nov 2026
# decision -- see paper_ledger.py's own comment), which dashboard.py's module-level
# load_dotenv() leaks into the whole pytest process the same way it already leaks Upstash/seed
# vars. 4 tests in test_early_exits_live.py (which only reset EXECUTION_ENABLED/
# PUMPPORTAL_API_KEY/EARLY_LIVE_LANES in its own fixture -- never these) silently depended on
# running alone, with no real .env loaded yet, to get the code's SAFE DEFAULTS (1.0 trim, no
# change) instead of the real live-trading multipliers -- confirmed by reproducing the exact
# failure only when this file ran after dashboard.py in the same process, never in isolation.
# CORE2_MOONSHOT_CARVEOUT_PCT and NO_POP_REENTRY_BLOCK_MIN are not currently set in .env but are
# read the same direct-from-os.environ way by the same function/its neighbors, so they are
# cleared here too, defensively, same posture as _BOOK_ENV_VARS_TO_CLEAR above.
_EARLY_EXIT_ENV_VARS_TO_CLEAR = (
    "EARLY_TRIM_MULT", "CORE2_EARLY_TRIM_MULT", "CORE2_MOONSHOT_TRIGGER_MULT",
    "CORE2_MOONSHOT_CARVEOUT_PCT", "EARLY_STOP_MULT", "EARLY_NO_POP_MIN", "EARLY_NO_POP_MULT",
    "NO_POP_REENTRY_BLOCK_MIN",
)


@pytest.fixture(autouse=True)
def _clean_early_exit_env_overrides(monkeypatch):
    for k in _EARLY_EXIT_ENV_VARS_TO_CLEAR:
        monkeypatch.delenv(k, raising=False)
    yield


@pytest.fixture(autouse=True)
def _paper_stats_include_all(monkeypatch):
    """Fixture timestamps predate the live paper-stats cutoff
    (paper_ledger.STATS_SINCE_TS); count every test trade."""
    import executor.paper_ledger as _pl
    monkeypatch.setattr(_pl, "STATS_SINCE_TS", 0.0)
    yield


import pytest as _pytest


@_pytest.fixture(autouse=True)
def _legacy_paper_on_for_tests(monkeypatch):
    """Production keeps the legacy stage/scalper paper traders OFF (LEGACY_PAPER_ENABLED); the ledger tests exercise them."""
    monkeypatch.setenv("LEGACY_PAPER_ENABLED", "true")
