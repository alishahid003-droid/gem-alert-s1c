"""
2 Dec 2026 -- read-only check: do BSC's and Base's real RPC endpoints
support JSON-RPC batch requests (a JSON ARRAY of request objects in one
HTTP call, instead of N separate calls)? Same methodology as
probe_rpc_batching.py, which already confirmed this for robinhood_chain
(1.53s separate vs 0.25s batched -- ~6x faster, now safely wired into
swap_executor.py via _fetch_nonce_and_gas_price()).

This probe tests the FIRST (default/primary) endpoint in each chain's pool
-- bsc-dataseed.binance.org for BSC, mainnet.base.org for Base -- since
that's the one almost every call actually hits under normal operation
(the others only get used on failover). If Ali's run shows batching is
NOT supported, or not clearly faster, the correct and safe conclusion is
simply: leave BSC/Base on sequential rpc_call()s exactly as they are
today. Nothing about buy/sell logic, position sizing, or exit rules is
touched by this script -- it only ever calls eth_blockNumber and
eth_gasPrice, both pure reads.

Zero money risk. Run from the gem-alert-s1c_6 folder:
    python probe_rpc_batching_bsc_base.py
"""
import sys
import time

sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from utils.http import post_json

UA = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")}

CHAINS = {
    "bsc": "https://bsc-dataseed.binance.org",
    "base": "https://mainnet.base.org",
}


def probe(chain_name: str, url: str) -> None:
    print("=" * 70)
    print(f"RPC BATCH-REQUEST SUPPORT PROBE -- {chain_name} ({url})")
    print("=" * 70)

    print("\n[1] Baseline: two SEPARATE calls, timed...")
    t0 = time.time()
    r1 = post_json(url, json={"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
                    headers=UA, timeout=10)
    r2 = post_json(url, json={"jsonrpc": "2.0", "id": 2, "method": "eth_gasPrice", "params": []},
                    headers=UA, timeout=10)
    separate_elapsed = time.time() - t0
    print(f"    two separate calls: {separate_elapsed:.2f}s total")
    print(f"    r1 ok={r1.get('ok')} r2 ok={r2.get('ok')}")

    print("\n[2] ONE batched call (JSON array of both requests)...")
    batch_payload = [
        {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
        {"jsonrpc": "2.0", "id": 2, "method": "eth_gasPrice", "params": []},
    ]
    t0 = time.time()
    batch_result = post_json(url, json=batch_payload, headers=UA, timeout=10)
    batch_elapsed = time.time() - t0
    print(f"    batched call: {batch_elapsed:.2f}s total")
    print(f"    status_code={batch_result.get('status_code')}")
    print(f"    json response: {batch_result.get('json')}")
    if batch_result.get("json") is None:
        print(f"    raw text: {batch_result.get('text')}")

    print("\n" + "-" * 70)
    print(f"VERDICT for {chain_name}")
    print("-" * 70)
    body = batch_result.get("json")
    if isinstance(body, list) and len(body) == 2:
        print(f"BATCHING SUPPORTED on {chain_name} -- got back a 2-element array as expected.")
        print(f"Separate calls took {separate_elapsed:.2f}s, one batched call took {batch_elapsed:.2f}s.")
        if batch_elapsed < separate_elapsed:
            print(f"Batching is genuinely faster on {chain_name} -- a real, safe candidate to wire in")
            print("the SAME mock-safe way robinhood_chain already uses.")
        else:
            print(f"Batching is supported on {chain_name} but not obviously faster in this one sample --")
            print("would need a few more real samples before trusting this as a real win.")
    else:
        print(f"BATCHING NOT SUPPORTED on {chain_name} (or not in the expected shape) -- do NOT wire")
        print(f"batching in for {chain_name}. It stays on the existing sequential rpc_call()s, exactly")
        print("as it is today -- nothing changes.")
    print("=" * 70 + "\n")


for name, url in CHAINS.items():
    try:
        probe(name, url)
    except Exception as e:
        print(f"PROBE FAILED for {name} ({url}): {type(e).__name__}: {e}")
        print(f"VERDICT for {name}: cannot confirm batching support -- leave on sequential calls.\n")
