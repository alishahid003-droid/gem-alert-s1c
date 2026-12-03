import json

closes = []
opens_by_key = {}
with open("logs/shadow_compound_sim.jsonl", encoding="utf-8", errors="replace") as f:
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

print(f"Closes since the 11:55 AM fix restart (fresh $115 seed): {len(closes)}")
wins = sum(1 for _, d in closes if (d.get("pnl_usd") or 0) > 0)
thin = 0
for key, d in closes:
    op = opens_by_key.get(key)
    cp = op.get("cost_pct") if op else None
    if cp is not None and cp >= 0.15:
        thin += 1
print(f"wins={wins} losses={len(closes)-wins} thin_liquidity_trades={thin}/{len(closes)}")
for key, d in closes:
    print(f"  {d.get('chain')} pnl={d.get('pnl_usd')} stake={d.get('stake_usd')}")
