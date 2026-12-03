"""
Read-only check: does robinhood_chain's real RPC endpoint support JSON-RPC
batch requests (a JSON ARRAY of request objects in one HTTP call, instead
of N separate calls)? If yes, this is a safe, narrow speed win: several
independent reads (nonce + gas price, or balance + decimals) could become
ONE round-trip instead of two, with zero change to what's actually asked
for or how the results are used.

Zero money risk -- reads only (eth_blockNumber, eth_gasPrice).
Run from the gem-alert-s1c_6 folder:
    python probe_rpc_batching.py
"""
import sys
import time
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from utils.http import post_json

print("=" * 70)
print("RPC BATCH-REQUEST SUPPORT PROBE -- robinhood_chain")
print("=" * 70)

UA = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")}
URL = "https://rpc.mainnet.chain.robinhood.com"

print("\n[1] Baseline: two SEPARATE calls, timed...")
t0 = time.time()
r1 = post_json(URL, json={"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []}, headers=UA, timeout=10)
r2 = post_json(URL, json={"jsonrpc": "2.0", "id": 2, "method": "eth_gasPrice", "params": []}, headers=UA, timeout=10)
separate_elapsed = time.time() - t0
print(f"    two separate calls: {separate_elapsed:.2f}s total")
print(f"    r1 ok={r1.get('ok')} r2 ok={r2.get('ok')}")

print("\n[2] ONE batched call (JSON array of both requests)...")
batch_payload = [
    {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
    {"jsonrpc": "2.0", "id": 2, "method": "eth_gasPrice", "params": []},
]
t0 = time.time()
batch_result = post_json(URL, json=batch_payload, headers=UA, timeout=10)
batch_elapsed = time.time() - t0
print(f"    batched call: {batch_elapsed:.2f}s total")
print(f"    status_code={batch_result.get('status_code')}")
print(f"    json response: {batch_result.get('json')}")
if batch_result.get("json") is None:
    print(f"    raw text: {batch_result.get('text')}")

print("\n" + "=" * 70)
print("VERDICT")
print("=" * 70)
body = batch_result.get("json")
if isinstance(body, list) and len(body) == 2:
    print(f"BATCHING SUPPORTED -- got back a 2-element array as expected.")
    print(f"Separate calls took {separate_elapsed:.2f}s, one batched call took {batch_elapsed:.2f}s.")
    if batch_elapsed < separate_elapsed:
        print("Batching is genuinely faster here -- a real, safe candidate to use for")
        print("independent reads (e.g. nonce + gas price) in the buy/sell path.")
    else:
        print("Batching is supported but not obviously faster in this one sample --")
        print("would need a few more real samples before trusting this as a real win.")
else:
    print("BATCHING NOT SUPPORTED (or not in the expected shape) -- this endpoint either")
    print("rejected the array payload, returned an error, or returned something that")
    print("isn't a clean 2-element array. Do NOT build batching against this endpoint --")
    print("stick with separate calls, or run them concurrently in parallel threads")
    print("instead (a different, still-safe speed option that doesn't depend on the")
    print("endpoint supporting batch requests at all).")
print("=" * 70)
