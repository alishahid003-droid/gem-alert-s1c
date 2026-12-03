import sys, json
sys.path.insert(0, ".")
import executor.paper_ledger as pl

closed = pl._closed_raw()
print("total paper closed (all-time, all modules):", len(closed))

by_module = {}
for c in closed:
    # paper ledger keys are like "stage1:solana:MINT" or "early_core2:solana:MINT" etc
    key = c.get("key") or c.get("module") or c.get("exit_profile") or "?"
    by_module.setdefault(key, {"n": 0, "wins": 0, "pnl": 0.0})
    d = by_module[key]
    d["n"] += 1
    pnl = c.get("pnl_usd", 0.0) or 0.0
    d["pnl"] += pnl
    if pnl > 0:
        d["wins"] += 1

for k, d in sorted(by_module.items(), key=lambda kv: -kv[1]["n"])[:20]:
    wr = (d["wins"]/d["n"]*100) if d["n"] else 0
    print(f"  {k}: n={d['n']} win_rate={wr:.1f}% pnl=${d['pnl']:.2f}")
