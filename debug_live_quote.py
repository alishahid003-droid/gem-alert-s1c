import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor.swap_executor import UNISWAP_V4_QUOTER_RHC
from executor.rhc_v4_swap import build_quote_exact_input_single_calldata
from executor.rhc_pool_discovery import find_v4_pool, NATIVE_CURRENCY as RHC_NATIVE_CURRENCY
from executor.rpc_pool import rpc_call
from web3 import Web3

token_checksum = Web3.to_checksum_address("0x2b415c7394ca27fa78c54b737b0583ab916ea1fb")
pool = find_v4_pool(token_checksum, quote_currency=RHC_NATIVE_CURRENCY)
pool_key = pool["pool_key"]

# smallest size (1%) -- same one that's failed every single time
raw_amount = int(187236.635241 * 0.01 * 10**18)
calldata = build_quote_exact_input_single_calldata(pool_key, False, raw_amount)
result = rpc_call("robinhood_chain", "eth_call", [{"to": UNISWAP_V4_QUOTER_RHC, "data": "0x" + calldata.hex()}, "latest"])
print("FULL RAW RESULT DICT:")
print(repr(result))
