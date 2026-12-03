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

N_SIMS = 30000
TARGET = 10000.0
START = 100.0
random.seed(7)

def run_sim(n_trades, stake_frac_fn, lock_in_fn=None):
    """stake_frac_fn(equity, trade_idx) -> fraction of equity to stake
       lock_in_fn(equity, banked) -> (new_equity, new_banked) applied AFTER each trade, optional"""
    hits = 0
    busts = 0
    finals = []
    for _ in range(N_SIMS):
        equity = START
        banked = 0.0
        busted = False
        for t in range(n_trades):
            if equity < 1.0:
                busted = True
                break
            frac = stake_frac_fn(equity, t)
            stake = equity * frac
            m = random.choice(realized_mults)
            equity = (equity - stake) + stake * m
            if lock_in_fn:
                equity, banked = lock_in_fn(equity, banked)
            if equity + banked >= TARGET:
                break
        total = equity + banked
        finals.append(total)
        if total >= TARGET:
            hits += 1
        if busted or total < 1.0:
            busts += 1
    finals.sort()
    median = finals[len(finals)//2]
    p10 = finals[int(len(finals)*0.10)]
    return 100*hits/N_SIMS, 100*busts/N_SIMS, median, p10

print("=== BASELINE: 20 trades, 24h, 100% all-in each time ===")
h, b, med, p10 = run_sim(20, lambda eq, t: 1.0)
print(f"  hit%={h:.2f} bust%={b:.2f} median=${med:.2f} p10=${p10:.2f}")

print()
print("=== LEVER 1: extend to 48h (assume same ~23 trades/day -> ~46 trades), still 100% all-in ===")
h, b, med, p10 = run_sim(46, lambda eq, t: 1.0)
print(f"  hit%={h:.2f} bust%={b:.2f} median=${med:.2f} p10=${p10:.2f}")

print()
print("=== LEVER 2: profit lock-in -- bank 50% of EQUITY once equity doubles from last lock point, restake the rest ===")
def lockin_half_on_double(threshold_mult=2.0, bank_pct=0.5):
    state = {"last_lock_equity": START}
    def fn(equity, banked):
        if equity >= state["last_lock_equity"] * threshold_mult:
            to_bank = equity * bank_pct
            equity -= to_bank
            banked += to_bank
            state["last_lock_equity"] = equity
        return equity, banked
    return fn

h, b, med, p10 = run_sim(20, lambda eq, t: 1.0, lock_in_fn=lockin_half_on_double())
print(f"  (20 trades/24h) hit%={h:.2f} bust%={b:.2f} median=${med:.2f} p10=${p10:.2f}")
h, b, med, p10 = run_sim(46, lambda eq, t: 1.0, lock_in_fn=lockin_half_on_double())
print(f"  (46 trades/48h) hit%={h:.2f} bust%={b:.2f} median=${med:.2f} p10=${p10:.2f}")

print()
print("=== LEVER 3: tiered staking -- 100% while equity < $500, then taper to 60% $500-2000, 35% above $2000 (classic 'let it ride early, protect later') ===")
def tiered_frac(equity, t):
    if equity < 500:
        return 1.0
    elif equity < 2000:
        return 0.60
    else:
        return 0.35

h, b, med, p10 = run_sim(20, tiered_frac)
print(f"  (20 trades/24h, no lock-in) hit%={h:.2f} bust%={b:.2f} median=${med:.2f} p10=${p10:.2f}")
h, b, med, p10 = run_sim(46, tiered_frac)
print(f"  (46 trades/48h, no lock-in) hit%={h:.2f} bust%={b:.2f} median=${med:.2f} p10=${p10:.2f}")

print()
print("=== LEVER 4: tiered staking + lock-in combined ===")
h, b, med, p10 = run_sim(20, tiered_frac, lock_in_fn=lockin_half_on_double())
print(f"  (20 trades/24h) hit%={h:.2f} bust%={b:.2f} median=${med:.2f} p10=${p10:.2f}")
h, b, med, p10 = run_sim(46, tiered_frac, lock_in_fn=lockin_half_on_double())
print(f"  (46 trades/48h) hit%={h:.2f} bust%={b:.2f} median=${med:.2f} p10=${p10:.2f}")
