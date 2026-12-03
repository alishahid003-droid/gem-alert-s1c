"""Updates Base's RPC pool based on Ali's real, live test result (14 Nov 2026):
mainnet.base.org and base-rpc.publicnode.com both PASS (200, correct chainId
0x2105/8453). base.llamarpc.com FAILS -- HTTP 525 (Cloudflare SSL handshake
failure) returning an HTML error page, not JSON. That is NOT a rate limit or
a transient blip -- 525 means the edge couldn't even establish TLS to the
origin, so it is removed from the pool rather than kept as a dead fallback
that would silently do nothing if ever reached."""
import ast
import sys

PATH = "executor/rpc_pool.py"
with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

OLD = '''    "base": [
        "https://mainnet.base.org",            # Base's own official public RPC (Coinbase/OP Stack) -- no signup
        "https://base-rpc.publicnode.com",      # Allnodes -- same free public-RPC provider already confirmed healthy for Solana/BSC above
        "https://base.llamarpc.com",            # LlamaNodes public endpoint, no signup
    ],  # added 3 Nov 2026 (Ali): Base chain execution. UNLIKE the 3 pools above, these have
        # NOT yet been live-tested from Ali's machine -- same honest flag as everything else
        # untested in this build. Run a real test call against each before trusting this pool
        # under load, same as Solana/BSC/RHC's rounds above.'''

NEW = '''    "base": [
        "https://mainnet.base.org",            # Base's own official public RPC (Coinbase/OP Stack) -- no signup.
                                                 # LIVE-VERIFIED 14 Nov 2026 (Ali): real eth_chainId call, 200, correct 0x2105.
        "https://base-rpc.publicnode.com",      # Allnodes -- same free public-RPC provider already confirmed healthy for Solana/BSC.
                                                 # LIVE-VERIFIED 14 Nov 2026 (Ali): real eth_chainId call, 200, correct 0x2105.
    ],  # REMOVED 14 Nov 2026 (Ali, real test): base.llamarpc.com dropped -- live test returned
        # HTTP 525 (Cloudflare SSL handshake failure to the origin, HTML error body not JSON),
        # not a rate limit or transient blip. A dead endpoint left in the pool is worse than no
        # endpoint: it looks like real failover coverage but silently does nothing if ever reached.
        # Both remaining endpoints are now real, live-confirmed failover, same bar as Solana/BSC/RHC.'''

if OLD not in src:
    print("FATAL: Base pool block not found verbatim -- aborting, no changes written.")
    sys.exit(1)
src = src.replace(OLD, NEW, 1)

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)

with open(PATH, "r", encoding="utf-8") as f:
    final_src = f.read()
try:
    ast.parse(final_src)
except SyntaxError as exc:
    print(f"FATAL: patched file has a syntax error: {exc}")
    sys.exit(1)

print("OK: Base pool updated to 2 live-verified endpoints, llamarpc.com removed. Syntax verified.")
