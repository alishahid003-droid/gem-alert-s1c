"""
Second probe -- same read-only eth_getLogs call as probe_rhc_rpc.py, but this
time going through the REAL codebase's own rpc_call() / post_json() / Session
/ tenacity stack, unmodified, exactly as find_v4_pool() calls it. If THIS
hangs while probe_rhc_rpc.py's bare `requests.post` did not, the bug is
proven to be in this codebase's http.py/rpc_pool.py layer, not the network
or the RPC provider.

Run this directly (from the gem-alert-s1c_6 folder):
    python probe_rhc_rpc_call.py

Read-only. No wallet, no keys, no spending.
"""
import sys
import time
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor.rpc_pool import rpc_call  # noqa: E402

POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
INITIALIZE_TOPIC0 = "0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438"

print("=" * 70)
print("REAL CODE PATH PROBE -- same rpc_call() find_v4_pool() uses")
print("=" * 70)

print("\n[1] rpc_call('robinhood_chain', 'eth_blockNumber', [])...")
t0 = time.time()
tip_result = rpc_call("robinhood_chain", "eth_blockNumber", [])
print(f"    elapsed={time.time()-t0:.2f}s  ok={tip_result.get('ok')}")
if not tip_result.get("ok"):
    print(f"    FAILED: {tip_result}")
    sys.exit(1)
tip = int(tip_result["result"], 16)
print(f"    tip block = {tip}")

from_block = max(0, tip - 5000)
print(f"\n[2] rpc_call('robinhood_chain', 'eth_getLogs', ...) over {from_block}..{tip}...")
t0 = time.time()
logs_result = rpc_call("robinhood_chain", "eth_getLogs", [{
    "address": POOL_MANAGER,
    "topics": [INITIALIZE_TOPIC0],
    "fromBlock": hex(from_block),
    "toBlock": hex(tip),
}])
elapsed = time.time() - t0
print(f"    elapsed={elapsed:.2f}s  ok={logs_result.get('ok')}")
if logs_result.get("ok"):
    print(f"    OK -- {len(logs_result.get('result') or [])} Initialize event(s) found")
else:
    print(f"    FAILED: {logs_result.get('reason')}")

print("\n" + "=" * 70)
print(f"If step 2 took more than a few seconds here, while probe_rhc_rpc.py's")
print(f"bare requests.post call was fast, the bug is confirmed to be inside")
print(f"this codebase's own http.py/rpc_pool.py wrapper layer.")
print("=" * 70)
