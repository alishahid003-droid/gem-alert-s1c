"""One-off manual test: sell back the real HOOKR position bought in
test_live_buy.py, to verify the live Robinhood Chain SELL path
(_sell_robinhood_chain via execute_sell) works end-to-end. This is the
other half of the pool-discovery fix verification -- find_v4_pool() is
shared by both buy and sell, but the sell path also exercises the
2-step Permit2 approval chain that the buy path never touches.

Run this directly on the Windows machine with `python test_live_sell_rhc.py`
(NOT through device_bash's sandbox -- no internet access to the real RHC RPC
or DexScreener). Safe to delete after running once.
"""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as swap

ADDR = "0x18E674231A58c239Dc7DaeDcffE15Ec3A24cff5c"  # HOOKR -- the real position bought earlier this session
AMOUNT = 121.97133168437847  # the real filled_amount_tokens from the buy test's own output

print(f"Attempting real sell of {AMOUNT} HOOKR back to ETH on Robinhood Chain...")
result = swap.execute_sell("robinhood_chain", ADDR, AMOUNT, reason="manual sell-path verification test")
print("ok:", result.ok)
print("reason:", result.reason)
print("tx_signature:", result.tx_signature)
print("filled_usd:", result.filled_usd)
