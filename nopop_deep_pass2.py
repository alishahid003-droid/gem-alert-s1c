import json, datetime, statistics
from collections import defaultdict, Counter

cand_rows = []
with open("logs/candidate_eval.jsonl", "r", encoding="utf-8", errors="replace") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            cand_rows.append(json.loads(line))
        except Exception:
            continue
cand_by_key = defaultdict(list)
for c in cand_rows:
    cand_by_key[(c.get("chain"), c.get("addr"))].append(c)

shadow_rows = []
with open("logs/shadow_compound_sim.jsonl", "r", encoding="utf-8", errors="replace") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            shadow_rows.append(json.loads(line))
        except Exception:
            continue
opens = [d for d in shadow_rows if d.get("event") == "open"]
closes = [d for d in shadow_rows if d.get("event") == "close"]
opens_by_key = defaultdict(list)
for o in opens:
    opens_by_key[(o.get("chain"), o.get("addr"))].append(o)


def find_candidate_for_open(key, open_ts):
    cands = cand_by_key.get(key)
    if not cands:
        return None
    best = None
    for c in cands:
        if c["ts"] <= open_ts + 5 and (best is None or c["ts"] > best["ts"]):
            best = c
    return best


matched = []
for c in closes:
    key = (c.get("chain"), c.get("addr"))
    os_ = opens_by_key.get(key)
    if not os_:
        continue
    best_open = None
    for o in os_:
        if o["ts"] <= c["ts"] and (best_open is None or o["ts"] > best_open["ts"]):
            best_open = o
    if best_open is None:
        continue
    cand = find_candidate_for_open(key, best_open["ts"])
    confs = set(cand.get("confirmations", [])) if cand else set()
    matched.append({
        "ts": c["ts"],
        "date": datetime.datetime.utcfromtimestamp(c["ts"]).strftime("%Y-%m-%d"),
        "equity_after_close": c.get("equity_after_close"),
        "is_nopop": "no pop after" in (c.get("reason") or ""),
        "win": bool(c.get("win")),
        "age_min": cand.get("age_min") if cand else None,
        "has_fresh": "fresh" in confs,
        "has_vel": "velocity" in confs,
        "n_conf": cand.get("n_confirmations") if cand else None,
        "buys5": cand.get("buys5") if cand else None,
        "sells5": cand.get("sells5") if cand else None,
        "vol5": cand.get("vol5") if cand else None,
        "chg5": cand.get("chg5") if cand else None,
        "chg1h": cand.get("chg1h") if cand else None,
    })

matched.sort(key=lambda r: r["ts"])

print("=== PART 1: age/fresh gap bucketed by EQUITY LEVEL (not date) ===")
def eq_bucket(eq):
    if eq is None:
        return "unknown"
    if eq < 150:
        return "$<150"
    if eq < 400:
        return "$150-400"
    if eq < 1000:
        return "$400-1000"
    if eq < 3000:
        return "$1000-3000"
    return "$3000+"

by_eq = defaultdict(lambda: {"nopop": [], "win": []})
for r in matched:
    b = eq_bucket(r["equity_after_close"])
    if r["is_nopop"]:
        by_eq[b]["nopop"].append(r)
    elif r["win"]:
        by_eq[b]["win"].append(r)

for b in ["$<150", "$150-400", "$400-1000", "$1000-3000", "$3000+"]:
    np_recs = by_eq[b]["nopop"]
    w_recs = by_eq[b]["win"]
    np_ages = [r["age_min"] for r in np_recs if r["age_min"] is not None]
    w_ages = [r["age_min"] for r in w_recs if r["age_min"] is not None]
    np_fresh = sum(1 for r in np_recs if r["has_fresh"])
    w_fresh = sum(1 for r in w_recs if r["has_fresh"])
    print(f"{b}: nopop n={len(np_recs)} age_med={statistics.median(np_ages) if np_ages else None} "
          f"fresh%={100*np_fresh/len(np_recs) if np_recs else 0:.0f}  |  "
          f"win n={len(w_recs)} age_med={statistics.median(w_ages) if w_ages else None} "
          f"fresh%={100*w_fresh/len(w_recs) if w_recs else 0:.0f}")

print()
print("=== PART 2: is the age/fresh gap WIDENING over time? (3 equal time chunks) ===")
n = len(matched)
chunk = n // 3
chunks = [matched[:chunk], matched[chunk:2*chunk], matched[2*chunk:]]
for i, ch in enumerate(chunks):
    np_recs = [r for r in ch if r["is_nopop"]]
    w_recs = [r for r in ch if r["win"]]
    np_ages = [r["age_min"] for r in np_recs if r["age_min"] is not None]
    w_ages = [r["age_min"] for r in w_recs if r["age_min"] is not None]
    gap = (statistics.median(np_ages) - statistics.median(w_ages)) if (np_ages and w_ages) else None
    date_range = f"{ch[0]['date']} to {ch[-1]['date']}" if ch else "empty"
    print(f"Chunk {i+1} ({date_range}): nopop_age_med={statistics.median(np_ages) if np_ages else None} "
          f"win_age_med={statistics.median(w_ages) if w_ages else None} GAP={gap}")

print()
print("=== PART 3: real 5-min trade-pressure data availability ===")
has_5min = [r for r in matched if r["buys5"] is not None or r["vol5"] is not None]
print(f"Matched trades with real 5-min pressure data: {len(has_5min)} / {len(matched)}")
if has_5min:
    for r in has_5min:
        print(f"  {r['date']} nopop={r['is_nopop']} win={r['win']} buys5={r['buys5']} sells5={r['sells5']} "
              f"vol5={r['vol5']} chg5={r['chg5']} chg1h={r['chg1h']}")
else:
    print("  Not enough real 5-min data logged yet to say anything.")
