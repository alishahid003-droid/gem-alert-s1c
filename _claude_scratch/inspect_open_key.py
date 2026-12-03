from dotenv import load_dotenv
load_dotenv()
import json
import executor.paper_ledger as pl
import state

print("OPEN_KEY =", pl.OPEN_KEY)
data = state.get_value(pl.OPEN_KEY) or {}
print("total entries in OPEN_KEY store:", len(data))
print()

compound_entries = {k: v for k, v in data.items() if v.get("module") == "compound" or (v.get("module") is None)}
print(f"entries with module == 'compound': {sum(1 for v in data.values() if v.get('module') == 'compound')}")
print()

# print a couple of raw compound entries in full
count = 0
for k, v in data.items():
    if v.get("module") == "compound":
        print("key:", k)
        print(json.dumps(v, default=str)[:1500])
        print("---")
        count += 1
        if count >= 4:
            break
