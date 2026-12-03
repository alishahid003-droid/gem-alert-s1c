from dotenv import load_dotenv
load_dotenv()
import json
import executor.position_state as position_state

opens = position_state.list_open_positions()
closed = position_state.list_closed_positions(limit=50)
print("open:", len(opens), "closed:", len(closed))
print()
print("=== stage keys present across all records ===")
all_stages = set()
for p in opens + closed:
    for s in (p.get("stages") or {}).keys():
        all_stages.add(s)
print(sorted(all_stages))
