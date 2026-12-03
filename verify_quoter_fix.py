"""Free, final verification (14 Nov 2026) of the REAL quote-decoding fix
just applied to _rhc_quote_exact_input_single itself -- calls the actual
live function (not a copy), against the real chain, to prove it now
correctly extracts a real quote instead of wrongly reporting None."""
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

print("Testing the REAL, now-fixed _rhc_quote_exact_input_single function:\n")

for frac, label in [(0.01, "1% (same size that failed all session)"),
                     (0.05, "5%"),
                     (1.0, "100% (full real position)")]:
    amount_tokens = 187236.635241 * frac
    raw_amount = int(amount_tokens * 10**18)
    quoted = _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=raw_amount)
    if quoted is not None:
        print(f"{label}: SUCCESS -- real quote = {quoted} raw units ({quoted/10**18:.6f} RHC ether)")
    else:
        print(f"{label}: still None -- genuinely no quote (real liquidity limit) or still broken")
