import json, sys

cand_path = "logs/candidate_eval.jsonl"
closes_paths = ["logs/shadow_compound_sim.jsonl", "logs/shadow_compound_sim_v2_PRECAP_ARCHIVE_2026-12-03.jsonl"]

cand_by_key = {}
with open(cand_path, encoding="utf-8", errors="replace") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if "buys5" not in d:
            continue
        chain = d.get("chain")
        addr = d.get("addr") or d.get("token") or d.get("mint")
        if not chain or not addr:
            continue
        key = (chain, addr.lower())
        cand_by_key.setdefault(key, []).append(d)

print(f"candidate_eval rows with trade-pressure fields: {sum(len(v) for v in cand_by_key.values())} across {len(cand_by_key)} unique coins")

matched = []
seen_keys = set()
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
        chain = d.get("chain")
        addr = d.get("token") or d.get("addr")
        if not chain or not addr:
            continue
        key = (chain, addr.lower())
        if key in cand_by_key and key not in seen_keys:
            seen_keys.add(key)
            c = cand_by_key[key][0]
            matched.append({
                "chain": chain, "addr": addr,
                "pnl_usd": d.get("pnl_usd"),
                "win": (d.get("pnl_usd") or 0) > 0,
                "buys5": c.get("buys5"), "sells5": c.get("sells5"),
                "buyers5": c.get("buyers5"), "vol5": c.get("vol5"),
                "chg5": c.get("chg5"), "chg1h": c.get("chg1h"),
                "source_file": cp,
            })
    f.close()

print(f"\nTotal UNIQUE matched trades (closes joined to a trade-pressure eval row): {len(matched)}")
wins = [m for m in matched if m["win"]]
losses = [m for m in matched if not m["win"]]
print(f"wins={len(wins)} losses={len(losses)}")
if matched:
    def avg(lst, k):
        vals = [m[k] for m in lst if m.get(k) is not None]
        return round(sum(vals)/len(vals), 2) if vals else None
    for field in ["buys5","sells5","buyers5","vol5","chg5","chg1h"]:
        print(f"  {field}: wins={avg(wins,field)} losses={avg(losses,field)}")
    total_pnl = sum(m['pnl_usd'] for m in matched if m['pnl_usd'] is not None)
    print(f"\n  total pnl_usd across matched: {total_pnl:.2f}")

import os
os.makedirs("tmp_dev", exist_ok=True)
with open("tmp_dev/nopop_signal_matched.json","w") as f:
    json.dump(matched, f, indent=2)
