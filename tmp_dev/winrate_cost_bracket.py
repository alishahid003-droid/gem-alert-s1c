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
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        chain = d.get("chain"); addr = d.get("token") or d.get("addr")
        if not chain or not addr:
            continue
        key = (chain, addr.lower())
        if d.get("event") == "open":
            opens_by_key[key] = d
        elif d.get("event") == "close":
            closes.append((key, d))
    f.close()

by_day_bracket = collections.defaultdict(lambda: {"thin":{"w":0,"l":0}, "normal":{"w":0,"l":0}})
for key, d in closes:
    ts = d.get("ts") or d.get("timestamp")
    if ts is None:
        continue
    day = datetime.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d")
    op = opens_by_key.get(key)
    cost_pct = op.get("cost_pct") if op else None
    bracket = "thin" if (cost_pct is not None and cost_pct >= 0.15) else "normal"
    win = (d.get("pnl_usd") or 0) > 0
    by_day_bracket[day][bracket]["w" if win else "l"] += 1

print(f"{'day':12s} {'thin_n':>7s} {'thin_wr':>8s} {'normal_n':>9s} {'normal_wr':>10s}")
for day in sorted(by_day_bracket.keys()):
    v = by_day_bracket[day]
    tn = v["thin"]["w"]+v["thin"]["l"]
    nn = v["normal"]["w"]+v["normal"]["l"]
    twr = 100*v["thin"]["w"]/tn if tn else float('nan')
    nwr = 100*v["normal"]["w"]/nn if nn else float('nan')
    print(f"{day:12s} {tn:7d} {twr:7.1f}% {nn:9d} {nwr:9.1f}%")
