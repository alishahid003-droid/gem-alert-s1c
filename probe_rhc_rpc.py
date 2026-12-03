"""
Standalone, isolated diagnostic -- NOT part of the real bot, touches no state,
no money, no imports from this codebase's own http.py/rpc_pool.py (so we can
rule those out entirely as the cause). Makes exactly ONE real eth_getLogs
call directly against the Robinhood Chain RPC endpoint with raw `requests`
and a hard, explicit timeout, and prints exactly how long it actually took
and what happened. Run this directly:

    python probe_rhc_rpc.py

Safe to run anytime -- read-only RPC call, no wallet, no keys, no spending.
"""
import time
import requests

RPC_URL = "https://rpc.mainnet.chain.robinhood.com"
POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
INITIALIZE_TOPIC0 = "0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438"

print("=" * 70)
print("RHC RPC ISOLATED PROBE -- single eth_getLogs call, hard 20s timeout")
print("=" * 70)

# Step 1: get chain tip (cheap, fast call) so we have a real block range.
print("\n[1] Fetching current chain tip (eth_blockNumber)...")
t0 = time.time()
try:
    resp = requests.post(
        RPC_URL,
        json={"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
        headers={"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                 "AppleWebKit/537.36 (KHTML, like Gecko) "
                                 "Chrome/131.0.0.0 Safari/537.36")},
        timeout=(10, 10),
    )
    elapsed = time.time() - t0
    print(f"    status={resp.status_code}  elapsed={elapsed:.2f}s")
    tip = int(resp.json()["result"], 16)
    print(f"    tip block = {tip}")
except Exception as e:
    elapsed = time.time() - t0
    print(f"    FAILED after {elapsed:.2f}s: {type(e).__name__}: {e}")
    raise SystemExit(1)

# Step 2: the actual eth_getLogs call, same shape as find_v4_pool uses,
# scanning the most recent 5000-block chunk (chunk 1 -- the fast-path case).
from_block = max(0, tip - 5000)
print(f"\n[2] eth_getLogs over blocks {from_block}..{tip} (5000-block chunk, same as find_v4_pool chunk 1)...")
t0 = time.time()
try:
    resp = requests.post(
        RPC_URL,
        json={
            "jsonrpc": "2.0", "id": 2, "method": "eth_getLogs",
            "params": [{
                "address": POOL_MANAGER,
                "topics": [INITIALIZE_TOPIC0],
                "fromBlock": hex(from_block),
                "toBlock": hex(tip),
            }],
        },
        headers={"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                 "AppleWebKit/537.36 (KHTML, like Gecko) "
                                 "Chrome/131.0.0.0 Safari/537.36")},
        timeout=(10, 20),  # (connect, read) -- hard cap, 20s max
    )
    elapsed = time.time() - t0
    print(f"    status={resp.status_code}  elapsed={elapsed:.2f}s")
    body = resp.json()
    if "error" in body:
        print(f"    RPC ERROR: {body['error']}")
    else:
        n = len(body.get("result") or [])
        print(f"    OK -- {n} Initialize event(s) found in this chunk")
except requests.exceptions.ReadTimeout:
    elapsed = time.time() - t0
    print(f"    READ TIMEOUT after {elapsed:.2f}s -- the RPC server accepted the "
          f"connection but never sent a usable response within the timeout. "
          f"THIS IS THE BUG: if this happens even on a single near-tip chunk, "
          f"the RPC endpoint itself is unreliable regardless of chunk count.")
except Exception as e:
    elapsed = time.time() - t0
    print(f"    FAILED after {elapsed:.2f}s: {type(e).__name__}: {e}")

print("\n" + "=" * 70)
print("If step 2 took more than ~2-3 seconds, that is the real problem --")
print("the RPC endpoint itself is slow/unreliable on eth_getLogs specifically,")
print("independent of any retry logic, chunk count, or pacing in the bot's own code.")
print("=" * 70)
