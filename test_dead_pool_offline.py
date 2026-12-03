"""
Offline, no-network unit test of the new dead-pool streak logic -- just
the streak counter itself, which is pure local state. Confirms:
  1. A single low reading does NOT fire (needs 2 consecutive by default).
  2. Two consecutive low readings DO advance the streak to the threshold.
  3. A None reading does not reset or advance an in-progress streak.
  4. A healthy reading resets the streak to 0.
"""
import sys
sys.path.insert(0, ".")
import state
from executor.exit_rules import _update_dead_pool_streak, dead_pool_liquidity_floor_usd, dead_pool_confirm_polls

CHAIN, TOKEN = "robinhood_chain", "0xTESTTOKENOFFLINEONLY00000000000000000000"
floor = dead_pool_liquidity_floor_usd()
confirm = dead_pool_confirm_polls()
print(f"floor=${floor}, confirm_polls={confirm}")

# reset any stale state from a prior run
state.set_value(f"exec_dead_pool_streak:{CHAIN}:{TOKEN}", 0)

print()
print("=== Test 1: single low reading ===")
s1 = _update_dead_pool_streak(CHAIN, TOKEN, floor - 1)
print(f"streak after 1 low reading: {s1} (should be 1, below threshold {confirm})")
assert s1 == 1, "FAIL"
assert s1 < confirm, "FAIL -- should not fire yet"
print("PASS")

print()
print("=== Test 2: None reading does not advance or reset ===")
s2 = _update_dead_pool_streak(CHAIN, TOKEN, None)
print(f"streak after None reading: {s2} (should still be 1, unchanged)")
assert s2 == 1, "FAIL"
print("PASS")

print()
print("=== Test 3: second consecutive low reading reaches threshold ===")
s3 = _update_dead_pool_streak(CHAIN, TOKEN, floor - 1)
print(f"streak after 2nd low reading: {s3} (should be 2, >= threshold {confirm})")
assert s3 >= confirm, "FAIL -- should fire now"
print("PASS")

print()
print("=== Test 4: a healthy reading resets the streak ===")
s4 = _update_dead_pool_streak(CHAIN, TOKEN, floor + 10000)
print(f"streak after healthy reading: {s4} (should be 0)")
assert s4 == 0, "FAIL"
print("PASS")

print()
print("ALL OFFLINE TESTS PASSED")
