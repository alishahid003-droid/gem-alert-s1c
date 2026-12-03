"""One-off manual test: sell back the real Basecat position bought in
test_live_buy_base.py, to verify the live Base SELL path (_sell_base via
execute_sell) works end-to-end -- the approve-then-swap two-step pattern,
distinct from the buy path's single-step native-ETH-in swap.

Run this directly on the Windows machine with `python test_live_sell_base.py`
(NOT through device_bash's sandbox). Safe to delete after running once.
"""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as swap

ADDR = "0xaa3daF2258579054715E08F24f9a377c75f1183a"  # Basecat -- the real position bought earlier this session
AMOUNT = 153832.9200707009  # the real filled_amount_tokens from the buy test's own output

print(f"Attempting real sell of {AMOUNT} Basecat back to ETH on Base...")
result = swap.execute_sell("base", ADDR, AMOUNT, reason="manual sell-path verification test")
print("ok:", result.ok)
print("reason:", result.reason)
print("tx_signature:", result.tx_signature)
print("filled_usd:", result.filled_usd)
