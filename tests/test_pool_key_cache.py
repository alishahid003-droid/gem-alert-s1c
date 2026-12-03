"""
New tests for the 2 Dec 2026 pool_key caching fix (record_pool_key /
get_cached_pool_key in executor/position_state.py), built offline against
a fake in-memory `state` backend -- no real network, no real file I/O.

2 Dec 2026 FIX (Claude, real incident -- Ali's full pytest run hit
"AttributeError: module 'state' has no attribute '_READ_CACHE'" on ALL
45 tests in the suite, not just these 6): the original version of this
file replaced sys.modules["state"] with a fake stub at IMPORT TIME, at
module level, with no teardown. Pytest collects every test file into ONE
shared process, so the moment pytest collected this file, the REAL
state.py module was permanently evicted from sys.modules for the rest of
that process -- poisoning conftest.py's _clean_state_cache fixture and
every test in every OTHER file collected after this one. A bare
`python -c "import state"` never showed this because nothing there ever
touches sys.modules. Fix: install the fake module only for the duration
of THIS file's own tests, via an autouse fixture, and restore the real
module afterward.

What this proves, out-of-sample (not hand-waved):
  1. record_pool_key() correctly attaches pool_key/pool_id/block onto an
     EXISTING position without clobbering its other fields.
  2. record_pool_key() is a safe no-op if the position doesn't exist yet.
  3. get_cached_pool_key() returns exactly what was cached.
  4. get_cached_pool_key() returns None (not an exception, not a stale
     guess) for a position with no cached pool_key -- the fallback-to-
     find_v4_pool() signal swap_executor.py's execute_sell() relies on.
  5. get_cached_pool_key() returns None for a token with NO position at all
     (not just an empty dict) -- defensive against a typo'd/wrong token.
"""
import importlib
import sys
import types

import pytest

# --- Fake state.py backend: a plain in-memory dict, same get_value/set_value
# shape position_state.py actually calls. No real file, no real network.
_FAKE_STORE = {}


def _fake_get_value(key):
    return _FAKE_STORE.get(key)


def _fake_set_value(key, value):
    _FAKE_STORE[key] = value
    return True


def _make_fake_state():
    fake_state = types.ModuleType("state")
    fake_state.get_value = _fake_get_value
    fake_state.set_value = _fake_set_value
    return fake_state


sys.path.insert(0, ".")
import executor.position_state as ps  # noqa: E402


@pytest.fixture(autouse=True)
def _use_fake_state_only_for_this_file():
    """Install the fake `state` stub and rebind position_state.py to it for
    ONE test, then restore the REAL state module afterward -- so this
    file's fakery never leaks into any other test file collected in the
    same pytest process (see the module docstring for the real incident
    this fixes)."""
    _FAKE_STORE.clear()
    real_state = sys.modules.get("state")
    sys.modules["state"] = _make_fake_state()
    importlib.reload(ps)  # rebind ps's `state` import to our fake module
    yield
    if real_state is not None:
        sys.modules["state"] = real_state
    else:
        sys.modules.pop("state", None)
    importlib.reload(ps)  # rebind ps back to the REAL state module


def test_record_pool_key_attaches_to_existing_position_without_clobbering():
    ps.record_stage_entry("robinhood_chain", "0xABC", "stage1", 2.0, 40000.0, "test entry")
    pool_key = {"currency0": "0x0", "currency1": "0xABC", "fee": 3000, "tick_spacing": 60, "hooks": "0x0"}
    ps.record_pool_key("robinhood_chain", "0xABC", pool_key, pool_id="0xdead", block=12345)

    pos = ps.get_position("robinhood_chain", "0xABC")
    assert pos["pool_key"] == pool_key
    assert pos["pool_id"] == "0xdead"
    assert pos["pool_found_at_block"] == 12345
    # other real fields from record_stage_entry must survive untouched
    assert pos["stages"]["stage1"]["usd_amount"] == 2.0
    assert pos["total_usd"] == 2.0


def test_record_pool_key_is_safe_noop_if_position_does_not_exist():
    pool_key = {"currency0": "0x0", "currency1": "0xDEF", "fee": 3000, "tick_spacing": 60, "hooks": "0x0"}
    # No record_stage_entry/record_fill call first -- position genuinely doesn't exist.
    ps.record_pool_key("robinhood_chain", "0xDEF", pool_key)
    assert ps.get_position("robinhood_chain", "0xDEF") is None


def test_get_cached_pool_key_returns_exactly_what_was_cached():
    ps.record_stage_entry("robinhood_chain", "0xGHI", "stage1", 2.0, 40000.0, "test entry")
    pool_key = {"currency0": "0x0", "currency1": "0xGHI", "fee": 500, "tick_spacing": 10, "hooks": "0x1"}
    ps.record_pool_key("robinhood_chain", "0xGHI", pool_key)
    assert ps.get_cached_pool_key("robinhood_chain", "0xGHI") == pool_key


def test_get_cached_pool_key_returns_none_when_position_exists_but_has_no_pool_key():
    # Simulates a position opened by code from BEFORE this fix existed.
    ps.record_stage_entry("robinhood_chain", "0xJKL", "stage1", 2.0, 40000.0, "test entry")
    assert ps.get_cached_pool_key("robinhood_chain", "0xJKL") is None


def test_get_cached_pool_key_returns_none_for_nonexistent_token():
    assert ps.get_cached_pool_key("robinhood_chain", "0xNEVER_OPENED") is None


def test_record_pool_key_overwrites_a_previously_cached_pool_key():
    # Defensive: if this is ever called twice (shouldn't happen in real use,
    # but must not corrupt state if it does), the second call's data wins
    # cleanly rather than merging/duplicating.
    ps.record_stage_entry("robinhood_chain", "0xMNO", "stage1", 2.0, 40000.0, "test entry")
    old_key = {"currency0": "0x0", "currency1": "0xMNO", "fee": 3000, "tick_spacing": 60, "hooks": "0x0"}
    new_key = {"currency0": "0x0", "currency1": "0xMNO", "fee": 500, "tick_spacing": 10, "hooks": "0x1"}
    ps.record_pool_key("robinhood_chain", "0xMNO", old_key, block=1)
    ps.record_pool_key("robinhood_chain", "0xMNO", new_key, block=2)
    pos = ps.get_position("robinhood_chain", "0xMNO")
    assert pos["pool_key"] == new_key
    assert pos["pool_found_at_block"] == 2
