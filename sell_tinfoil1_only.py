"""14 Nov 2026 (Ali): tinfoil#1's tiny-sell test failed only due to a transient RHC RPC
rate-limit during pool discovery (eth_getLogs), NOT a liquidity problem -- its pool was
independently confirmed via Blockscout to hold real depth (~11,371 tokens vs our 187,236
held, only ~16x oversized, unlike COCORO/tinfoil#2's near-empty pools). Retrying just this
one token, same tiny 1% test size, after a short wait for the rate limit to clear."""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as swap

addr = "0x2b415c7394ca27fa78c54b737b0583ab916ea1fb"
held = 187236.63524109064
tiny_amount = held * 0.01

print(f"=== TINY TEST SELL (retry): tinfoil#1 -- selling {tiny_amount:.6f} of {held:.6f} held (1%) ===")
result = swap.execute_sell("robinhood_chain", addr, tiny_amount, "tiny liquidity test retry, Ali 14 Nov 2026")
print(f"  ok: {result.ok}")
print(f"  reason: {result.reason}")
print(f"  tx_signature: {result.tx_signature}")
print(f"  filled_usd: {result.filled_usd}")
