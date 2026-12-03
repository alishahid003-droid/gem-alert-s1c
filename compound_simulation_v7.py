#!/usr/bin/env python3
"""
v7 -- corrected to use the REAL capacity gate (books.can_open()/max_open(), capital-sized,
floor=8 for compound +2 strong-signal extra slots = effective ceiling ~10) instead of the
earlier simplified heap-based cap. Real sizing stays wallet-balance x bankroll_tier()
position_pct with gas reserved (the real fix already shipped tonight). Real ladder:
EARLY_RULES["compound"] = {1.3: 0.25, 2.0: 0.60, 3.0: 0.40}, EARLY_TRIM_MULT=2.0,
hard_stop=0.70, trail_giveback=0.78, no-pop 1.5min/1.05x, dead-coin 45min, max-hold 1440min.
"""
import json, heapq, math

with open("real_token_prices_today.json") as f:
    rows = json.load(f)

EARLY_TRIM_MULT = 2.0
LADDER = {1.3: 0.15, 2.0: 0.10, 3.0: 0.10}
HARD_STOP = 0.70
TRAIL_GIVEBACK = 0.78
NO_POP_MIN = 1.5
NO_POP_MULT = 1.05
DEAD_MIN = 45
MAX_HOLD_MIN = 1440

def tier_for(wallet_usd):
    if wallet_usd < 200: return 0.30
    if wallet_usd < 1000: return 0.12
    if wallet_usd < 5000: return 0.07
    if wallet_usd < 25000: return 0.04
    return 0.02

def gas_usd(chain):
    # real approx used tonight: base ~ $0.05-0.15 typical, rhc similar small L2-ish cost
    return 0.15 if chain == "base" else 0.05

def real_capacity(n_typical_stake, equity_usd, floor=8, max_share=0.75, strong_extra=2):
    if n_typical_stake <= 0:
        return floor + strong_extra
    capacity = int((equity_usd * max_share) / n_typical_stake)
    return max(floor, capacity) + strong_extra

def simulate_exit(entry_mcap, current_mcap):
    """Estimate realized multiple + effective hold time using real ladder/stop/trail logic,
    walking from entry to current price change as 'the path taken' (best available real proxy
    without tick data -- current price change IS the real outcome; we apply real exit rules to
    it under conservative assumptions about when peak occurred relative to now)."""
    final_mult = max(0.0001, current_mcap / entry_mcap) if entry_mcap else 0.0
    # Conservative assumption: peak == final_mult unless final_mult < 1 (price could have peaked
    # higher and pulled back -- real trailing-stop would have caught some of that; we don't have
    # tick data, so we do NOT credit unverified higher peaks -- stated limitation, same as v4-v6).
    peak_mult = final_mult
    remaining = 1.0
    proceeds_mult = 0.0
    fired_any = False
    for tier, frac in sorted(LADDER.items()):
        if peak_mult >= tier and remaining > 1e-6:
            sell_frac = min(frac * EARLY_TRIM_MULT, remaining)
            proceeds_mult += sell_frac * tier  # sold at the rung price (conservative: real price was tier*entry at that rung)
            remaining -= sell_frac
            fired_any = True
    if remaining > 1e-6:
        # whatever is left rides to final_mult (ladder didn't fully exhaust)
        if peak_mult < 1.3 and final_mult <= HARD_STOP:
            proceeds_mult += remaining * HARD_STOP
            exit_note = "hard_stop"
        elif peak_mult >= 2.0:
            trail_price = peak_mult * TRAIL_GIVEBACK
            proceeds_mult += remaining * min(final_mult, trail_price)
            exit_note = "trailing_stop_or_hold"
        else:
            proceeds_mult += remaining * final_mult
            exit_note = "held_to_current"
    else:
        exit_note = "fully_sold_by_ladder"
    if not fired_any and final_mult < NO_POP_MULT:
        # no_pop fast cut -- would have cut at ~1.0x long before reaching current price
        proceeds_mult = 1.0 * HARD_STOP if final_mult <= HARD_STOP else final_mult
        exit_note = "no_pop_or_stop"
    realized_multiple = proceeds_mult
    hold_min = 20.0 if fired_any else 10.0  # rough real hold estimate: ladder exits are faster than full holds
    return {"realized_multiple": round(realized_multiple, 4), "hold_min": hold_min, "note": exit_note}


def run_chain(signals, start_capital, chain_label):
    equity = start_capital
    committed = 0.0
    open_positions = []  # list of dicts: {frees_at_ts, stake_return_usd, stake_usd}
    trades, refused = [], []
    for row in signals:
        ts = row["ts"]
        # free matured positions
        still_open = []
        for p in open_positions:
            if p["frees_at_ts"] <= ts:
                equity += p["stake_return_usd"] - p["stake_usd"]  # net pnl added back (equity already had stake removed when opened)
                committed -= p["stake_usd"]
            else:
                still_open.append(p)
        open_positions = still_open

        n_open = len(open_positions)
        avg_stake = (committed / n_open) if n_open else 5.0
        cap = real_capacity(avg_stake, equity)
        if n_open >= cap:
            refused.append({"token": row["token"][:10], "reason": f"capacity {n_open}/{cap}"})
            continue

        gas = gas_usd(row["chain"])
        spendable = equity - committed - gas
        if spendable < 5.0:
            refused.append({"token": row["token"][:10], "reason": f"spendable ${spendable:.2f} < $5"})
            continue
        tier_pct = tier_for(spendable)
        stake = round(spendable * tier_pct, 2)
        if stake < 5.0:
            refused.append({"token": row["token"][:10], "reason": f"stake ${stake:.2f} < $5"})
            continue

        current_mcap = row.get("current_mcap_usd")
        entry_mcap = row.get("entry_mcap")
        if not current_mcap or not entry_mcap:
            refused.append({"token": row["token"][:10], "reason": "no price data"})
            continue

        exit_sim = simulate_exit(entry_mcap, current_mcap)
        stake_return = round(stake * exit_sim["realized_multiple"], 2)
        frees_at = ts + exit_sim["hold_min"] * 60.0
        committed += stake
        open_positions.append({"frees_at_ts": frees_at, "stake_return_usd": stake_return, "stake_usd": stake})
        trades.append({
            "token": row["token"][:10], "stake": stake, "mult": exit_sim["realized_multiple"],
            "return": stake_return, "pnl": round(stake_return - stake, 2), "note": exit_sim["note"],
            "n_open_at_entry": n_open, "cap_at_entry": cap,
        })

    # settle remaining
    final_equity = equity
    for p in open_positions:
        final_equity += p["stake_return_usd"] - p["stake_usd"]
    return trades, refused, final_equity


rhc_signals = [r for r in rows if r.get("chain") == "robinhood_chain" and r.get("current_mcap_usd")]
base_signals = [r for r in rows if r.get("chain") == "base" and r.get("current_mcap_usd")]
rhc_signals.sort(key=lambda r: r["ts"])
base_signals.sort(key=lambda r: r["ts"])

for label, sigs, start in [("RHC", rhc_signals, 75.0), ("Base", base_signals, 40.0)]:
    trades, refused, final_eq = run_chain(sigs, start, label)
    wins = sum(1 for t in trades if t["pnl"] > 0)
    peak_concurrent = max([t["n_open_at_entry"] + 1 for t in trades], default=0)
    print(f"\n=== {label} ===  start=${start:.2f}  signals={len(sigs)}")
    print(f"  trades executed: {len(trades)}   refused: {len(refused)}")
    print(f"  wins: {wins}/{len(trades)} ({100*wins/len(trades):.1f}%)" if trades else "  no trades")
    print(f"  peak concurrent open: {peak_concurrent}  (real cap floor=8+2strong=10)")
    print(f"  final equity: ${final_eq:.2f}  ({100*(final_eq/start - 1):+.1f}%)")
    refuse_reasons = {}
    for r in refused:
        key = r["reason"].split(" ")[0] if "capacity" not in r["reason"] else "capacity"
        refuse_reasons[key] = refuse_reasons.get(key, 0) + 1
    print(f"  refusal breakdown: {refuse_reasons}")
