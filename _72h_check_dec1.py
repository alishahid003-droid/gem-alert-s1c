import json, random

closes = []
with open("logs/shadow_compound_sim.jsonl") as f:
    for line in f:
        try: d = json.loads(line)
        except: continue
        if d.get("event") == "close":
            closes.append(d)

realized_mults = [1 + (c.get("pnl_usd") or 0)/(c.get("stake_usd") or 1) for c in closes if (c.get("stake_usd") or 0) > 0]

N_SIMS = 30000
TARGET = 10000.0
START = 100.0
random.seed(7)

def run_sim(n_trades):
    hits = busts = 0
    finals = []
    for _ in range(N_SIMS):
        equity = START
        busted = False
        for t in range(n_trades):
            if equity < 1.0:
                busted = True
                break
            m = random.choice(realized_mults)
            equity = equity * m
            if equity >= TARGET:
                break
        finals.append(equity)
        if equity >= TARGET: hits += 1
        if busted or equity < 1.0: busts += 1
    finals.sort()
    return 100*hits/N_SIMS, 100*busts/N_SIMS, finals[len(finals)//2]

for label, n in [("24h (~20 trades)", 20), ("48h (~46 trades)", 46), ("72h (~69 trades)", 69)]:
    h, b, med = run_sim(n)
    print(f"{label}: hit%={h:.2f} bust%={b:.2f} median=${med:.2f}")
