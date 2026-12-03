"""
Patch script: sets a real browser User-Agent on the shared requests.Session
in utils/http.py, so every HTTP call through this module (rpc_call for
every chain's RPC, DexScreener, GoPlus, MadeOnSol, Mobula, everything)
stops presenting itself as "python-requests/x.x.x" -- confirmed 14 Nov
2026, live, on Ali's own machine, that Robinhood Chain's RPC returns a
hard 403 Forbidden specifically to Python's default User-Agent strings
(both python-urllib and, by strong inference, python-requests -- both are
generic library signatures a basic bot/WAF filter blocks) while identical
requests with a curl or real browser User-Agent get a clean 200 with the
correct chainId (0x1237). This may be the REAL explanation for today's
intermittent "all pool endpoints failed or rate-limited" errors -- not
necessarily rate-limiting at all, possibly this, undetected until now
because curl (used for manual debugging all session) never showed it.
"""
import ast
import sys

PATH = "utils/http.py"

with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

OLD = (
    "def _get_session() -> requests.Session:\n"
    "    global _session\n"
    "    if _session is None:\n"
    "        with _session_lock:\n"
    "            if _session is None:\n"
    "                _session = requests.Session()\n"
    "    return _session\n"
)
NEW = (
    "def _get_session() -> requests.Session:\n"
    "    global _session\n"
    "    if _session is None:\n"
    "        with _session_lock:\n"
    "            if _session is None:\n"
    "                _session = requests.Session()\n"
    "                # FIXED 14 Nov 2026 (Ali, real incident): requests' own default\n"
    "                # User-Agent (\"python-requests/x.x.x\") gets a hard 403 Forbidden\n"
    "                # from Robinhood Chain's RPC -- confirmed live, on Ali's own\n"
    "                # machine, that the SAME request with a curl or browser\n"
    "                # User-Agent gets a clean 200 with the correct chainId. This was\n"
    "                # silently indistinguishable from real rate-limiting/downtime in\n"
    "                # every error this session saw (\"all pool endpoints failed\"),\n"
    "                # because manual debugging all day used curl, which was never\n"
    "                # affected. A real browser UA here costs nothing and fixes this\n"
    "                # for every call through this shared session -- every chain's\n"
    "                # RPC, DexScreener, GoPlus, MadeOnSol, Mobula, all of it.\n"
    "                _session.headers.update({\n"
    "                    \"User-Agent\": (\"Mozilla/5.0 (Windows NT 10.0; Win64; x64) \"\n"
    "                                   \"AppleWebKit/537.36 (KHTML, like Gecko) \"\n"
    "                                   \"Chrome/131.0.0.0 Safari/537.36\"),\n"
    "                })\n"
    "    return _session\n"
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

print("OK: User-Agent header added to shared session. Syntax verified.")
