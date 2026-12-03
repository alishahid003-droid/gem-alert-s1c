import sys, time, json
sys.path.insert(0, ".")
import state

now = time.time()
index = state.get_value("exec_position_index") or []
records = state.get_values(index)
all_real = list(records.values())
print("TOTAL records in index:", len(all_real))

def stage_name(p):
    stages = p.get("stages", {})
    return list(stages.keys())[0] if stages else "?"

by_stage = {}
for p in all_real:
    s = stage_name(p)
    by_stage.setdefault(s, []).append(p)

for s, plist in sorted(by_stage.items(), key=lambda kv: -len(kv[1])):
    closed = [p for p in plist if p.get("status") == "closed"]
    open_ = [p for p in plist if p.get("status") == "open"]
    wins = [p for p in closed if (p.get("pnl_usd") or 0) > 0]
    pnl = sum((p.get("pnl_usd") or 0) for p in closed)
    print(f"\n=== stage='{s}' === total={len(plist)} closed={len(closed)} open={len(open_)}")
    if closed:
        print(f"  win_rate: {len(wins)}/{len(closed)} = {len(wins)/len(closed)*100:.1f}%  total_pnl=${pnl:.2f}")
    ts_list = sorted([p.get("opened_ts") for p in plist if p.get("opened_ts")])
    if len(ts_list) >= 2:
        span_h = (ts_list[-1]-ts_list[0])/3600
        print(f"  span: {span_h:.2f}h  first={time.strftime('%m-%d %H:%M',time.gmtime(ts_list[0]))}  last={time.strftime('%m-%d %H:%M',time.gmtime(ts_list[-1]))}")
        if span_h > 0:
            print(f"  implied trades/day: {len(ts_list)/(span_h/24):.1f}")
