"""
Third probe -- isolates WHERE the extra ~13-14s comes from: DNS resolution,
IPv4 vs IPv6 connection attempts, or the shared requests.Session object
itself (vs. a fresh one-off call). Read-only, no money, no wallet.

Run: python probe_dns_and_session.py
"""
import socket
import time
import requests

HOST = "rpc.mainnet.chain.robinhood.com"
URL = "https://rpc.mainnet.chain.robinhood.com"
PAYLOAD = {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []}
UA = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")}

print("=" * 70)
print("DNS + SESSION PROBE")
print("=" * 70)

print(f"\n[1] Raw DNS resolution for {HOST}...")
t0 = time.time()
try:
    infos = socket.getaddrinfo(HOST, 443)
    elapsed = time.time() - t0
    addrs = sorted(set(i[4][0] for i in infos))
    print(f"    elapsed={elapsed:.2f}s -- resolved to: {addrs}")
except Exception as e:
    print(f"    FAILED after {time.time()-t0:.2f}s: {e}")

print(f"\n[2] Bare one-off requests.post (fresh connection, no Session)...")
for i in range(3):
    t0 = time.time()
    try:
        r = requests.post(URL, json=PAYLOAD, headers=UA, timeout=(10, 10))
        print(f"    call {i+1}: elapsed={time.time()-t0:.2f}s  status={r.status_code}")
    except Exception as e:
        print(f"    call {i+1}: FAILED after {time.time()-t0:.2f}s: {e}")

print(f"\n[3] Shared requests.Session (mimics this codebase's _get_session())...")
sess = requests.Session()
sess.headers.update(UA)
for i in range(3):
    t0 = time.time()
    try:
        r = sess.request("POST", URL, json=PAYLOAD, timeout=(10, 10))
        print(f"    call {i+1}: elapsed={time.time()-t0:.2f}s  status={r.status_code}")
    except Exception as e:
        print(f"    call {i+1}: FAILED after {time.time()-t0:.2f}s: {e}")

print("\n" + "=" * 70)
print("Compare: if [3]'s calls (especially call 1) are consistently ~10-15s")
print("slower than [2]'s, the Session object's connection handling itself is")
print("the problem (likely IPv6/IPv4 happy-eyeballs behavior differing from")
print("a bare one-off call). If [2] is ALSO slow on repeat calls, it's not")
print("Session-specific -- something about this host/network path itself.")
print("=" * 70)
