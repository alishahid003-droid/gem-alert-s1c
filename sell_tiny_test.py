"""14 Nov 2026 (Ali, real incident): before retrying full-size sells on COCORO/tinfoil#1/tinfoil#2
again and burning more real gas on reverts, test with a TINY amount (1% of each real holding) to
find out, cheaply, whether ANY liquidity is reachable for each token right now. Uses the real
swap_executor.execute_sell(chain, token_address, amount_tokens, reason) dispatcher -- confirmed
via `grep -n "^def execute_sell"` against the actual file, not guessed.
"""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as swap

positions = [
    ("COCORO",   "0x1cf1300994ff480aec98c9a1df86ece36a98efd6", 421029.62479900115),
    ("tinfoil#1","0x2b415c7394ca27fa78c54b737b0583ab916ea1fb", 187236.63524109064),
    ("tinfoil#2","0xad9da45d868fd75b809616a1a863640d5bb7ef0e", 100411.29467015753),
]

for name, addr, held in positions:
    tiny_amount = held * 0.01  # 1% test size
    print(f"\n=== TINY TEST SELL: {name} ({addr}) -- selling {tiny_amount:.6f} of {held:.6f} held (1%) ===")
    result = swap.execute_sell("robinhood_chain", addr, tiny_amount, "tiny liquidity test, Ali 14 Nov 2026")
    print(f"  ok: {result.ok}")
    print(f"  reason: {result.reason}")
    print(f"  tx_signature: {result.tx_signature}")
    print(f"  filled_usd: {result.filled_usd}")
