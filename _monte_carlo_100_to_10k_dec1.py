import json, random

closes = []
with open("logs/shadow_compound_sim.jsonl") as f:
    for line in f:
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("event") == "close":
            closes.append(d)

realized_mults = []
for c in closes:
    stake = c.get("stake_usd") or 0
    pnl = c.get("pnl_usd") or 0
    if stake > 0:
        realized_mults.append(1 + (pnl / stake))

print(f"sample size: {len(realized_mults)} real closes, win_rate={100*sum(1 for m in realized_mults if m>1)/len(realized_mults):.1f}%")

N_SIMS = 20000
N_TRADES_PER_DAY = 20   # per Ali's stated assumption
TARGET = 10000.0
START = 100.0
# Aggressive compounding: stake 100% of current equity each trade (what "aggressively compound and stake" means)
STAKE_FRACTIONS = [1.0, 0.5, 0.25]

random.seed(42)
for stake_frac in STAKE_FRACTIONS:
    hits = 0
    busts = 0
    final_equities = []
    for _ in range(N_SIMS):
        equity = START
        busted = False
        for _t in range(N_TRADES_PER_DAY):
            if equity < 1.0:
                busted = True
                break
            m = random.choice(realized_mults)
            stake = equity * stake_frac
            equity = (equity - stake) + stake * m
            if equity >= TARGET:
                break
        final_equities.append(equity)
        if equity >= TARGET:
            hits += 1
        if busted or equity < 1.0:
            busts += 1
    final_equities.sort()
    median = final_equities[len(final_equities)//2]
    p90 = final_equities[int(len(final_equities)*0.9)]
    print(f"\nstake_frac={stake_frac} (stake {int(stake_frac*100)}% of equity each trade), {N_TRADES_PER_DAY} trades/day:")
    print(f"  P(reach ${TARGET:.0f}+) = {100*hits/N_SIMS:.2f}%")
    print(f"  P(bust to <$1) = {100*busts/N_SIMS:.2f}%")
    print(f"  median final equity = ${median:.2f}")
    print(f"  90th pct final equity = ${p90:.2f}")
