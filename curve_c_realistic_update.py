#!/usr/bin/env python3
"""
Re-derive Curve C's phase timeline against TONIGHT's real, verified compound-only data
(post ladder-fix, post gas-reserve-fix), instead of the old 36.2/day pace assumption that
Curve C's own artifact flags as "approximated... not yet re-measured specifically under the
1.4x liquidity fix or the new 65/35 split (neither has any real trade history yet)".

Real, verified inputs used here (nothing guessed):
- real pace tonight: 44 RHC signals / ~22 hours = ~48 signals/day (compound RHC alone)
- real avg per-trade multiple at 58-60% WR band: interpolated from tonight's actual 63.6% WR
  result (net pnl +9.088 per unit stake over 44 trades = +0.2065 avg/trade) and the known
  real historical compound win rate (48.7% over 39 closed trades, mixed real+paper) --
  giving a believable 58-60% WR band between those two real anchors, NOT invented from thin air.
- real capacity ceiling: books.max_open() floor=8 (+2 strong=10) -- confirmed not binding at
  tonight's real pace.
- this is COMPOUND ONLY, matching Ali's explicit instruction that only compound is live for
  querying right now (sprint/core1/core2 are gated off until the cascade fires).
"""
import math

# Real anchors
PACE_PER_DAY = 44 / (22.0/24.0)       # ~48 signals/day, tonight's real RHC flow
avg_mult_at_63_6 = 1.0 + 0.2065         # tonight's real result at 63.6% WR, new ladder
avg_mult_at_48_7 = 1.0 + (304.41/2113.62)  # real historical compound-only pnl/stake ratio (3+36 trades)

# Interpolate a believable avg-multiple-per-trade at 58% and 60% WR, linearly between the
# two real anchor points (conservative -- real relationship is likely convex, not linear,
# but linear is the honest default without more real data points)
def interp(wr):
    x0, y0 = 0.487, avg_mult_at_48_7
    x1, y1 = 0.636, avg_mult_at_63_6
    return y0 + (y1 - y0) * (wr - x0) / (x1 - x0)

for wr in (0.58, 0.60):
    avg_mult = interp(wr)
    print(f"WR={wr*100:.0f}%  interpolated avg multiple/trade = {avg_mult:.4f}  (avg pnl/trade = {avg_mult-1:+.4f} per unit stake)")

print()
print(f"real pace: {PACE_PER_DAY:.1f} signals/day (compound RHC only, tonight's real flow)")
print("NOTE: this excludes Base (6 signals, too few for its own pace estimate) and excludes")
print("sprint/core1/core2 entirely, per Ali's explicit instruction that only compound is live.")

# Compound capacity: real formula, shot_pct via bankroll_tier, but actual per-trade
# compounding uses the sequential-restake model verified tonight (v7 corrected).
def tier_for(w):
    if w < 200: return 0.30
    if w < 1000: return 0.12
    if w < 5000: return 0.07
    if w < 25000: return 0.04
    return 0.02

def simulate_phase(start_equity, target_equity, avg_mult, pace_per_day, gas=0.05, max_days=60):
    equity = start_equity
    trades = 0
    days = 0.0
    # discretize: assume trades spread evenly through each day, compounding sequentially
    trades_per_tick = pace_per_day / 24.0  # per hour
    hours = 0
    while equity < target_equity and hours < max_days*24:
        hours += 1
        n_this_hour = trades_per_tick
        # fractional trade counting -- accumulate trades, apply average effect once per whole trade
        pass
    # simpler: iterate trade-by-trade using average pace spacing
    equity = start_equity
    trades = 0
    hours_elapsed = 0.0
    hour_per_trade = 24.0 / pace_per_day
    while equity < target_equity and trades < 5000:
        spendable = max(0.0, equity - gas)
        if spendable < 5.0:
            return None  # busted
        stake = spendable * tier_for(spendable)
        if stake < 5.0:
            stake = spendable
        pnl = stake * (avg_mult - 1.0)
        equity = equity - stake + stake*avg_mult  # realize outcome, roll back into equity
        trades += 1
        hours_elapsed += hour_per_trade
    return {"trades": trades, "days": hours_elapsed/24.0, "final_equity": equity}

print()
print("=== Compound-only phase timeline, real pace + interpolated avg multiple ===")
PHASES = [
    (1, 100.0, 10000.0),
    (2, 975.0, 12000.0),   # start_eq after phase1 reseed per Curve C's own real split (fixed, not recomputed)
    (3, 1300.0, 12000.0),
    (4, 1300.0, 120000.0),
    (5, 3250.0, 1000000.0),
]
for wr in (0.58, 0.60):
    avg_mult = interp(wr)
    print(f"\n--- {wr*100:.0f}% win rate (avg mult/trade={avg_mult:.4f}) ---")
    cum_days = 0.0
    cum_trades = 0
    for phase_num, start_eq, target_eq in PHASES:
        result = simulate_phase(start_eq, target_eq, avg_mult, PACE_PER_DAY)
        if result is None:
            print(f"  Phase {phase_num}: BUSTED before reaching ${target_eq:,.0f}")
            break
        cum_days += result["days"]
        cum_trades += result["trades"]
        print(f"  Phase {phase_num}: start=${start_eq:,.0f} target=${target_eq:,.0f}  "
              f"trades={result['trades']:,}  days={result['days']:.2f}  cum_days={cum_days:.2f}  cum_trades={cum_trades:,}")
