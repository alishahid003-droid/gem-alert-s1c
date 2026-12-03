import sys
sys.path.insert(0, ".")
from executor.swap_executor import _try_parse_quoteswap_revert

# Use the EXACT real reason string shape we captured earlier from test_quoter_raw.py's
# ok=False / 'reason': "rpc error from ...: {'code': 3, 'message': 'execution reverted', 'data': '0x6190b2b0...'}"
fake_reason = ("rpc error from https://rpc.mainnet.chain.robinhood.com: "
               "{'code': 3, 'message': 'execution reverted', 'data': "
               "'0x6190b2b00000000000000000000000000000000000000000000000000000000000000020"
               "00000000000000000000000000000000000000000000000000000000000000024"
               "7a5ed7347be913be7a89f702d0de1469ae2a9a46eb05798442d4ab5e5487e89640abb51d"
               "00000000000000000000000000000000000000000000000000000000'}")

print("Testing _try_parse_quoteswap_revert against the REAL captured NotEnoughLiquidity case")
print("(this one SHOULD return None -- it's a genuine error, not a quote):")
result = _try_parse_quoteswap_revert(fake_reason)
print(f"  -> {result}  (expected: None, since this is NotEnoughLiquidity, a real error)\n")

# Now test against a SYNTHETIC real QuoteSwap(uint256) success case to make sure
# the happy path itself actually works, independent of which real case we hit on-chain.
from eth_utils import keccak
quoteswap_sel = keccak(text="QuoteSwap(uint256)")[:4]
fake_amount = 12345678900000000000  # 12.3456789 fake tokens, arbitrary test value
fake_quote_data = "0x" + quoteswap_sel.hex() + fake_amount.to_bytes(32, "big").hex()
fake_reason2 = (f"rpc error from https://rpc.mainnet.chain.robinhood.com: "
                f"{{'code': 3, 'message': 'execution reverted', 'data': '{fake_quote_data}'}}")
print("Testing against a SYNTHETIC direct QuoteSwap(uint256) revert (happy path):")
result2 = _try_parse_quoteswap_revert(fake_reason2)
print(f"  -> {result2}  (expected: {fake_amount})")
