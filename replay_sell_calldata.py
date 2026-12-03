"""Free diagnostic (14 Nov 2026, Ali's real incident): replays the EXACT
same sell calldata that keeps reverting on-chain, but as a read-only
eth_call instead of a signed, gas-paying transaction. Costs nothing.

Why this beats another real retry: eth_call lets us pass an enormous gas
value with zero real cost, which rules gas limit in or out completely,
AND most RPC nodes return the actual Solidity revert reason/selector in
the eth_call error response -- usually far more specific than the bare
"out of gas" we've been getting from mined-transaction traces.

Run this directly on the Windows machine:
  cd gem-alert-s1c_6
  python replay_sell_calldata.py <token_address> <amount_tokens>

Example (tinfoil#1, same 1% test amount that reverted for real,
tx 0x352b4c19bff65f7b4b05a314bc058e33769a002969a12e7b79b2c6e19a8b8062):
  python replay_sell_calldata.py 0x2b415c7394ca27fa78c54b737b0583ab916ea1fb 1872.3664
"""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()

from web3 import Web3
from eth_account import Account

from executor.swap_executor import (
    EXECUTOR_CONFIG, ERC20_ABI, UNISWAP_V4_UNIVERSAL_ROUTER_RHC,
    _encode_router_call, _rhc_quote_exact_input_single, RHC_SELL_SLIPPAGE_TOLERANCE,
)
from executor.rhc_v4_swap import build_v4_exact_in_single_calldata
from executor.rhc_pool_discovery import find_v4_pool, NATIVE_CURRENCY as RHC_NATIVE_CURRENCY
from executor.rpc_pool import rpc_call

if len(sys.argv) != 3:
    print("Usage: python replay_sell_calldata.py <token_address> <amount_tokens>")
    sys.exit(1)

token_address = sys.argv[1]
amount_tokens = float(sys.argv[2])

token_checksum = Web3.to_checksum_address(token_address.lower())
w3 = Web3()
account = Account.from_key(EXECUTOR_CONFIG.rhc_private_key)
token = w3.eth.contract(address=token_checksum, abi=ERC20_ABI)
router_addr = Web3.to_checksum_address(UNISWAP_V4_UNIVERSAL_ROUTER_RHC)

print(f"=== Replaying sell calldata (read-only eth_call, zero gas cost) ===")
print(f"Token:  {token_checksum}")
print(f"Wallet: {account.address}")
print(f"Amount: {amount_tokens} tokens\n")

decimals_calldata = _encode_router_call(token, "decimals", [])
decimals_result = rpc_call("robinhood_chain", "eth_call", [{"to": token_checksum, "data": decimals_calldata}, "latest"])
if not decimals_result.get("ok"):
    print(f"FAILED to fetch decimals: {decimals_result.get('reason')}")
    sys.exit(1)
decimals = int(decimals_result["result"], 16)
raw_amount = int(amount_tokens * (10 ** decimals))
print(f"decimals={decimals}, raw_amount={raw_amount}")

pool = find_v4_pool(token_checksum, quote_currency=RHC_NATIVE_CURRENCY)
if not pool.get("ok"):
    print(f"FAILED to find pool: {pool.get('reason')}")
    sys.exit(1)
pool_key = pool["pool_key"]
print(f"pool_key: {pool_key}")

zero_for_one = pool_key["currency1"].lower() == token_checksum.lower()
if not zero_for_one:
    print("REFUSED: pool_key currency1 is not this token -- same guard real code uses")
    sys.exit(1)

quoted_out = _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=raw_amount)
amount_out_minimum = int(quoted_out * (1 - RHC_SELL_SLIPPAGE_TOLERANCE)) if quoted_out else 0
print(f"quoted_out={quoted_out}, amount_out_minimum={amount_out_minimum}")

deadline = int(__import__("time").time()) + 300
calldata = build_v4_exact_in_single_calldata(
    pool_key, zero_for_one=False, amount_in=raw_amount, amount_out_minimum=amount_out_minimum,
    deadline=deadline,
)
calldata_hex = "0x" + calldata.hex() if not calldata.hex().startswith("0x") else calldata.hex()
print(f"calldata length: {len(calldata)} bytes\n")

for gas_hex, label in [(hex(2_500_000), "2.5M gas (same as real failing tx)"),
                        (hex(30_000_000), "30M gas (way beyond any real block gas a wallet would ever need)")]:
    print(f"--- eth_call with gas={label} ---")
    call_obj = {"from": account.address, "to": router_addr, "data": calldata_hex, "gas": gas_hex}
    result = rpc_call("robinhood_chain", "eth_call", [call_obj, "latest"])
    if result.get("ok"):
        print(f"  SUCCESS -- call returned: {result['result']}")
        print(f"  This means the swap WOULD succeed on-chain at this gas level.")
    else:
        print(f"  REVERTED -- raw RPC error: {result.get('reason')}")
        print(f"  (endpoint tried: {result.get('tried')})")
    print()

print("=== Done. No real gas was spent -- this was entirely read-only. ===")
