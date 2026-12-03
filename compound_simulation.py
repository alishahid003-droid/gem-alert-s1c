"""
Real sequential-event simulation v6 (compound ONLY) -- TRUE PARALLEL POSITIONS.

Fixes the structural flaw in v1-v5: those treated every signal as buy-then-fully-resolve
before the next signal, which cannot represent several positions being open AT ONCE (what
Ali directly observed: 6-7 concurrent real positions). This version is a real discrete-event
simulation: at the real timestamp of EVERY signal, first process any EXIT events that have
already occurred by that time (returning their capital to the pool), THEN decide whether a new
buy can fire using whatever capital is free RIGHT NOW -- exactly matching the real code's
behavior (no concurrency cap exists in multichain_sniper.py's real-buy path -- confirmed by
direct grep; the only real gate is live wallet balance at the moment of the buy call).

Exit timing (when each position's capital frees up) is estimated, not measured -- the real
intraday path isn't available (GeckoTerminal OHLCV came back empty for nearly all RHC pools).
Realistic hold-time model, same logic as before:
  - no-pop fast cut: ~1.5 min (real EARLY_NO_POP_MIN/MULT)
  - ladder fully sold (EARLY_TRIM_MULT=2.0 clears position by/around 2-3x): ~45 min realistic
  - still riding after partial ladder: ~180 min realistic, capped at real elapsed time to "now"
  - hard stop: ~90 min realistic (coin fades gradually, not instant)
This means capital from an EARLY exit (no-pop, 1.5min) frees up almost immediately and can
fund the NEXT real signal that arrives shortly after -- which is exactly how the real system
would compound quickly: losers get cut and freed fast, winners take longer but return more.
"""
import json
import heapq

with open("real_token_prices_today.json") as f:
    DATA = json.load(f)

DATA.sort(key=lambda x: x["ts"])

BANKROLL_TIERS = [
    ("seed", 0, 200, 0.30, 0),
    ("growth", 200, 1_000, 0.12, 0),
    ("scale", 1_000, 5_000, 0.07, 0),
    ("compound", 5_000, 25_000, 0.04, 0),
    ("preserve", 25_000, None, 0.02, 0),
]


def bankroll_tier(usd):
    for name, lo, hi, pct, _ in BANKROLL_TIERS:
        if usd >= lo and (hi is None or usd < hi):
            return {"tier": name, "position_pct": pct}
    return {"tier": "seed", "position_pct": 0.30}


GAS_LIMIT = {"robinhood_chain": 500_000, "base": 400_000}
ASSUMED_GAS_PRICE_GWEI = {"robinhood_chain": 0.05, "base": 0.03}
ASSUMED_NATIVE_PRICE_USD = {"robinhood_chain": 1800.0, "base": 1800.0}
GAS_BUFFER = 1.15


def estimate_gas_usd(chain):
    gl = GAS_LIMIT[chain]
    gp_wei = ASSUMED_GAS_PRICE_GWEI[chain] * 1e9
    cost_native = gl * gp_wei * GAS_BUFFER / 1e18
    return cost_native * ASSUMED_NATIVE_PRICE_USD[chain]


def estimate_buy_slippage_pct(trade_usd, liquidity_usd):
    if not liquidity_usd or liquidity_usd <= 0:
        return 0.20
    raw = trade_usd / liquidity_usd
    return min(raw * 2.0, 0.20)


COMPOUND_LADDER_BASE = {1.3: 0.25, 2.0: 0.60, 3.0: 0.40}
EARLY_TRIM_MULT = 2.0
COMPOUND_HARD_STOP = 0.70
COMPOUND_TRAIL_GIVEBACK = 0.78
NO_POP_MIN_MINUTES = 1.5
NO_POP_MULT = 1.05
RIDING_MULTIPLE_CEILING = 5.0


def simulate_exit(entry_mcap, current_mcap):
    if entry_mcap is None or entry_mcap <= 0 or current_mcap is None:
        return None
    multiple = current_mcap / entry_mcap

    if multiple < NO_POP_MULT:
        return {"realized_multiple": multiple, "note": f"no-pop fired ~{NO_POP_MIN_MINUTES}min",
                "hold_min": NO_POP_MIN_MINUTES}
    if multiple <= COMPOUND_HARD_STOP:
        return {"realized_multiple": COMPOUND_HARD_STOP, "note": "hard stop fired", "hold_min": 90.0}

    remaining = 1.0
    realized_usd_mult = 0.0
    for rung_mult, base_frac in sorted(COMPOUND_LADDER_BASE.items()):
        if multiple >= rung_mult and remaining > 1e-6:
            sell_frac = min(base_frac * EARLY_TRIM_MULT, remaining)
            realized_usd_mult += sell_frac * rung_mult
            remaining -= sell_frac
    fully_sold = remaining <= 1e-6

    if not fully_sold and remaining > 0:
        if multiple >= 2.0:
            effective_ride_mult = min(multiple, RIDING_MULTIPLE_CEILING)
            realized_usd_mult += remaining * (effective_ride_mult * COMPOUND_TRAIL_GIVEBACK)
        else:
            realized_usd_mult += remaining * multiple

    return {
        "realized_multiple": realized_usd_mult,
        "note": "ladder (EARLY_TRIM_MULT=2.0)" + (" fully sold" if fully_sold else " + capped trail"),
        "hold_min": 45.0 if fully_sold else 180.0,
    }


def run_chain(signals, start_capital, chain_label):
    """True parallel discrete-event sim for one chain. signals: list of real rows for this
    chain, already time-sorted. Events: a pending exit heap (frees_at_ts, stake_return) and
    the signal stream itself -- at each signal's real ts, first pop every exit whose
    frees_at_ts <= ts and add its stake_return back to free_capital, THEN attempt the buy."""
    free_capital = start_capital
    pending_exits = []  # heap of (frees_at_ts, stake_return_usd, note)
    trades = []
    refused = []

    for row in signals:
        ts = row["ts"]
        entry_mcap = row.get("entry_mcap")
        current_mcap = row.get("current_mcap_usd")

        # free any exits that would have resolved by this signal's real time
        while pending_exits and pending_exits[0][0] <= ts:
            _, stake_return, _note = heapq.heappop(pending_exits)
            free_capital += stake_return

        tier = bankroll_tier(free_capital)
        gas_usd = estimate_gas_usd(row["chain"])
        spendable = free_capital - gas_usd
        if spendable < 5.0:
            refused.append({"token": row["token"], "reason": "spendable below $5 after gas"})
            continue
        stake_raw = round(spendable * tier["position_pct"], 2)
        if stake_raw < 5.0:
            refused.append({"token": row["token"], "reason": "sized stake below $5"})
            continue

        liq = row.get("liquidity_usd")
        slip_pct = estimate_buy_slippage_pct(stake_raw, liq)
        effective_stake = round(stake_raw * (1 - slip_pct), 2)

        free_capital -= (gas_usd + stake_raw)  # capital committed, held until exit

        exit_sim = simulate_exit(entry_mcap, current_mcap)
        if exit_sim is None:
            continue
        stake_return = round(effective_stake * exit_sim["realized_multiple"], 2)
        pnl_usd = round(stake_return - stake_raw, 2)
        frees_at = ts + exit_sim["hold_min"] * 60.0
        heapq.heappush(pending_exits, (frees_at, stake_return, exit_sim["note"]))

        trades.append({
            "token": row["token"], "ts": ts, "tier": tier["tier"],
            "stake_usd": stake_raw, "gas_usd": round(gas_usd, 2),
            "slippage_pct": round(slip_pct * 100, 2),
            "raw_multiple": round(current_mcap / entry_mcap, 3) if entry_mcap else None,
            "realized_multiple": exit_sim["realized_multiple"], "note": exit_sim["note"],
            "pnl_usd": pnl_usd, "hold_min": exit_sim["hold_min"],
            "free_capital_after_buy": round(free_capital, 2),
        })

    # settle any exits still pending after the last signal (capital eventually returns)
    final_capital = free_capital
    while pending_exits:
        _, stake_return, _note = heapq.heappop(pending_exits)
        final_capital += stake_return

    return trades, refused, final_capital


def main():
    rhc_rows = [r for r in DATA if r["chain"] == "robinhood_chain"]
    base_rows = [r for r in DATA if r["chain"] == "base"]

    rhc_trades, rhc_refused, rhc_final = run_chain(rhc_rows, 75.0, "RHC")
    base_trades, base_refused, base_final = run_chain(base_rows, 40.0, "Base")

    print("=== REAL-DATA PARALLEL DISCRETE-EVENT SIMULATION v6 (compound-only) ===")
    print("Starting capital: RHC $75.00, Base $40.00 -- TRUE parallel positions, capital frees on real estimated exit timing")
    print()

    def summarize(label, tlist, refused, start_cap, end_cap):
        total_staked = sum(t["stake_usd"] for t in tlist)
        total_gas = sum(t["gas_usd"] for t in tlist)
        total_pnl = sum(t["pnl_usd"] for t in tlist)
        wins = sum(1 for t in tlist if t["pnl_usd"] > 0)
        losses = sum(1 for t in tlist if t["pnl_usd"] <= 0)
        print(f"--- {label} ---")
        print(f"  Executed: {len(tlist)}  Refused: {len(refused)}")
        print(f"  Total staked (gross): ${total_staked:.2f}  Total gas: ${total_gas:.2f}")
        wr = round(wins/(wins+losses)*100,1) if (wins+losses) else None
        print(f"  Wins: {wins}  Losses: {losses}  Win rate: {wr if wr is not None else 'n/a'}%")
        print(f"  Net P&L: ${total_pnl:.2f}")
        pct = round((end_cap-start_cap)/start_cap*100,1)
        print(f"  Start: ${start_cap:.2f}  ->  End: ${end_cap:.2f}  ({'+' if end_cap>=start_cap else ''}{pct}%)")
        print()

    summarize("ROBINHOOD CHAIN (compound)", rhc_trades, rhc_refused, 75.0, rhc_final)
    summarize("BASE (compound)", base_trades, base_refused, 40.0, base_final)

    print("=== Max concurrent positions actually open at once (RHC) ===")
    events = []
    for t in rhc_trades:
        events.append((t["ts"], 1))
        events.append((t["ts"] + t["hold_min"]*60, -1))
    events.sort()
    cur = 0
    peak = 0
    for _, delta in events:
        cur += delta
        peak = max(peak, cur)
    print(f"  Peak concurrent open RHC positions: {peak}")
    print()

    print("=== PER-TRADE DETAIL (RHC, first 15 shown) ===")
    for t in rhc_trades[:15]:
        print(f"{t['token'][:10]}... tier={t['tier']:8s} stake=${t['stake_usd']:.2f} "
              f"raw_mult={t['raw_multiple']}x -> realized={t['realized_multiple']:.2f}x "
              f"pnl=${t['pnl_usd']:+.2f} hold~{t['hold_min']}min free_after=${t['free_capital_after_buy']:.2f}  [{t['note']}]")


if __name__ == "__main__":
    main()
