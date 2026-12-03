"""One-off manual test: real $2 buy of ROOQ on Robinhood Chain, to verify the live
execution path works end-to-end. Run this directly on the Windows machine with
`python test_live_buy.py` (NOT through device_bash's sandbox, which has no internet
access to api.dexscreener.com). Safe to delete after running once."""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as swap

ADDR = "0x18E674231A58c239Dc7DaeDcffE15Ec3A24cff5c"  # HOOKR, confirmed real native-ETH v4 pool, $889K liquidity

print("Attempting real $2 buy of HOOKR on Robinhood Chain...")
result = swap.execute_buy_robinhood_chain(ADDR, 2.0)
print("ok:", result.ok)
print("reason:", result.reason)
print("tx_signature:", result.tx_signature)
print("filled_amount_tokens:", result.filled_amount_tokens)
