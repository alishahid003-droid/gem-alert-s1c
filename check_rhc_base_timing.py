"""
Pulls real open/close timestamps for every Base and Robinhood_chain real-buy ATTEMPT recorded
tonight in exec_position:* state (whether it filled or was refused), so we can check:
  1. Real concurrency -- how many candidates were "in flight" (attempted) at the same moment,
     vs. the model's assumed max_open() concurrency cap.
  2. Real arrival pace -- actual candidates/hour on Base + Robinhood_chain specifically,
     vs. the model's TRADES_PER_HOUR=1.144 (which was derived from SOLANA's October data,
     not Base/Robinhood_chain -- this is exactly the gap Ali flagged).
Read-only. Does not touch live state.
"""
import json
from datetime import datetime, timezone

with open(".gem_alert_state.json") as f:
    d = json.load(f)

rows = []
for chain in ["base", "robinhood_chain"]:
    keys = [k for k in d if k.startswith(f"exec_position:{chain}:")]
    for k in keys:
        token = k.split(":", 2)[2]
        for stage, s in d[k].get("stages", {}).items():
            ts = s.get("ts")
            if ts:
                rows.append({"chain": chain, "token": token, "ts": ts,
                             "entry_mcap": s.get("entry_mcap")})

rows.sort(key=lambda r: r["ts"])

print(f"Total real-buy attempts (Base+RHC): {len(rows)}\n")
print(f"{'time (local)':<22}{'chain':<16}{'token':<16}{'gap_from_prev_sec':<20}")
prev_ts = None
gaps = []
for r in rows:
    dt = datetime.fromtimestamp(r["ts"], tz=timezone.utc).astimezone().strftime("%H:%M:%S")
    gap = (r["ts"] - prev_ts) if prev_ts else None
    if gap is not None:
        gaps.append(gap)
    gap_str = f"{gap:.1f}" if gap is not None else "-"
    print(f"{dt:<22}{r['chain']:<16}{r['token'][:14]:<16}{gap_str:<20}")
    prev_ts = r["ts"]

if rows:
    span_sec = rows[-1]["ts"] - rows[0]["ts"]
    span_hr = span_sec / 3600
    rate_per_hr = len(rows) / span_hr if span_hr > 0 else None
    print(f"\nSpan: {span_hr:.2f} hours   Total attempts: {len(rows)}")
    print(f"Real combined Base+RHC candidate rate: {rate_per_hr:.3f} attempts/hour" if rate_per_hr else "")
    if gaps:
        gaps.sort()
        median_gap = gaps[len(gaps)//2]
        print(f"Median gap between attempts: {median_gap:.1f} sec ({median_gap/60:.2f} min)")
        # rough concurrency proxy: how many attempts land within a 5-min rolling window of each other
        max_concurrent_5min = 0
        for i, r in enumerate(rows):
            window = [x for x in rows if abs(x["ts"] - r["ts"]) <= 300]
            max_concurrent_5min = max(max_concurrent_5min, len(window))
        print(f"Max candidates within any 5-minute window: {max_concurrent_5min} (proxy for real concurrency)")
