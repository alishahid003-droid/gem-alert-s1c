from dotenv import load_dotenv
load_dotenv()
import json
import state

s = state.get_value("exec_position_index") or []
print("exec_position_index total entries:", len(s))
print()
from collections import Counter
chains = Counter(e.get("chain") for e in s if isinstance(e, dict))
print("by chain:", dict(chains))
print()
print("=== base and robinhood_chain entries (real on-chain tracked) ===")
for e in s:
    if isinstance(e, dict) and e.get("chain") in ("base", "robinhood_chain"):
        print(json.dumps(e, default=str)[:500])
        print("---")
