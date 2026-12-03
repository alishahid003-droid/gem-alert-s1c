"""
2 Dec 2026 (Ali: "did these no-pop coins actually pop later, after we exited? is this a
timing/entry-exit problem rather than a coin-quality problem?") -- READ-ONLY diagnostic.

Pulls every historical no-pop-loss (chain, addr) from logs/shadow_compound_sim.jsonl, then
uses the bot's OWN existing fetch_dexscreener_snapshot() (same function multichain_sniper.py
and paper_ledger.py already trust for real price reads -- no new network surface, no new
API key, no side effects) to check each coin's CURRENT price against its entry_mcap and
peak_mcap at the time we exited.

Classifies each coin:
  - "popped_since"      : current mcap >= 1.5x entry_mcap (would have cleared compound's real
                           first take-profit rung) -- a genuine "we exited too early" case
  - "modest_move"        : current mcap is 1.05x-1.49x entry -- moved some, not enough to matter
  - "still_flat_or_dead" : current mcap < 1.05x entry, or unfetchable/dead pool
This is READ-ONLY: it does not open, close, or modify any position, book, or state file.
It writes nothing back into logs/shadow_compound_sim.jsonl or any live state -- only to a
brand-new file, logs/nopop_aftermath_check.json.
"""
import json, time, sys

sys.path.insert(0, ".")

from layers.layer0_scoring import fetch_dexscreener_snapshot  # noqa: E402

rows = []
with open("logs/shadow_compound_sim.jsonl", "r", encoding="utf-8", errors="replace") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue

closes = [d for d in rows if d.get("event") == "close"]
nopop = [d for d in closes if "no pop after" in (d.get("reason") or "")]

now = time.time()
results = []
for i, d in enumerate(nopop):
    chain = d.get("chain")
    addr = d.get("addr")
    entry_mcap = d.get("entry_mcap")
    peak_mcap = d.get("peak_mcap")
    closed_ts = d.get("ts")
    age_h = (now - closed_ts) / 3600.0 if closed_ts else None
    if not chain or not addr or not entry_mcap:
        continue
    try:
        snap = fetch_dexscreener_snapshot(chain, addr)
    except Exception as e:
        snap = None
    cur_mcap = None
    if snap and snap.get("mcap_usd"):
        cur_mcap = float(snap["mcap_usd"])
    mult = (cur_mcap / entry_mcap) if (cur_mcap and entry_mcap) else None
    if mult is None:
        status = "unfetchable"
    elif mult >= 1.5:
        status = "popped_since"
    elif mult >= 1.05:
        status = "modest_move"
    else:
        status = "still_flat_or_dead"
    results.append({
        "chain": chain, "addr": addr, "closed_ts": closed_ts, "age_h": round(age_h, 1) if age_h else None,
        "entry_mcap": entry_mcap, "peak_mcap_at_exit": peak_mcap, "current_mcap": cur_mcap,
        "mult_vs_entry": round(mult, 3) if mult is not None else None, "status": status,
    })
    ageh = f"{age_h:.1f}h" if age_h is not None else "N/A"
    cm = ("$" + format(cur_mcap, ",.0f")) if cur_mcap else "N/A"
    print(f"[{i+1}/{len(nopop)}] {chain} {addr[:12]}... age={ageh} entry=${entry_mcap:,.0f} "
          f"cur={cm} mult={mult} status={status}", flush=True)
    time.sleep(0.3)

with open("logs/nopop_aftermath_check.json", "w") as f:
    json.dump(results, f, indent=2)

from collections import Counter
c = Counter(r["status"] for r in results)
print()
print("=== SUMMARY ===")
print(f"Total checked: {len(results)}")
for k in ["popped_since", "modest_move", "still_flat_or_dead", "unfetchable"]:
    print(f"  {k}: {c.get(k,0)} ({100*c.get(k,0)/len(results):.1f}%)")
