"""Emergency manual sell (14 Nov 2026, Ali's explicit go-ahead before leaving for
hospital): sell the 3 real RHC compound positions that were invisible to the
auto-sell engine due to the position_state wiring gap (fixed in commit e5dd99b,
but that fix is NOT retroactive -- these 3 were bought before the fix existed).
Uses the exact same swap_executor.execute_sell() the system's own automated
exits use -- same tested code path, same .env key, nothing new or unproven.
"""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as swap
from executor import paper_ledger

positions = [
    {"token": "0x1cf1300994ff480aec98c9a1df86ece36a98efd6", "tokens": 421029.62479900115, "name": "COCORO"},
    {"token": "0x2b415c7394ca27fa78c54b737b0583ab916ea1fb", "tokens": 187236.63524109064, "name": "tinfoil #1"},
    {"token": "0xad9da45d868fd75b809616a1a863640d5bb7ef0e", "tokens": 100411.29467015753, "name": "tinfoil #2"},
]

for p in positions:
    print(f"\n=== SELLING {p['name']} ({p['token']}) ===")
    print(f"  attempting to sell {p['tokens']} tokens...")
    try:
        result = swap.execute_sell("robinhood_chain", p["token"], p["tokens"],
                                    reason="emergency manual sell -- Ali's explicit instruction, "
                                           "position_state wiring gap meant auto-sell never saw this")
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
