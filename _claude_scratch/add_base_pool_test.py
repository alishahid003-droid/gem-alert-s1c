import sys
PATH = "tests/test_executor_rpc_pool.py"
with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

ANCHOR = '''def test_robinhood_chain_pool_has_real_failover():'''
NEW_TEST = '''def test_base_pool_has_only_live_verified_endpoints():
    # UPDATED 14 Nov 2026 (Ali, real test): Base's pool used to have 3
    # configured-but-never-live-tested endpoints. A real test from Ali's
    # machine (bypassing this environment's own network proxy) found
    # mainnet.base.org and base-rpc.publicnode.com both live and correct
    # (200, chainId 0x2105), but base.llamarpc.com returned HTTP 525 (a
    # Cloudflare SSL handshake failure, HTML error body, not JSON) -- a real
    # dead endpoint, not a rate limit. It was removed rather than left in
    # as a fallback that would silently do nothing if ever reached.
    pool = rpc_pool.RPC_ENDPOINT_POOLS["base"]
    assert len(pool) == 2
    assert "mainnet.base.org" in pool[0]
    assert "base-rpc.publicnode.com" in pool[1]
    assert not any("llamarpc" in url for url in pool)


'''

if NEW_TEST.strip() in src:
    print("already applied, skipping")
    sys.exit(0)
if ANCHOR not in src:
    print("FATAL: anchor not found")
    sys.exit(1)
src = src.replace(ANCHOR, NEW_TEST + ANCHOR, 1)
with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)
print("OK: test added")
