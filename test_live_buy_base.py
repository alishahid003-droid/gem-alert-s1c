"""One-off manual test: real $2 buy of Basecat on Base, to verify the live Base
execution path (execute_buy_base, standard Uniswap V2 router) works end-to-end.
Run this directly on the Windows machine with `python test_live_buy_base.py`
(NOT through device_bash's sandbox, which has no internet access to
api.dexscreener.com or the real Base RPC). Safe to delete after running once.

Token chosen via real on-chain verification (14 Nov 2026):
- Confirmed a real, live swap went through Base's actual Uniswap V2 Router02
  (0x4752ba5DBc23f44D87826276BF6Fd6b1C372aD24, BaseScan-verified) trading
  WETH for Basecat seconds before this script was written.
- Confirmed via DexScreener's own API that the pool
  (0x0b26a4897058DBfb054C18b6dcD7f9e8BdBE384c) is explicitly labeled "v2"
  (not v3/Aerodrome), paired against real WETH, with $172,194 liquidity.
- Note: pool is brand new (created within the last hour) with only buys so far
  (no sells yet) -- fine for proving the buy path works, but don't read
  anything into its price action.
"""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as swap

ADDR = "0xaa3daF2258579054715E08F24f9a377c75f1183a"  # Basecat, confirmed real v2 WETH pool, $172K liquidity

print("Attempting real $2 buy of Basecat on Base...")
result = swap.execute_buy_base(ADDR, 2.0)
print("ok:", result.ok)
print("reason:", result.reason)
print("tx_signature:", result.tx_signature)
print("filled_amount_tokens:", result.filled_amount_tokens)
