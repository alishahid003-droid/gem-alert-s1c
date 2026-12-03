"""
Real, end-to-end verification that the User-Agent fix works through the
app's own real rpc_call() -- not a standalone urllib test, the exact
function every chain's buy/sell/quote call in swap_executor.py uses.
"""
from executor.rpc_pool import rpc_call

print("=== robinhood_chain via real rpc_call() ===")
r = rpc_call("robinhood_chain", "eth_chainId", [])
print(r)
if r.get("ok") and r.get("result") == "0x1237":
    print("PASS -- 0x1237 (4663) confirmed, real chain, via the app's own call path")
else:
    print("still failing -- investigate further, do not assume fixed")
