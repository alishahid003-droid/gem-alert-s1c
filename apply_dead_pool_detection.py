"""
Patch script: adds automatic dead-pool write-off detection to
executor/exit_rules.py -- closes the real gap COCORO and tinfoil#2 exposed
14 Nov 2026 (confirmed via real on-chain balance checks: near-zero real
PoolManager liquidity on both). The existing checks didn't cover this:

  - defensive_sell.py's check_and_defend only fires on a liquidity DROP
    between two consecutive polls -- a pool that was ALREADY near-dead the
    first time this executor ever saw it has no "drop" to detect (nothing
    to fall FROM).
  - exit_rules.py's own time_stop only watches price/mcap multiple vs
    age -- a dead pool's LAST reported price can sit flat/stale for a long
    time even with zero real sellable liquidity, so time_stop alone
    doesn't reliably catch it either.
  - check_and_exit() already receives liquidity_usd as a parameter but
    only used it for round-trip COST estimation, never as its own exit
    trigger.

Fix: a new "dead_pool" exit type. Fires exit_all when liquidity_usd stays
below a hard floor (DEAD_POOL_LIQUIDITY_FLOOR_USD) for 2 CONSECUTIVE polls
in a row for the SAME open position -- confirmation, not a single bad
reading, same fail-closed-with-confirmation pattern defensive_sell.py
already uses for its own drop detection. A missing/None liquidity reading
never counts toward or resets the streak (an API hiccup shouldn't force a
sell, and shouldn't erase real progress toward detecting a real dead pool
either) -- it's simply skipped for that poll.
"""
import ast
import sys

PATH = "executor/exit_rules.py"

with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

# --- 1. Add the floor/streak constants next to the existing _f-based ones ---
OLD_CONST = 'def time_stop_minutes() -> float:        return _f("TIME_STOP_MINUTES", 90.0)\n'
NEW_CONST = (
    'def time_stop_minutes() -> float:        return _f("TIME_STOP_MINUTES", 90.0)\n'
    '\n'
    '# ADDED 14 Nov 2026 (Ali, real incident -- COCORO/tinfoil#2, confirmed dead/drained\n'
    '# pools via real on-chain balance checks). Below this real USD liquidity level, a\n'
    '# position is treated as practically unsellable regardless of what its last-reported\n'
    '# price/mcap says -- a dead pool can sit at a flat, stale price indefinitely, which\n'
    '# the existing time_stop (price/age based) does not reliably catch.\n'
    'def dead_pool_liquidity_floor_usd() -> float:  return _f("DEAD_POOL_LIQUIDITY_FLOOR_USD", 500.0)\n'
    '# How many CONSECUTIVE polls liquidity must be confirmed below the floor before this\n'
    '# fires -- confirmation, not a single bad/glitched reading, same posture as\n'
    '# defensive_sell.py\'s own liquidity-drop detection.\n'
    'def dead_pool_confirm_polls() -> int:           return int(_f("DEAD_POOL_CONFIRM_POLLS", 2.0))\n'
)
if OLD_CONST not in src:
    print("FATAL: constant anchor not found verbatim -- aborting, no changes written.")
    sys.exit(1)
src = src.replace(OLD_CONST, NEW_CONST, 1)

# --- 2. Add the streak-tracking helper, right before check_and_exit ---
ANCHOR = (
    "def check_and_exit(chain: str, token: str, current_mcap: Optional[float],\n"
    "                   liquidity_usd: Optional[float] = None, now_ts: Optional[float] = None) -> Optional[dict]:\n"
)
if ANCHOR not in src:
    print("FATAL: check_and_exit anchor not found verbatim -- aborting, no changes written.")
    sys.exit(1)

HELPER = '''def _dead_pool_streak_key(chain: str, token: str) -> str:
    return f"exec_dead_pool_streak:{chain}:{token}"


def _update_dead_pool_streak(chain: str, token: str, liquidity_usd: Optional[float]) -> int:
    """Returns the CURRENT consecutive-below-floor streak after accounting
    for this poll's reading. A None/missing reading is skipped entirely --
    it neither advances nor resets the streak (an API hiccup is not
    evidence either way). A reading at/above the floor resets to 0. A
    reading below the floor increments by 1."""
    import state
    key = _dead_pool_streak_key(chain, token)
    if liquidity_usd is None:
        return int(state.get_value(key) or 0)
    if liquidity_usd >= dead_pool_liquidity_floor_usd():
        state.set_value(key, 0)
        return 0
    streak = int(state.get_value(key) or 0) + 1
    state.set_value(key, streak)
    return streak


'''
src = src.replace(ANCHOR, HELPER + ANCHOR, 1)

# --- 3. Wire the check into check_and_exit, right after the price_sanity
#        accept() gate and before the normal evaluate_exit() call. ---
OLD_HOOK = (
    "    if not accept(chain, token, current_mcap):\n"
    "        return None             # data glitch filtered -- never sell on a fake spike or dip\n"
    "    peak = position_state.update_peak_mcap(chain, token, current_mcap)\n"
)
NEW_HOOK = (
    "    if not accept(chain, token, current_mcap):\n"
    "        return None             # data glitch filtered -- never sell on a fake spike or dip\n"
    "\n"
    "    # ADDED 14 Nov 2026 (Ali, real incident -- COCORO/tinfoil#2): dead-pool write-off,\n"
    "    # checked BEFORE the normal price-based exit evaluation below, since a dead pool's\n"
    "    # stale price can otherwise look perfectly fine to evaluate_exit(). Fires exit_all\n"
    "    # only after dead_pool_confirm_polls() CONSECUTIVE confirmed-low readings.\n"
    "    streak = _update_dead_pool_streak(chain, token, liquidity_usd)\n"
    "    if streak >= dead_pool_confirm_polls():\n"
    "        decision = ExitDecision(\"exit_all\", \"dead_pool\",\n"
    "            reason=f\"liquidity stayed under ${dead_pool_liquidity_floor_usd():,.0f} for \"\n"
    "                   f\"{streak} consecutive polls -- writing off as dead/drained rather than \"\n"
    "                   f\"waiting on a stale price (see COCORO/tinfoil#2, 14 Nov 2026)\")\n"
    "        result = swap_executor.execute_sell(chain=chain, token_address=token,\n"
    "                                            amount_tokens=pos[\"amount_tokens\"] * position_state.remaining_pct(chain, token),\n"
    "                                            reason=f\"{decision.exit_type}: {decision.reason}\")\n"
    "        if result.ok:\n"
    "            cost_basis = pos.get(\"total_usd\") or 0\n"
    "            position_state.close_position(chain, token, reason=f\"{decision.exit_type}: {decision.reason}\",\n"
    "                                          exit_usd=result.filled_usd)\n"
    "            if result.filled_usd is not None:\n"
    "                circuit_breaker.record_trade_result(result.filled_usd - cost_basis)\n"
    "        else:\n"
    "            # Dead pool AND the sell itself failed (expected -- that's often exactly WHY\n"
    "            # it's dead): still record the write-off so the position doesn't sit open\n"
    "            # forever looking live when it genuinely cannot be sold. Marked distinctly so\n"
    "            # it's never confused with a real, successful exit at a real price.\n"
    "            position_state.close_position(chain, token,\n"
    "                reason=f\"dead_pool_writeoff_unsold: {decision.reason} (sell attempt failed: {result.reason})\",\n"
    "                exit_usd=0.0)\n"
    "        return {\"chain\": chain, \"token\": token, \"decision\": decision, \"sell_result\": result}\n"
    "\n"
    "    peak = position_state.update_peak_mcap(chain, token, current_mcap)\n"
)
if OLD_HOOK not in src:
    print("FATAL: check_and_exit hook anchor not found verbatim -- aborting, no changes written.")
    sys.exit(1)
src = src.replace(OLD_HOOK, NEW_HOOK, 1)

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)

with open(PATH, "r", encoding="utf-8") as f:
    final_src = f.read()
try:
    ast.parse(final_src)
except SyntaxError as exc:
    print(f"FATAL: patched file has a syntax error: {exc}")
    sys.exit(1)

print("OK: dead-pool detection added to exit_rules.py. Syntax verified.")
