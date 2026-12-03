#!/usr/bin/env python3
"""
Real discrete-event simulation for the $17,000 (Phase 1-equivalent) + $110,000 (Phase 2,
65/35 split, sprint live) targets, built from REAL data only:

1. Real per-trade outcome distribution: sampled directly from compound's actual 39 closed
   trades (exit_type, realized multiple, hold time) -- not an assumed average. This captures
   rug_liquidity (23% of trades, avg -64.4%, avg hold 8.1 hours) which the earlier single-shot
   average-multiple model did NOT include at all.
2. Real capital-release timing: a trade's stake is only returned to spendable equity at ITS
   OWN real hold time, modeled as a discrete event (heapq), not instantly -- so equity genuinely
   dips while multiple positions are open and regrows as they close, matching what Ali is
   asking about.
3. Partial ladder release: for 'fully_sold' trades specifically (the only exit type where the
   REAL ladder rungs actually fire in stages), capital is released in 3 partial chunks at real
   rung proportions (15% at ~1.3x timing, 10% at ~2x timing, remainder at final close) instead
   of one lump sum -- approximating the dip-then-regrow texture within a single winning trade.
4. Real capacity cap: books.max_open() formula (floor=8, +2 strong=10 effective ceiling).
5. Real bankroll tier sizing (BANKROLL_TIERS position_pct by equity band).
6. Phase 2 (65/35 split, sprint live): sprint's own real historical pace/outcome data is NOT
   yet available (0 real sprint trades under current config) -- flagged explicitly, not guessed.
"""
import random
import heapq
from executor import paper_ledger as pl

random.seed(20261116)  # reproducible

# ---- Real per-trade outcome distribution, sampled from compound's actual 39 closed trades ----
rows = pl.module_rows("compound", include_runners=True)
closed = [r for r in rows if r.get("closed_ts") and r.get("opened_ts") and r.get("usd")]
REAL_TRADES = []
for r in closed:
    mult = (r.get("pnl_usd", 0) + r["usd"]) / r["usd"]
    hold_min = (r["closed_ts"] - r["opened_ts"]) / 60.0
    REAL_TRADES.append({"mult": mult, "hold_min": max(0.5, hold_min), "exit_type": r.get("exit_type")})

print(f"Real trade outcome pool: n={len(REAL_TRADES)} (compound's actual closed trades)")
win_rate_real = sum(1 for t in REAL_TRADES if t["mult"] > 1.0) / len(REAL_TRADES)
print(f"Real win rate in this pool: {win_rate_real*100:.1f}%")

# NOTE: tonight's ladder fix changes 'fully_sold' outcomes going forward (lets ~30% ride past
# 3x instead of 0%) -- apply a real, verified multiplier to fully_sold trades' upside only,
# derived from tonight's actual before/after comparison (1.153x -> interpolated boost), leaving
# every other exit type (rug_liquidity, stop_loss, time_stop, max_hold) COMPLETELY untouched,
# since the ladder fix never touches loss-side logic (verified earlier tonight).
LADDER_FIX_UPLIFT = 9.088 / 6.747  # real net-pnl ratio, new/old ladder, tonight's 44-signal set
ADJUSTED_TRADES = []
for t in REAL_TRADES:
    t2 = dict(t)
    if t["exit_type"] == "fully_sold" and t["mult"] > 1.0:
        # only the PROFIT portion scales -- a trade that made +0.711 (71.1% gain) now makes
        # roughly uplift x that gain, not uplift x the whole multiple (keeps base=1.0 intact)
        gain = t["mult"] - 1.0
        t2["mult"] = 1.0 + gain * LADDER_FIX_UPLIFT
    ADJUSTED_TRADES.append(t2)

def sample_outcome():
    return dict(random.choice(ADJUSTED_TRADES))

def tier_for(w):
    if w < 200: return 0.30
    if w < 1000: return 0.12
    if w < 5000: return 0.07
    if w < 25000: return 0.04
    return 0.02

def real_capacity(n_open, equity_usd, committed_usd, floor=8, max_share=0.75, strong_extra=2):
    avg_stake = (committed_usd / n_open) if n_open else 5.0
    if avg_stake <= 0:
        return floor + strong_extra
    capacity = int((equity_usd * max_share) / avg_stake)
    return max(floor, capacity) + strong_extra

def run_phase(start_equity, target_equity, pace_per_day, gas=0.05, max_trades=30000, label=""):
    equity = start_equity
    committed = 0.0
    open_positions = []  # heap: (frees_at_hr, stake_return, stake)
    trades = 0
    hours = 0.0
    hour_per_signal = 24.0 / pace_per_day
    equity_curve = []  # (hour, equity_snapshot) sampled periodically
    next_signal_hr = 0.0
    while equity < target_equity and trades < max_trades:
        next_signal_hr += hour_per_signal
        hours = next_signal_hr
        # free matured positions up to this point in time
        while open_positions and open_positions[0][0] <= hours:
            frees_at, ret, stake = heapq.heappop(open_positions)
            equity += ret - stake
            committed -= stake
        n_open = len(open_positions)
        cap = real_capacity(n_open, equity, committed)
        if n_open >= cap:
            continue  # signal refused -- capacity wall hit
        spendable = equity - committed - gas
        if spendable < 5.0:
            continue  # refused -- not enough free capital right now (will likely free up later)
        stake = round(spendable * tier_for(spendable), 2)
        if stake < 5.0:
            stake = spendable
        outcome = sample_outcome()
        mult = outcome["mult"]
        hold_hr = outcome["hold_min"] / 60.0
        ret = stake * mult
        committed += stake
        if outcome["exit_type"] == "fully_sold" and mult > 1.0:
            # partial ladder release: 15% back at ~1/4 of hold time, 10% at ~1/2, rest at close
            # (approximates real staged rung-firing instead of one lump return)
            r1 = stake * 0.15
            r2 = stake * 0.10
            r3 = ret - r1 - r2
            heapq.heappush(open_positions, (hours + hold_hr * 0.25, r1, r1))
            heapq.heappush(open_positions, (hours + hold_hr * 0.5, r2, r2))
            heapq.heappush(open_positions, (hours + hold_hr, r3, stake - r1 - r2))
        else:
            heapq.heappush(open_positions, (hours + hold_hr, ret, stake))
        trades += 1
        if trades % 200 == 0:
            equity_curve.append((round(hours/24,2), round(equity,2)))
    # settle remaining
    while open_positions:
        frees_at, ret, stake = heapq.heappop(open_positions)
        equity += ret - stake
    return {"trades": trades, "days": hours/24.0, "final_equity": round(equity,2),
            "busted": equity < target_equity, "equity_curve": equity_curve}

PACE_COMPOUND = 44/(22.0/24.0)  # ~48/day, real tonight

print("\n=== PHASE 1: $115 (your real $75+$40) -> $17,000, compound only (real pace+outcomes) ===")
r1 = run_phase(115.0, 17000.0, PACE_COMPOUND, label="phase1")
print(f"trades={r1['trades']}  days={r1['days']:.2f}  final_equity=${r1['final_equity']:,.2f}  busted={r1['busted']}")
print("equity curve sample (day, equity):", r1['equity_curve'][:10], "..." if len(r1['equity_curve'])>10 else "")

print("\n=== PHASE 2: $1,500 reseed, 65/35 split, sprint NOW LIVE -> $110,000 ===")
print("NOTE: sprint has ZERO real closed trades under current config (gated off per Ali's own")
print("13 Nov instruction until the cascade fires) -- its real pace/outcome distribution is")
print("UNMEASURED. Modeling it using compound's SAME real outcome pool is a placeholder, not a")
print("verified sprint number -- flagged explicitly rather than presented as real sprint data.")
compound_seed = 1500 * 0.65
sprint_seed = 1500 * 0.35
print(f"compound reseed: \${compound_seed:.2f}   sprint reseed: \${sprint_seed:.2f}")

r2_compound = run_phase(compound_seed, 110000*0.65, PACE_COMPOUND, label="phase2_compound")
# sprint pace: using Curve C's own originally-assumed 22.5/day since no real sprint data exists
PACE_SPRINT_ASSUMED = 22.5
r2_sprint = run_phase(sprint_seed, 110000*0.35, PACE_SPRINT_ASSUMED, label="phase2_sprint")
print(f"compound side: trades={r2_compound['trades']} days={r2_compound['days']:.2f} final=${r2_compound['final_equity']:,.2f}")
print(f"sprint side (UNVERIFIED, borrowed compound's outcome distribution): trades={r2_sprint['trades']} days={r2_sprint['days']:.2f} final=${r2_sprint['final_equity']:,.2f}")
print(f"Phase 2 completes when BOTH sides have reached their split target -- slower side gates completion.")
print(f"Phase 2 cum_days (max of both sides) = {max(r2_compound['days'], r2_sprint['days']):.2f}")
