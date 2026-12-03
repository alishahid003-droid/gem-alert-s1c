path = "executor/position_state.py"
with open(path, "r", encoding="utf-8") as f:
    src = f.read()

old = '''def realized_pnl_summary() -> dict:
    """Sum of pnl_usd across every closed position that has one (a
    position closed without a priceable exit_usd -- e.g. a sell whose
    filled_usd genuinely couldn't be computed -- is excluded from the
    total rather than counted as 0, so the number stays honest)."""
    closed = list_closed_positions(limit=100000)
    priced = [p for p in closed if p.get("pnl_usd") is not None]
    total = sum(p["pnl_usd"] for p in priced)
    wins = sum(1 for p in priced if p["pnl_usd"] > 0)
    return {
        "closed_count": len(closed), "priced_count": len(priced),
        "total_realized_pnl_usd": total, "wins": wins,
        "losses": len(priced) - wins,
    }'''

new = '''def realized_pnl_summary() -> dict:
    """Sum of pnl_usd across every closed position that has one (a
    position closed without a priceable exit_usd -- e.g. a sell whose
    filled_usd genuinely couldn't be computed -- is excluded from the
    total rather than counted as 0, so the number stays honest)."""
    closed = list_closed_positions(limit=100000)
    priced = [p for p in closed if p.get("pnl_usd") is not None]
    total = sum(p["pnl_usd"] for p in priced)
    wins = sum(1 for p in priced if p["pnl_usd"] > 0)
    return {
        "closed_count": len(closed), "priced_count": len(priced),
        "total_realized_pnl_usd": total, "wins": wins,
        "losses": len(priced) - wins,
    }


def _signal_of(pos: dict) -> Optional[str]:
    """The signal classification a closed position fired under -- looks across every stage
    this position ever recorded (stage1, stage2, ...) and returns the first one with a
    signal tag, since a position only ever has one real signal story even if both stages
    fired. Positions recorded before the `signal` field existed (15 Nov 2026) have none --
    those are correctly excluded from real_signal_allowed()'s sample, not miscounted as a
    signal-less entry, since this function is only ever called with a specific signal filter."""
    for s in (pos.get("stages") or {}).values():
        if s.get("signal"):
            return s["signal"]
    return None


def real_signal_allowed(signal: Optional[str], chain: Optional[str] = None,
                         min_trades: Optional[int] = None, min_win_rate: Optional[float] = None) -> tuple:
    """15 Nov 2026 (Ali, explicit instruction -- real win-rate gate to replace
    paper_ledger.signal_allowed()): mirrors that function's exact logic (too little real data ->
    allowed; enough data with a losing win rate or non-positive expectancy -> refused) but reads
    REAL, priced, closed positions from this module instead of paper_ledger's simulated rows.
    This exists because signal_allowed() was a genuine safety gate, not cosmetic bookkeeping --
    it kept a signal type's real buys paper-only until its OWN track record proved it, and simply
    deleting it (rather than replacing it with a real-data equivalent) would silently remove that
    protection the moment paper trading stops for a chain. chain=None checks the signal across
    every chain combined (matches signal_allowed()'s own chain-blind behavior); pass chain= to
    scope the verdict to one chain's real track record specifically, which is the more honest
    read once a signal's real behavior can differ meaningfully by chain.

    Defaults (MIN_TRADES_FOR_VERDICT/MIN_SIGNAL_WIN_RATE) are read fresh from the same env vars
    paper_ledger.min_trades_for_verdict()/min_signal_win_rate() use, so one knob tunes both the
    paper and real versions of this gate identically unless a caller overrides it here."""
    import os
    if not signal:
        return True, "no signal"
    if min_trades is None:
        try:
            min_trades = int(os.environ.get("MIN_TRADES_FOR_VERDICT", "20"))
        except ValueError:
            min_trades = 20
    if min_win_rate is None:
        try:
            min_win_rate = float(os.environ.get("MIN_SIGNAL_WIN_RATE", "0.5"))
        except ValueError:
            min_win_rate = 0.5
    closed = list_closed_positions(limit=100000)
    rows = [p for p in closed if p.get("pnl_usd") is not None and _signal_of(p) == signal
            and (chain is None or p.get("chain") == chain)]
    n = len(rows)
    if n < min_trades:
        return True, f"{signal}: {n} real trades so far (verdict at {min_trades})"
    wins = sum(1 for p in rows if p["pnl_usd"] > 0)
    win_rate = wins / n
    # pnl_pct per row: pnl_usd / the real cost basis (total_usd) -- real records don't store a
    # pct directly the way paper rows do, so it's derived here the same way exit_rules/moonbag
    # already express real returns as a fraction of cost.
    pct_rows = [p["pnl_usd"] / p["total_usd"] * 100 for p in rows if p.get("total_usd")]
    expectancy_pct = sum(pct_rows) / len(pct_rows) if pct_rows else 0.0
    if win_rate < min_win_rate or expectancy_pct <= 0:
        return False, (f"{signal} real record {wins}/{n} wins ({win_rate * 100:.0f}%, "
                       f"expectancy {expectancy_pct:+.1f}%) below the {min_win_rate * 100:.0f}% bar")
    return True, f"{signal} real win rate {win_rate * 100:.0f}% over {n}"'''

assert old in src
src = src.replace(old, new, 1)
with open(path, "w", encoding="utf-8") as f:
    f.write(src)
print("OK")
