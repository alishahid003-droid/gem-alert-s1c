"""
2 Dec 2026 -- Ali: "then what to do... we can't just give up on this."
OFFLINE, READ-ONLY. Does not touch any live book, state file, or filter.

All prior searches (this session x2, plus prior session cee0bd8) pooled robinhood_chain
and base together, and pooled every confirmation source together, when looking for a
no-pop vs winner separator. This script re-runs the SAME matched-trade join as
nopop_deep_pass2.py but slices the comparison by:
  (A) chain (robinhood_chain vs base) -- is there a real signal hiding in one chain
      that gets diluted into noise when both chains are pooled together?
  (B) confirmation-tag combination actually present (not just count) -- does a
      specific combination (e.g. "buyers+pressure+fresh" vs "buyers+pressure" alone)
      separate cleanly, even if raw confirmation COUNT doesn't?

For ANY candidate split found "interesting" here, the next and only valid next step is
chronological train/test validation (first half vs second half) EXACTLY as already
done for every other filter candidate this session -- this script only surfaces
candidates, it does not validate or recommend deployment of anything by itself.
"""
import json
import datetime
import statistics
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
    confs = tuple(sorted(cand.get("confirmations", []))) if cand else ()
    matched.append({
        "ts": c["ts"],
        "date": datetime.datetime.utcfromtimestamp(c["ts"]).strftime("%Y-%m-%d"),
        "chain": c.get("chain"),
        "pnl": c.get("pnl_usd") or c.get("pnl"),
        "is_nopop": "no pop after" in (c.get("reason") or ""),
        "win": bool(c.get("win")),
        "age_min": cand.get("age_min") if cand else None,
        "confs": confs,
        "n_conf": cand.get("n_confirmations") if cand else (len(confs) if confs else None),
    })

matched.sort(key=lambda r: r["ts"])
n_total = len(matched)
half = n_total // 2
train, test = matched[:half], matched[half:]

print(f"Total matched trades: {n_total}  (train={len(train)}, test={len(test)})")
print()

print("=== PART A: split by CHAIN ===")
for chain in sorted(set(r["chain"] for r in matched if r["chain"])):
    sub = [r for r in matched if r["chain"] == chain]
    nopop = [r for r in sub if r["is_nopop"]]
    win = [r for r in sub if r["win"]]
    nopop_pnl = sum(r["pnl"] for r in nopop if r["pnl"] is not None)
    win_pnl = sum(r["pnl"] for r in win if r["pnl"] is not None)
    print(f"{chain}: n={len(sub)}  nopop n={len(nopop)} pnl_sum={nopop_pnl:.2f}  "
          f"win n={len(win)} pnl_sum={win_pnl:.2f}  "
          f"nopop_rate={100*len(nopop)/len(sub) if sub else 0:.1f}%")
    np_ages = [r["age_min"] for r in nopop if r["age_min"] is not None]
    w_ages = [r["age_min"] for r in win if r["age_min"] is not None]
    print(f"   age_med: nopop={statistics.median(np_ages) if np_ages else None}  "
          f"win={statistics.median(w_ages) if w_ages else None}")

print()
print("=== PART B: nopop-rate by EXACT confirmation-tag combination (n>=5 only) ===")
combo_stats = defaultdict(lambda: {"nopop": 0, "win": 0, "other": 0})
for r in matched:
    if not r["confs"]:
        continue
    if r["is_nopop"]:
        combo_stats[r["confs"]]["nopop"] += 1
    elif r["win"]:
        combo_stats[r["confs"]]["win"] += 1
    else:
        combo_stats[r["confs"]]["other"] += 1

rows = []
for combo, counts in combo_stats.items():
    total = counts["nopop"] + counts["win"] + counts["other"]
    if total < 5:
        continue
    nopop_rate = 100 * counts["nopop"] / total
    rows.append((nopop_rate, total, combo, counts))

rows.sort(reverse=True)
for nopop_rate, total, combo, counts in rows:
    print(f"nopop_rate={nopop_rate:.1f}%  n={total}  nopop={counts['nopop']} win={counts['win']} "
          f"other={counts['other']}  confs={'+'.join(combo)}")

print()
print("=== PART C: for the single WORST combo above (if any, n>=10), TRAIN/TEST check ===")
candidates = [r for r in rows if r[1] >= 10]
if not candidates:
    print("No combo has n>=10 -- not enough data to even consider a train/test split yet.")
else:
    worst_combo = candidates[0][2]
    print(f"Testing exclusion of combo: {'+'.join(worst_combo)}")
    for label, subset in [("TRAIN", train), ("TEST", test)]:
        excluded = [r for r in subset if r["confs"] == worst_combo]
        kept = [r for r in subset if r["confs"] != worst_combo]
        excl_pnl = sum(r["pnl"] for r in excluded if r["pnl"] is not None)
        kept_pnl = sum(r["pnl"] for r in kept if r["pnl"] is not None)
        excl_nopop = sum(1 for r in excluded if r["is_nopop"])
        excl_win = sum(1 for r in excluded if r["win"])
        print(f"  {label}: would exclude {len(excluded)} trades (nopop={excl_nopop}, win={excl_win}), "
              f"excluded_pnl_sum={excl_pnl:.2f}  remaining_pnl_sum={kept_pnl:.2f}")
    print()
    print("Read this like every other filter test this session: if excluding this combo LOSES")
    print("real winner PnL in either TRAIN or TEST, it fails validation -- same bar as before.")
