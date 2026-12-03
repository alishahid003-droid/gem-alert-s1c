"""
Tests whether the 403 Forbidden responses from both RHC RPC endpoints are
caused by a User-Agent-based bot/WAF filter -- curl's default UA got a
clean response moments earlier from the SAME existing endpoint that
Python's urllib (default UA "Python-urllib/3.x") just got 403 from.
"""
import json
import urllib.request

URL = "https://rpc.mainnet.chain.robinhood.com"
PAYLOAD = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []}).encode()

def test(label, headers):
    try:
        req = urllib.request.Request(URL, data=PAYLOAD, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            print(f"{label}: HTTP {resp.status} -> {resp.read().decode()[:200]}")
    except Exception as e:
        print(f"{label}: FAILED -> {type(e).__name__}: {e}")

print("=== default urllib User-Agent (Python-urllib/x.x) ===")
test("default UA", {"Content-Type": "application/json"})

print()
print("=== spoofed curl-like User-Agent ===")
test("curl-like UA", {"Content-Type": "application/json", "User-Agent": "curl/7.81.0"})

print()
print("=== spoofed browser User-Agent ===")
test("browser UA", {"Content-Type": "application/json",
                     "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})
