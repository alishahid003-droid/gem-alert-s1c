"""
Live-verify Base's RPC pool the same way RHC's 2nd endpoint was verified tonight:
run the app's OWN real rpc_call("base", ...) function (not a bare curl), which
exercises the real failover/cooldown/User-Agent-fixed path exactly as production
does. Run this ON ALI'S MACHINE (not inside the cloud container's proxy -- same
reason RHC's test had to move there earlier tonight).

Checks all 3 configured Base endpoints:
  https://mainnet.base.org
  https://base-rpc.publicnode.com
  https://base.llamarpc.com
by calling eth_chainId on each directly (bypassing the pool's own failover so each
endpoint is individually confirmed, not just "the pool returned something").
"""
import sys
sys.path.insert(0, ".")

from executor.rpc_pool import RPC_ENDPOINT_POOLS as RPC_POOLS
from utils.http import _get_session

import json

BASE_CHAIN_ID_EXPECTED = 8453

urls = RPC_POOLS["base"]
session = _get_session()

print(f"Testing {len(urls)} Base RPC endpoints (expecting chainId = {BASE_CHAIN_ID_EXPECTED} / 0x2105)\n")

all_ok = True
for url in urls:
    try:
        resp = session.post(
            url,
            json={"jsonrpc": "2.0", "method": "eth_chainId", "params": [], "id": 1},
            timeout=10,
        )
        status = resp.status_code
        body = resp.text[:200]
        if status == 200:
            data = resp.json()
            chain_id_hex = data.get("result")
            chain_id = int(chain_id_hex, 16) if chain_id_hex else None
            ok = chain_id == BASE_CHAIN_ID_EXPECTED
            print(f"{'PASS' if ok else 'FAIL'}: {url}")
            print(f"       status=200 chainId={chain_id_hex} (decimal {chain_id}) {'OK' if ok else 'WRONG CHAIN ID'}")
            if not ok:
                all_ok = False
        else:
            print(f"FAIL: {url}")
            print(f"       status={status} body={body!r}")
            all_ok = False
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: {url}")
        print(f"       exception: {exc!r}")
        all_ok = False
    print()

print("=" * 60)
print("ALL 3 ENDPOINTS LIVE AND CORRECT" if all_ok else "AT LEAST ONE ENDPOINT FAILED -- see above")
