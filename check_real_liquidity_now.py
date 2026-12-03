"""Free, real-time check (14 Nov 2026): directly reads tinfoil#1's REAL
current PoolManager token balance via eth_call to balanceOf -- the actual
swappable liquidity right now, fresh, not the session-start snapshot.
(Fixed: uses its own standalone balanceOf ABI -- the shared ERC20_ABI
constant in swap_executor.py doesn't define balanceOf, that was my error.)"""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor.rpc_pool import rpc_call
from web3 import Web3

TOKEN = Web3.to_checksum_address("0x2b415c7394ca27fa78c54b737b0583ab916ea1fb")
POOL_MANAGER = Web3.to_checksum_address("0x8366a39CC670B4001A1121B8F6A443A643e40951")
WALLET = Web3.to_checksum_address("0x8Ed0F42d873dAD46B63ceC950D757a25E88B08F5")

BALANCEOF_ABI = [{"name": "balanceOf", "type": "function", "stateMutability": "view",
                   "inputs": [{"name": "account", "type": "address"}],
                   "outputs": [{"name": "", "type": "uint256"}]}]
DECIMALS_ABI = [{"name": "decimals", "type": "function", "stateMutability": "view",
                  "inputs": [], "outputs": [{"name": "", "type": "uint8"}]}]

w3 = Web3()
token_bal = w3.eth.contract(address=TOKEN, abi=BALANCEOF_ABI)
token_dec = w3.eth.contract(address=TOKEN, abi=DECIMALS_ABI)

for label, addr in [("PoolManager (real swappable liquidity)", POOL_MANAGER), ("Ali's wallet (real holding)", WALLET)]:
    calldata = token_bal.encode_abi(abi_element_identifier="balanceOf", args=[addr])
    result = rpc_call("robinhood_chain", "eth_call", [{"to": TOKEN, "data": calldata}, "latest"])
    if result.get("ok"):
        raw = int(result["result"], 16)
        print(f"{label}: {raw} raw units = {raw / 10**18:.4f} tokens")
    else:
        print(f"{label}: FAILED -- {result.get('reason')}")

dec_calldata = token_dec.encode_abi(abi_element_identifier="decimals", args=[])
dec_result = rpc_call("robinhood_chain", "eth_call", [{"to": TOKEN, "data": dec_calldata}, "latest"])
print(f"\ndecimals check: {dec_result}")
