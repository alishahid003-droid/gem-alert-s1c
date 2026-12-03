"""
First-ever real, live test of Base's RPC pool -- flagged as UNTESTED in
executor/rpc_pool.py's own docstring since 3 Nov 2026. Confirms each of
the 3 configured endpoints is reachable and answers correctly (chainId
0x2105 = 8453, Base mainnet) through the app's own real rpc_call()
function, now that the User-Agent fix (commit 4144c31) is live.
"""
from executor.rpc_pool import rpc_call, RPC_ENDPOINT_POOLS

print("=== base pool configured endpoints ===")
for url in RPC_ENDPOINT_POOLS["base"]:
    print(" -", url)

print()
print("=== real rpc_call() test (uses pool failover automatically) ===")
r = rpc_call("base", "eth_chainId", [])
print(r)
if r.get("ok") and r.get("result") == "0x2105":
    print(f"PASS -- 0x2105 (8453) confirmed, real chain, via endpoint: {r.get('endpoint_used')}")
else:
    print("FAIL or unexpected result -- investigate")

print()
print("=== testing EACH endpoint individually (bypassing failover) to confirm all 3, not just the first) ===")
import utils.http as http_mod
for url in RPC_ENDPOINT_POOLS["base"]:
    try:
        resp = http_mod.post_json(url, json={"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []}, timeout=10)
        print(f"{url}: {resp}")
    except Exception as e:
        print(f"{url}: FAILED -> {type(e).__name__}: {e}")
