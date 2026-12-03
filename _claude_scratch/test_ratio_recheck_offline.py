"""Offline test for the mcap/liq ratio re-check fix, BEFORE wiring into either system.
Simulates fetch_dexscreener_snapshot results and verifies the re-check logic rejects
exactly the cases it should and nothing else."""

MC_MAX_MCAP_LIQ_RATIO = 1.4

def should_reject_on_fresh_ratio(fresh_mcap, fresh_liq):
    """The exact same rule as multichain_sniper.py's scan-time check (line 394),
    applied to the FRESH confirmed price/liquidity instead of scan-time values.
    Fails open (never rejects) on missing data, same convention as the original."""
    if fresh_liq is None or fresh_liq <= 0 or fresh_mcap is None:
        return False
    return (fresh_mcap / fresh_liq) >= MC_MAX_MCAP_LIQ_RATIO

test_cases = [
    # (fresh_mcap, fresh_liq, expected_reject, label)
    (38925.0, 33523.0, False, "real win case, ratio 1.161 -- should NOT reject"),
    (86777.0, 30459.0, True,  "real loss case, ratio 2.849 -- SHOULD reject (pumped past scan)"),
    (62295.0, 35005.0, True,  "real loss case, ratio 1.780 -- SHOULD reject"),
    (55565.0, 26919.0, True,  "real loss case, ratio 2.064 -- SHOULD reject"),
    (45882.0, 30154.0, True,  "real WIN case, ratio 1.522 -- SHOULD reject anyway (luck, not signal)"),
    (30279.0, 29091.0, False, "real loss case, ratio 1.041 -- should NOT reject (this loss wasn't a ratio problem)"),
    (None, 30000.0, False, "missing mcap -- fail open, never reject"),
    (30000.0, None, False, "missing liq -- fail open, never reject"),
    (30000.0, 0.0, False, "zero liq -- fail open, never reject (same as original's liq<=0 check)"),
    (42000.0, 30000.0, True, "exactly at ceiling, ratio = 1.4 exactly -- SHOULD reject (>= not >)"),
    (41999.0, 30000.0, False, "just under ceiling, ratio = 1.39996 -- should NOT reject"),
]

passed = 0
failed = 0
for mcap, liq, expected, label in test_cases:
    result = should_reject_on_fresh_ratio(mcap, liq)
    status = "PASS" if result == expected else "FAIL"
    if result == expected:
        passed += 1
    else:
        failed += 1
    print(f"[{status}] {label}: got reject={result}, expected={expected}")

print()
print(f"{passed} passed, {failed} failed")
assert failed == 0, "offline test failed -- do not wire into either system yet"
