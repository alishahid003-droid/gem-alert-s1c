import json, datetime, collections

closes_paths = ["logs/shadow_compound_sim.jsonl", "logs/shadow_compound_sim_v2_PRECAP_ARCHIVE_2026-12-03.jsonl"]
opens_by_key = {}

# first pass: collect opens with liquidity field, keyed by (chain, addr)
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
        if d.get("event") != "open":
            continue
        chain = d.get("chain"); addr = d.get("token") or d.get("addr")
        if not chain or not addr:
            continue
        opens_by_key[(chain, addr.lower())] = d
    f.close()

print(f"total opens with liquidity info indexed: {len(opens_by_key)}")
sample = list(opens_by_key.values())[:3]
for s in sample:
    print({k:v for k,v in s.items() if k in ('chain','token','liq','liquidity','liquidity_usd','stake_usd','cost_pct')})
