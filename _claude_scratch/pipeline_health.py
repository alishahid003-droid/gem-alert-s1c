import sys, time, json
sys.path.insert(0, ".")
import executor.position_state as ps
import state

now = time.time()

# 1. Real trade cadence -- how many real BUY attempts (not just closed) happened, and when
index = state.get_value("exec_position_index") or []
records = state.get_values(index)
all_real = list(records.values())
print("=== ALL real position records (open+closed) ===")
print("total:", len(all_real))

opened_ts = sorted([p.get("opened_ts") for p in all_real if p.get("opened_ts")])
if opened_ts:
    first = opened_ts[0]
    last = opened_ts[-1]
    span_hrs = (last - first) / 3600.0
    print(f"first real entry: {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(first))}")
    print(f"last real entry:  {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(last))}")
    print(f"span: {span_hrs:.2f} hours")
    print(f"real entries/day implied: {len(opened_ts) / max(span_hrs/24, 0.001):.2f}")

print()
print("=== breakdown by stage key and manual-vs-auto ===")
for p in all_real:
    stages = p.get("stages", {})
    stage_names = list(stages.keys())
    is_manual = any("manual" in s for s in stage_names)
    print(f"  chain={p.get('chain'):16s} status={p.get('status'):8s} stages={stage_names} manual={is_manual} opened={time.strftime('%m-%d %H:%M', time.gmtime(p.get('opened_ts', 0)))}")
