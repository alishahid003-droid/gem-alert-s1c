import sys, time, json
sys.path.insert(0, ".")
import executor.position_state as ps

closed = ps.list_closed_positions(limit=1000)
open_pos = ps.list_open_positions()
print("total closed:", len(closed))
print("total open:", len(open_pos))
print()
for c in closed:
    print(json.dumps({k: c.get(k) for k in c.keys() if k not in ("price_trace",)}, default=str, indent=None)[:600])
    print("---")
