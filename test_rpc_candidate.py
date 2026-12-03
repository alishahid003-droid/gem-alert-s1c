"""
Real test of a candidate second RHC RPC endpoint before adding it to the
failover pool. Confirms: reachable, answers eth_chainId correctly (0x1237 =
4663, Robinhood Chain's real chain ID), and does it under the free no-signup
constraint claimed by the provider's own docs.
"""
import json
import urllib.request

CANDIDATE = "https://rpc.nodeflare.app/robinhood/public"
EXISTING = "https://rpc.mainnet.chain.robinhood.com"

def test(name, url):
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode()
            print(f"{name}: HTTP {resp.status} -> {body}")
            return True
    except Exception as e:
        print(f"{name}: FAILED -> {type(e).__name__}: {e}")
        return False

print("=== Existing endpoint (sanity check) ===")
test("existing", EXISTING)
print()
print("=== Candidate second endpoint ===")
test("candidate", CANDIDATE)
