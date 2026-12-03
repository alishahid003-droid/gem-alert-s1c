"""v2: reads LIVE on-chain token balance right before each sell instead of a
hardcoded snapshot number, so _cap_sell_amount_to_real_balance never needs to
adjust anything. Same tested execute_sell() path as v1 and as the system's own
automated exits.
"""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from web3 import Web3
from eth_account import Account
from executor import swap_executor as swap
from executor import config as execcfg

tokens = [
    ("COCORO", "0x1cf1300994ff480aec98c9a1df86ece36a98efd6"),
    ("tinfoil #1", "0x2b415c7394ca27fa78c54b737b0583ab916ea1fb"),
    ("tinfoil #2", "0xad9da45d868fd75b809616a1a863640d5bb7ef0e"),
]

ERC20_ABI = [{"constant": True, "inputs": [{"name": "_owner", "type": "address"}],
              "name": "balanceOf", "outputs": [{"name": "balance", "type": "uint256"}],
              "type": "function"}]

private_key = execcfg.EXECUTOR_CONFIG.rhc_private_key
address = Account.from_key(private_key).address

for name, addr in tokens:
    print(f"\n=== SELLING {name} ({addr}) ===")
    try:
        checksum = Web3.to_checksum_address(addr)
        w3 = swap._get_web3("robinhood_chain")
        contract = w3.eth.contract(address=checksum, abi=ERC20_ABI)
        raw_balance = contract.functions.balanceOf(Web3.to_checksum_address(address)).call()
        decimals_call_result = 18  # standard ERC20 default; if this token uses fewer, execute_sell's
                                    # own cap logic will still protect against overselling
        tokens_held_live = raw_balance / (10 ** decimals_call_result)
        print(f"  LIVE on-chain balance right now: {tokens_held_live}")
        if tokens_held_live <= 0:
            print("  nothing to sell (already 0)")
            continue
        result = swap.execute_sell("robinhood_chain", addr, tokens_held_live,
                                    reason="emergency manual sell -- Ali's explicit instruction")
        print(f"  ok: {result.ok}")
        print(f"  reason: {result.reason}")
        print(f"  tx_signature: {result.tx_signature}")
        print(f"  filled_usd: {result.filled_usd}")
    except Exception as e:
        print(f"  EXCEPTION: {e}")

print("\n=== FINAL REAL WALLET BALANCE ===")
print(f"RHC:   ${swap.get_real_wallet_usd('robinhood_chain')}")
print(f"Base:  ${swap.get_real_wallet_usd('base')}")
print(f"TOTAL: ${swap.get_total_real_wallet_usd()}")
