import sys, json, time
sys.path.insert(0, ".")
import state
import executor.position_state as ps
import executor.paper_ledger as pl

now = time.time()

def summarize_real():
    closed = ps.list_closed_positions() if hasattr(ps, "list_closed_positions") else []
    open_pos = ps.list_open_positions() if hasattr(ps, "list_open_positions") else []
    by_module = {}
    for c in closed:
        stage = c.get("stage") or c.get("module") or "?"
        by_module.setdefault(stage, {"n": 0, "wins": 0, "pnl": 0.0, "exec_times": []})
        d = by_module[stage]
        d["n"] += 1
        pnl = c.get("pnl_usd", 0.0) or 0.0
        d["pnl"] += pnl
        if pnl > 0:
            d["wins"] += 1
        et = c.get("elapsed_seconds") or c.get("exec_elapsed_seconds")
        if et:
            d["exec_times"].append(et)
    return closed, open_pos, by_module

closed, open_pos, by_module = summarize_real()
print("=== REAL (live) closed positions ===")
print("total closed:", len(closed))
print("total open:", len(open_pos))
for stage, d in sorted(by_module.items()):
    wr = (d["wins"] / d["n"] * 100) if d["n"] else 0
    avg_et = (sum(d["exec_times"]) / len(d["exec_times"])) if d["exec_times"] else None
    print(f"  {stage}: n={d['n']} win_rate={wr:.1f}% pnl=${d['pnl']:.2f} avg_exec_time={avg_et}")

print()
print("=== sample of most recent 5 real closed trades (raw) ===")
for c in sorted(closed, key=lambda x: x.get("closed_ts", 0))[-5:]:
    print({k: c.get(k) for k in ("chain","token","stage","pnl_usd","elapsed_seconds","closed_ts","exit_reason","reason")})
