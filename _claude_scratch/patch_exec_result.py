path = "executor/swap_executor.py"
with open(path) as f:
    src = f.read()

old = '''@dataclass
class ExecutionResult:
    ok: bool
    reason: str
    tx_signature: Optional[str] = None
    filled_usd: Optional[float] = None
    filled_amount_tokens: Optional[float] = None  # REAL received quantity, parsed from the
                                                    # confirmed tx -- not the requested/estimated
                                                    # size. This is what moonbag.py's trim ladder
                                                    # needs to compute real sell amounts; without
                                                    # it, check_and_trim() reads amount_tokens=0
                                                    # off the position and every trim is a no-op.'''

new = '''@dataclass
class ExecutionResult:
    ok: bool
    reason: str
    tx_signature: Optional[str] = None
    filled_usd: Optional[float] = None
    filled_amount_tokens: Optional[float] = None  # REAL received quantity, parsed from the
                                                    # confirmed tx -- not the requested/estimated
                                                    # size. This is what moonbag.py's trim ladder
                                                    # needs to compute real sell amounts; without
                                                    # it, check_and_trim() reads amount_tokens=0
                                                    # off the position and every trim is a no-op.
    elapsed_seconds: Optional[float] = None  # 15 Nov 2026 (Ali, explicit instruction -- "we might
                                              # lose the edge" on slow memecoin execution): real
                                              # wall-clock time from "about to submit" to "confirmed/
                                              # failed", measured by each execute_buy_*/execute_sell
                                              # function itself around its real RPC submit+confirm
                                              # work (never includes quote/pricing lookups before the
                                              # tx is built, or anything after the result is returned
                                              # -- this is specifically "how long did the chain take
                                              # to settle this trade", the number that matters for
                                              # whether a memecoin's price has already moved). None
                                              # only if a function returns before ever attempting a
                                              # real submit (e.g. refused by a pre-flight guard).'''

assert old in src, "ExecutionResult anchor not found"
src = src.replace(old, new, 1)

old_log = '''def _log_trade(side: str, chain: str, token: str, result: "ExecutionResult", reason: Optional[str] = None):
    """Feeds the dashboard's Trade History table (Tasks Left #3/#6, Sept 25
    2026) -- called once per real attempted buy/sell right where the
    ExecutionResult is final, success or failure, so the dashboard shows
    what was actually tried, not just what worked. Best-effort: a logging
    failure must never take down a real trade in flight, so this is
    deliberately wrapped and swallows its own errors."""
    try:
        state.log_trade_event(
            side=side, chain=chain, token=token, ok=result.ok, reason=reason or result.reason,
            amount_tokens=result.filled_amount_tokens, usd_amount=result.filled_usd,
            tx_signature=result.tx_signature,
        )
    except Exception:  # noqa: BLE001 -- logging must never break a real trade
        pass'''

new_log = '''def _log_trade(side: str, chain: str, token: str, result: "ExecutionResult", reason: Optional[str] = None):
    """Feeds the dashboard's Trade History table (Tasks Left #3/#6, Sept 25
    2026) -- called once per real attempted buy/sell right where the
    ExecutionResult is final, success or failure, so the dashboard shows
    what was actually tried, not just what worked. Best-effort: a logging
    failure must never take down a real trade in flight, so this is
    deliberately wrapped and swallows its own errors.

    15 Nov 2026: now also passes elapsed_seconds through to the trade log, so the dashboard
    can show REAL submit-to-confirm timing per trade -- see ExecutionResult.elapsed_seconds."""
    try:
        state.log_trade_event(
            side=side, chain=chain, token=token, ok=result.ok, reason=reason or result.reason,
            amount_tokens=result.filled_amount_tokens, usd_amount=result.filled_usd,
            tx_signature=result.tx_signature, elapsed_seconds=result.elapsed_seconds,
        )
    except Exception:  # noqa: BLE001 -- logging must never break a real trade
        pass'''

assert old_log in src, "_log_trade anchor not found"
src = src.replace(old_log, new_log, 1)

with open(path, "w") as f:
    f.write(src)
print("patched ExecutionResult + _log_trade")
