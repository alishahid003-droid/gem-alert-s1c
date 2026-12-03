"""
Adds a real, live-tested second RHC RPC endpoint to the failover pool,
closing task #121 (RPC failover for RHC). Both endpoints confirmed live,
14 Nov 2026, on Ali's own machine, via the app's real rpc_call()/post_json
path (after the User-Agent fix): both return 0x1237 (chainId 4663).

Nodeflare's own docs state a 1 request/10 seconds per-IP limit on their
free public endpoint -- noted here so it's used as a genuine fallback
(when the primary is cooling down/failing), not the primary endpoint,
which would get rate-limited immediately under real polling frequency.
"""
import ast
import sys

PATH = "executor/rpc_pool.py"

with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

OLD = (
    '    "robinhood_chain": [\n'
    '        "https://rpc.mainnet.chain.robinhood.com",  # CONFIRMED healthy, Ali, Sept 23 2026 (round 4); official but rate-limited per Robinhood\'s own docs -- only 1 candidate exists\n'
    '    ],\n'
)
NEW = (
    '    "robinhood_chain": [\n'
    '        "https://rpc.mainnet.chain.robinhood.com",  # CONFIRMED healthy, Ali, Sept 23 2026 (round 4), RE-CONFIRMED\n'
    '                                                     # 14 Nov 2026 after the User-Agent fix (see utils/http.py) --\n'
    '                                                     # official, primary endpoint.\n'
    '        "https://rpc.nodeflare.app/robinhood/public",  # ADDED 14 Nov 2026 (Ali, real incident): real second\n'
    '                                                        # candidate, free, no signup, CONFIRMED live via the app\'s\n'
    '                                                        # own rpc_call() on Ali\'s machine (chainId 0x1237 returned\n'
    '                                                        # correctly). Nodeflare\'s own docs state a 1 request/10s\n'
    '                                                        # per-IP limit -- kept SECOND in this list (fallback only,\n'
    '                                                        # used when the primary is cooling down/failing) rather\n'
    '                                                        # than primary, since that limit would get hit immediately\n'
    '                                                        # under real polling frequency if used as the main endpoint.\n'
    '    ],\n'
)
if OLD not in src:
    print("FATAL: anchor not found verbatim -- aborting, no changes written.")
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

print("OK: second RHC endpoint added to failover pool. Syntax verified.")
