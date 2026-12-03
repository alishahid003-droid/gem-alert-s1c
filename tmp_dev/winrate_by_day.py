import json, datetime, collections

closes_paths = ["logs/shadow_compound_sim.jsonl", "logs/shadow_compound_sim_v2_PRECAP_ARCHIVE_2026-12-03.jsonl"]

by_day = collections.defaultdict(lambda: {"wins":0,"losses":0,"pnl":0.0})
for cp in closes_paths:
    try:
        f = open(cp, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        continue
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("event") != "close":
            continue
        ts = d.get("ts") or d.get("timestamp") or d.get("time")
        if ts is None:
            continue
        try:
            if isinstance(ts, (int, float)):
                day = datetime.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d")
            else:
                day = str(ts)[:10]
        except Exception:
            continue
        pnl = d.get("pnl_usd") or 0
        if pnl > 0:
            by_day[day]["wins"] += 1
        else:
            by_day[day]["losses"] += 1
        by_day[day]["pnl"] += pnl
    f.close()

for day in sorted(by_day.keys()):
    v = by_day[day]
    total = v["wins"] + v["losses"]
    wr = 100*v["wins"]/total if total else 0
    print(f"{day}: trades={total:3d} wins={v['wins']:3d} losses={v['losses']:3d} win_rate={wr:5.1f}% pnl={v['pnl']:+.2f}")
