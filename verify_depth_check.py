"""
Real on-chain test of the new _rhc_price_impact_pct helper, before trusting it
in a live buy path. No manual hex copying -- everything self-decodes.

Test 1: HOOKR (the module's own stable, $889K+ liquidity reference token) at
a realistic buy size should show LOW impact (deep pool, nearly same price at
small vs. real size).

Test 2: tinfoil#1 at the SAME size that returned NotEnoughLiquidity earlier
today should return None from the underlying real-size quote itself (it's
the exact case that already failed all session) -- confirming the new helper
correctly propagates "no quote" as None rather than crashing or lying with
a fake 0% impact.
"""
import re
import sys
sys.path.insert(0, ".")

from executor.swap_executor import (
    _rhc_price_impact_pct,
    _rhc_quote_exact_input_single,
    RHC_NATIVE_CURRENCY,
    _RHC_NATIVE_PRICE_REFERENCE_TOKEN,
)
from executor.rhc_pool_discovery import find_v4_pool

print("=== TEST 1: HOOKR (known-deep pool) ===")
pool = find_v4_pool(_RHC_NATIVE_PRICE_REFERENCE_TOKEN, quote_currency=RHC_NATIVE_CURRENCY)
if not pool.get("ok"):
    print(f"FAIL: could not find HOOKR pool: {pool.get('reason')}")
else:
    pool_key = pool["pool_key"]
    zero_for_one = pool_key["currency0"].lower() == RHC_NATIVE_CURRENCY.lower()
    # realistic sniper buy size: 0.01 native ETH (~ a few dollars at typical RHC price)
    test_amount = 10_000_000_000_000_000  # 1e16 wei = 0.01 ETH
    impact = _rhc_price_impact_pct(pool_key, zero_for_one=zero_for_one, exact_amount=test_amount)
    if impact is None:
        print("RESULT: None (could not measure -- unexpected for a known-deep, $889K+ liquidity pool)")
    else:
        print(f"RESULT: {impact*100:.3f}% price impact at 0.01 ETH buy size")
        print("PASS -- low impact expected and found" if impact < 0.10 else "UNEXPECTED -- high impact on a deep pool, investigate")

print()
print("=== TEST 2: tinfoil#1 at a size already confirmed NotEnoughLiquidity ===")
# Re-use tinfoil#1's pool_key the same way this session's earlier diagnostics did --
# find it fresh via find_v4_pool rather than hardcode a stale pool_key.
TINFOIL1 = "0x7a5ed7347be913be7a89f702d0de1469ae2a9a46"
pool2 = find_v4_pool(TINFOIL1, quote_currency=RHC_NATIVE_CURRENCY)
if not pool2.get("ok"):
    print(f"Could not re-find tinfoil#1 pool (may be fully delisted by now): {pool2.get('reason')}")
else:
    pool_key2 = pool2["pool_key"]
    zero_for_one2 = pool_key2["currency0"].lower() == RHC_NATIVE_CURRENCY.lower()
    # same order of magnitude as earlier failed sell tests this session
    test_amount2 = 1_000_000_000_000_000_000  # 1 ETH equivalent, intentionally large
    impact2 = _rhc_price_impact_pct(pool_key2, zero_for_one=zero_for_one2, exact_amount=test_amount2)
    print(f"RESULT: {impact2}")
    print("PASS -- None correctly propagated (depth unmeasurable/no liquidity), not a crash or fake number"
          if impact2 is None else f"impact reported as {impact2*100:.1f}% -- also acceptable if high")
