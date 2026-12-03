"""
Debug the HOOKR 59.8% impact result -- prints the raw quotes themselves,
not just the derived ratio, so the real cause shows instead of being guessed at.
"""
import sys
sys.path.insert(0, ".")

from executor.swap_executor import (
    _rhc_quote_exact_input_single,
    RHC_NATIVE_CURRENCY,
    _RHC_NATIVE_PRICE_REFERENCE_TOKEN,
)
from executor.rhc_pool_discovery import find_v4_pool

pool = find_v4_pool(_RHC_NATIVE_PRICE_REFERENCE_TOKEN, quote_currency=RHC_NATIVE_CURRENCY)
print("pool ok:", pool.get("ok"), "reason:", pool.get("reason"))
if pool.get("ok"):
    pool_key = pool["pool_key"]
    zero_for_one = pool_key["currency0"].lower() == RHC_NATIVE_CURRENCY.lower()
    print("pool_key:", pool_key)
    print("zero_for_one:", zero_for_one)

    real_amount = 10_000_000_000_000_000   # 0.01 ETH
    ref_amount = 100_000_000_000_000        # 0.0001 ETH

    real_quote = _rhc_quote_exact_input_single(pool_key, zero_for_one, real_amount)
    ref_quote = _rhc_quote_exact_input_single(pool_key, zero_for_one, ref_amount)

    print()
    print(f"real_amount (0.01 ETH in):  {real_amount}")
    print(f"real_quote (tokens out):    {real_quote}")
    print(f"ref_amount (0.0001 ETH in): {ref_amount}")
    print(f"ref_quote (tokens out):     {ref_quote}")

    if real_quote and ref_quote:
        real_price = real_quote / real_amount
        ref_price = ref_quote / ref_amount
        print()
        print(f"real_price_per_unit: {real_price}")
        print(f"ref_price_per_unit:  {ref_price}")
        print(f"ratio real/ref:      {real_price/ref_price}")
        print(f"implied impact:      {(1 - real_price/ref_price)*100:.3f}%")
