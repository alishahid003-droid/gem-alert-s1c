"""
Fourth probe -- tests whether this codebase's own rpc_call()/post()/
_request_with_429_retry() timeout machinery ACTUALLY bounds a real call,
by calling the real find_v4_pool() path (via rpc_call directly, same as
it uses) against the real RHC endpoint, and separately checking installed
package versions. Read-only. No wallet, no keys, no spending.

Run from the gem-alert-s1c_6 folder:
    python probe_timeout_enforcement.py
"""
import sys
import time
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()

print("=" * 70)
print("PACKAGE VERSIONS")
print("=" * 70)
import requests
import urllib3
print(f"requests: {requests.__version__}")
print(f"urllib3:  {urllib3.__version__}")
try:
    import tenacity
    print(f"tenacity: {tenacity.__version__}")
except Exception as e:
    print(f"tenacity: could not import ({e})")

print("\n" + "=" * 70)
print("REAL eth_getLogs CALL -- same call find_v4_pool() makes, timed")
print("=" * 70)
from executor.rpc_pool import rpc_call  # noqa: E402

POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
INITIALIZE_TOPIC0 = "0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438"

t0 = time.time()
tip_result = rpc_call("robinhood_chain", "eth_blockNumber", [])
print(f"[1] eth_blockNumber: elapsed={time.time()-t0:.2f}s ok={tip_result.get('ok')}")
if not tip_result.get("ok"):
    print(f"    FAILED: {tip_result}")
    sys.exit(1)
tip = int(tip_result["result"], 16)
from_block = max(0, tip - 5000)

t0 = time.time()
logs_result = rpc_call("robinhood_chain", "eth_getLogs", [{
    "address": POOL_MANAGER,
    "topics": [INITIALIZE_TOPIC0],
    "fromBlock": hex(from_block),
    "toBlock": hex(tip),
}])
elapsed = time.time() - t0
print(f"[2] eth_getLogs (5000 blocks): elapsed={elapsed:.2f}s ok={logs_result.get('ok')}")
if logs_result.get("ok"):
    print(f"    OK -- {len(logs_result.get('result') or [])} Initialize event(s) found")
else:
    print(f"    FAILED: {logs_result.get('reason')}")
    print(f"    tried: {logs_result.get('tried')}")

print("\n" + "=" * 70)
print("DIRECT requests.Session CALL WITH A DELIBERATELY SHORT 3s TIMEOUT")
print("(proves whether requests/urllib3 itself enforces read timeouts at all")
print(" on this machine -- if this ALSO hangs past ~4-5s, it's not this")
print(" codebase's bug, it's something about requests/urllib3/the OS here)")
print("=" * 70)
t0 = time.time()
try:
    r = requests.post(
        "https://rpc.mainnet.chain.robinhood.com",
        json={"jsonrpc": "2.0", "id": 1, "method": "eth_getLogs", "params": [{
            "address": POOL_MANAGER,
            "topics": [INITIALIZE_TOPIC0],
            "fromBlock": hex(from_block),
            "toBlock": hex(tip),
        }]},
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"},
        timeout=(3, 3),
    )
    print(f"    completed in {time.time()-t0:.2f}s, status={r.status_code}")
except requests.exceptions.ReadTimeout as e:
    print(f"    ReadTimeout correctly raised after {time.time()-t0:.2f}s (expected ~3s): {e}")
except requests.exceptions.ConnectTimeout as e:
    print(f"    ConnectTimeout correctly raised after {time.time()-t0:.2f}s (expected ~3s): {e}")
except Exception as e:
    print(f"    OTHER exception after {time.time()-t0:.2f}s: {type(e).__name__}: {e}")

print("\nIf [2] above took a LONG time (minutes) but the short-timeout test")
print("just above it clearly respected the 3s bound, then rpc_call()'s own")
print("15s default IS being enforced correctly for a plain call -- meaning")
print("today's real hang must have happened somewhere else (e.g. inside")
print("tenacity's retry loop repeating something, or api_budget.gate(),")
print("not a broken timeout). If the short-timeout test ALSO hangs past a")
print("few seconds, timeouts are not being enforced at all on this machine")
print("for this host, regardless of what this codebase's code says.")
print("=" * 70)
