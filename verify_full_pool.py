"""Final end-to-end check: pool now has 2 real RHC endpoints, rpc_call()
picks the first healthy one, and the structure is syntactically and
logically sound. Also prints the full pool so Ali can see it directly."""
from executor.rpc_pool import rpc_call, RPC_ENDPOINT_POOLS

print("=== robinhood_chain pool now contains ===")
for url in RPC_ENDPOINT_POOLS["robinhood_chain"]:
    print(" -", url)

print()
print("=== real rpc_call() test ===")
r = rpc_call("robinhood_chain", "eth_chainId", [])
print(r)
if r.get("ok") and r.get("result") == "0x1237":
    print("PASS")
else:
    print("FAIL -- investigate")
