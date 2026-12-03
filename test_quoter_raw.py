"""Free diagnostic: calls the real on-chain V4 quoter for the exact failing
sell, and fully auto-decodes whatever revert comes back -- no manual
hex-copying needed, the script prints the final human-readable answer
itself."""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor.swap_executor import UNISWAP_V4_QUOTER_RHC
from executor.rhc_v4_swap import build_quote_exact_input_single_calldata
from executor.rhc_pool_discovery import find_v4_pool, NATIVE_CURRENCY as RHC_NATIVE_CURRENCY
from executor.rpc_pool import rpc_call
from web3 import Web3
from eth_utils import keccak

token_checksum = Web3.to_checksum_address("0x2b415c7394ca27fa78c54b737b0583ab916ea1fb")
pool = find_v4_pool(token_checksum, quote_currency=RHC_NATIVE_CURRENCY)
print("pool:", pool)
pool_key = pool["pool_key"]

raw_amount = int(1872.3664 * 10**18)
calldata = build_quote_exact_input_single_calldata(pool_key, False, raw_amount)
print(f"quoter calldata: {len(calldata)} bytes")

result = rpc_call("robinhood_chain", "eth_call", [{"to": UNISWAP_V4_QUOTER_RHC, "data": "0x" + calldata.hex()}, "latest"])
print(f"\nok={result.get('ok')}")

if result.get("ok"):
    print(f"SUCCESS (unexpected -- quoter normally reverts by design): {result['result']}")
else:
    reason = result.get("reason", "")
    print(f"raw reason: {reason}")
    # Pull the 'data' field out of the raw RPC error dict, which is embedded as a string
    import re
    m = re.search(r"'data':\s*'(0x[0-9a-fA-F]*)'", reason)
    if not m:
        print("\nCould not find a 'data' hex field in the error -- nothing more to decode.")
        sys.exit(0)
    data_hex = m.group(1)
    print(f"\nextracted data: {data_hex}  ({(len(data_hex)-2)//2} bytes)")
    data_bytes = bytes.fromhex(data_hex[2:])
    outer_selector = data_bytes[:4]
    print(f"outer selector: 0x{outer_selector.hex()}")

    # Try decoding as UnexpectedRevertBytes(bytes) first
    unexpected_sel = keccak(text="UnexpectedRevertBytes(bytes)")[:4]
    quoteswap_sel = keccak(text="QuoteSwap(uint256)")[:4]
    print(f"UnexpectedRevertBytes(bytes) selector: 0x{unexpected_sel.hex()}")
    print(f"QuoteSwap(uint256) selector:          0x{quoteswap_sel.hex()}")

    if outer_selector == quoteswap_sel:
        amount = int.from_bytes(data_bytes[4:36], "big")
        print(f"\n*** THIS IS THE REAL QUOTE: amountOut = {amount} raw units ({amount / 10**18} tokens at 18 decimals) ***")
    elif outer_selector == unexpected_sel:
        from eth_abi import decode as abi_decode
        try:
            inner = abi_decode(["bytes"], data_bytes[4:])[0]
            print(f"inner revertData: 0x{inner.hex()}  ({len(inner)} bytes)")
            if len(inner) >= 4:
                inner_sel = inner[:4]
                print(f"inner selector: 0x{inner_sel.hex()}")
                if inner_sel == quoteswap_sel and len(inner) >= 36:
                    amount = int.from_bytes(inner[4:36], "big")
                    print(f"\n*** REAL QUOTE (via UnexpectedRevertBytes wrapper): amountOut = {amount} raw units ({amount/10**18} tokens) ***")
                else:
                    print(f"\nInner error is something else -- not a quote. Full inner hex above is the real revert reason to investigate.")
        except Exception as e:
            print(f"Could not ABI-decode inner bytes: {e}")
    else:
        print(f"\nUnrecognized outer selector -- not QuoteSwap or UnexpectedRevertBytes. Raw data above is the real answer.")
