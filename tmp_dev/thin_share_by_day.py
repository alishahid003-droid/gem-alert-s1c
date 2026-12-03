import json, datetime, collections

closes_paths = ["logs/shadow_compound_sim.jsonl", "logs/shadow_compound_sim_v2_PRECAP_ARCHIVE_2026-12-03.jsonl"]
opens_by_key = {}
closes = []
for cp in closes_paths:
    try:
        f = open(cp, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        continue
    for line in f:
        line = line.strip()
        if not line: continue
        try: d = json.loads(line)
        except Exception: continue
        chain = d.get("chain"); addr = d.get("token") or d.get("addr")
        if not chain or not addr: continue
        key = (chain, addr.lower())
        if d.get("event") == "open": opens_by_key[key] = d
        elif d.get("event") == "close": closes.append((key, d))
    f.close()

by_day = collections.defaultdict(lambda: {"thin":0, "total":0, "wins":0})
for key, d in closes:
    ts = d.get("ts") or d.get("timestamp")
    if ts is None: continue
    day = datetime.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d")
    op = opens_by_key.get(key)
    cost_pct = op.get("cost_pct") if op else None
    by_day[day]["total"] += 1
    if cost_pct is not None and cost_pct >= 0.15:
        by_day[day]["thin"] += 1
    if (d.get("pnl_usd") or 0) > 0:
        by_day[day]["wins"] += 1

print(f"{'day':12s} {'total':>6s} {'thin_%':>7s} {'win_rate':>9s}")
for day in sorted(by_day.keys()):
    v = by_day[day]
    thin_pct = 100*v["thin"]/v["total"] if v["total"] else 0
    wr = 100*v["wins"]/v["total"] if v["total"] else 0
    print(f"{day:12s} {v['total']:6d} {thin_pct:6.1f}% {wr:8.1f}%")
