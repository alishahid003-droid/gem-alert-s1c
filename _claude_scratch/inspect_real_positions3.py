from dotenv import load_dotenv
load_dotenv()
import json
import state
from collections import Counter

index = state.get_value("exec_position_index") or []
print("total index entries:", len(index))

chains = Counter()
records = []
for key in index:
    rec = state.get_value(key)
    if rec is None:
        continue
    parts = key.split(":")
    chain = parts[1] if len(parts) > 1 else "?"
    chains[chain] += 1
    records.append((key, rec))

print("by chain:", dict(chains))
print()
print("=== base + robinhood_chain real position records ===")
for key, rec in records:
    if "base" in key or "robinhood_chain" in key:
        print(key)
        print(json.dumps(rec, default=str)[:1200])
        print("---")
