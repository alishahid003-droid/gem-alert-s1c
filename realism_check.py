"""
STANDALONE, OFFLINE realism-check tool. Confirmed with Ali (9 Nov 2026):
this is "just for testing purposes, to have a realistic estimate, not part
of our actual system" -- it NEVER touches paper_ledger.py, the dashboard,
phase_target.py, or any live state. Run it whenever you want a realistic
PnL estimate; your actual live numbers are completely unaffected by this
existing or running.

WHAT IT DOES: pulls real closed compound trades (robinhood_chain + base
only -- Solana excluded per scope) from the live .gem_alert_state.json,
applies fill_realism.py's two layers (liquidity/tx-failure rejection +
randomized slippage-as-distribution instead of a flat average), and prints
a side-by-side: what paper trading recorded vs. what a more realistic
execution model estimates.

USAGE (run from the repo root):
    python realism_check.py
    python realism_check.py --days 2
"""
import argparse
import json
import random
import sys
import time
from collections import Counter

import fill_realism as fr


def load_real_compound_trades(state_path: str, days: float = None):
    with open(state_path) as f:
        d = json.load(f)
    closed = d.get('paper_closed_positions', [])
    trades = [t for t in closed
              if t.get('module') == 'compound' and t.get('chain') in fr.FILL_REALISM_CHAINS
              and t.get('closed_ts')]
    if days is not None:
        cutoff = time.time() - days * 86400
        trades = [t for t in trades if t['closed_ts'] >= cutoff]
    return trades


def run(trades, seed_base=1000):
    total_pnl = sum(t.get('pnl_usd', 0.0) for t in trades)
    total_usd = sum(t.get('usd', 0.0) for t in trades)

    kept, rejected = [], []
    for i, t in enumerate(trades):
        age_min = (t.get('tags') or {}).get('age_min')
        r = fr.should_fill(t['chain'], t.get('usd', 0.0), t.get('liquidity_usd'),
                            age_min=age_min, seed=seed_base + i)
        if r['fill']:
            kept.append(t)
        else:
            rejected.append((t, r['reason']))

    pnl_kept_as_recorded = sum(t.get('pnl_usd', 0.0) for t in kept)

    pnl_realistic = 0.0
    for i, t in enumerate(kept):
        rng = random.Random(seed_base + 50000 + i)
        base_cost = t.get('cost_pct', 0.0) or 0.0
        realistic_cost = fr.realistic_cost_pct(base_cost, t.get('usd', 0.0), t.get('liquidity_usd'), rng=rng)
        extra_cost_frac = max(0.0, realistic_cost - base_cost)
        extra_cost_usd = extra_cost_frac * t.get('usd', 0.0)
        pnl_realistic += t.get('pnl_usd', 0.0) - extra_cost_usd

    print("=" * 72)
    print(f"REALISM CHECK -- compound module, robinhood_chain + base only (Solana excluded)")
    print(f"Sample: {len(trades)} real closed trades, total staked ${total_usd:,.2f}")
    print("=" * 72)
    print()
    print(f"PnL as recorded (current paper model):           ${total_pnl:+,.2f}")
    print(f"Trades that would NOT have filled (rejected):     {len(rejected)}/{len(trades)} "
          f"({len(rejected)/len(trades)*100:.1f}%)")
    print(f"  -> PnL of rejected trades (removed from total): ${sum(t.get('pnl_usd',0) for t,_ in rejected):+,.2f}")
    print(f"PnL of trades that WOULD still fill:              ${pnl_kept_as_recorded:+,.2f}")
    print(f"PnL after ALSO applying slippage-distribution:    ${pnl_realistic:+,.2f}")
    print()
    delta_pct = ((pnl_realistic/total_pnl)-1)*100 if total_pnl else 0
    print(f"NET: paper says ${total_pnl:+,.2f}  -->  realistic estimate ${pnl_realistic:+,.2f}  "
          f"(delta ${pnl_realistic - total_pnl:+,.2f}, {delta_pct:+.1f}%)")
    print()

    reason_types = Counter()
    for t, reason in rejected:
        reason_types["liquidity-depth reject" if reason.startswith("liquidity:") else "simulated tx failure"] += 1
    if reason_types:
        print("Rejection breakdown:")
        for k, v in reason_types.items():
            print(f"  {k}: {v}")
    print()
    print("NOTE: this is an estimate from a calibrated-but-unmeasured model (no real capital has")
    print("traded yet). It is informational only -- your live paper-trading system, dashboard, and")
    print("phase-target tracking are completely unaffected by running this.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default=".gem_alert_state.json")
    ap.add_argument("--days", type=float, default=None, help="limit to last N days (default: all history)")
    args = ap.parse_args()
    trades = load_real_compound_trades(args.state, args.days)
    if not trades:
        print("No matching compound (robinhood_chain/base) trades found in state file.")
        sys.exit(1)
    run(trades)
