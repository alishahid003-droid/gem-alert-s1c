"""Free dry-run verification (14 Nov 2026) of the liquidity-shrink fix just
applied to _sell_robinhood_chain. Manually walks the SAME shrink logic
(50% -> 25% -> 10% -> 5% -> 1%) against the real on-chain quoter for
tinfoil#1, to prove a quote actually succeeds at some smaller size BEFORE
Ali spends any real gas re-testing the live code path."""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor.swap_executor import _rhc_quote_exact_input_single
from executor.rhc_pool_discovery import find_v4_pool, NATIVE_CURRENCY as RHC_NATIVE_CURRENCY
from web3 import Web3

token_checksum = Web3.to_checksum_address("0x2b415c7394ca27fa78c54b737b0583ab916ea1fb")
pool = find_v4_pool(token_checksum, quote_currency=RHC_NATIVE_CURRENCY)
pool_key = pool["pool_key"]

original_amount_tokens = 187236.635241  # Ali's real full tinfoil#1 position size, from the
                                          # Blockscout holder balance pulled earlier this session
original_raw = int(original_amount_tokens * 10**18)

print(f"Original full position: {original_amount_tokens} tokens ({original_raw} raw units)\n")

quoted = _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=original_raw)
print(f"Quote at 100% (full position): {quoted}")

for frac in [0.5, 0.25, 0.10, 0.05, 0.01]:
    amt = int(original_raw * frac)
    q = _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=amt)
    print(f"Quote at {frac:.0%} ({amt} raw units / {amt/10**18:.4f} tokens): {q}")
    if q:
        print(f"  --> SUCCESS at {frac:.0%} -- this is the size the new fix would actually sell")
        break
else:
    print("\nNo quote succeeded even at 1% -- pool may be effectively unsellable right now at any size.")
