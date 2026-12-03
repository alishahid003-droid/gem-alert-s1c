"""
Fill-realism model: fill-probability/rejection + failed-transaction simulation,
layered ON TOP of the existing estimate_round_trip_cost_pct() slippage/fee model
in executor/compound_scalper.py (that model is unchanged -- it already handles
the "what does a successful fill cost" question honestly; this module answers
the separate question "would this trade have filled/landed on-chain at all").

SCOPE (Ali, 9 Nov 2026): Solana excluded -- not trading right now. Applies only
to robinhood_chain + base, the two chains going live.

STANDALONE/OFFLINE ONLY -- confirmed with Ali 9 Nov 2026: "just for testing
purposes, to have a realistic estimate, not part of our actual system." This
module is NOT imported by paper_ledger.py, compound_scalper.py, the dashboard,
or anything else live. Run realism_check.py on demand for a report; nothing
here changes live paper-trading behavior.

WHY THIS EXISTS: paper trading today assumes every signal that passes the entry
filter gets filled, at the exact signal-time mcap, with zero chance of failure.
Real on-chain execution has three failure modes paper trading currently can't
see at all:
  1. Liquidity too thin to fill the intended size without the trade being
     economically pointless or practically unfillable (beyond what the cost
     model already prices in as "expensive" -- this is "would not happen").
  2. The pool moves/rugs in the gap between signal and execution (real swaps
     take seconds; paper trading is instantaneous).
  3. The transaction itself reverts on-chain (slippage tolerance exceeded,
     front-run, insufficient liquidity at broadcast time, RPC/network
     failure) -- a real, measured phenomenon on EVM DEXes, not a maybe.

HONESTY FLAG, same posture as compound_scalper.py's own cost model: these
rejection/failure rates are calibrated estimates from this chain's
characteristics, not measured from this system's own live fills (no real
capital has traded yet). They are deliberately conservative (biased toward
MORE rejection/failure, not less) so paper PnL does not overstate what real
execution would achieve. Replace with measured values once real fills exist.
"""
from __future__ import annotations
import random
from typing import Optional

FILL_REALISM_CHAINS = {"robinhood_chain", "base"}

HARD_REJECT_RATIO = 0.08
SOFT_REJECT_START = 0.02


def _liquidity_fill_check(position_usd: float, liquidity_usd: Optional[float], rng: random.Random) -> Optional[str]:
    if not liquidity_usd or liquidity_usd <= 0:
        return "unknown liquidity (simulated 15% reject)" if rng.random() < 0.15 else None
    ratio = position_usd / liquidity_usd
    if ratio >= HARD_REJECT_RATIO:
        return f"position is {ratio*100:.1f}% of pool liquidity (>= {HARD_REJECT_RATIO*100:.0f}% hard-reject floor)"
    if ratio > SOFT_REJECT_START:
        span = HARD_REJECT_RATIO - SOFT_REJECT_START
        reject_p = 0.70 * (ratio - SOFT_REJECT_START) / span
        if rng.random() < reject_p:
            return f"probabilistic liquidity-depth reject ({reject_p*100:.0f}% chance at {ratio*100:.1f}% of pool)"
    return None


BASE_TX_FAILURE_PCT = {
    "robinhood_chain": 0.04,
    "base": 0.03,
}

FAST_ENTRY_AGE_MIN_THRESHOLD = 2.0
FAST_ENTRY_FAILURE_MULTIPLIER = 1.8


def _tx_failure_check(chain: str, age_min: Optional[float], rng: random.Random) -> Optional[str]:
    base = BASE_TX_FAILURE_PCT.get(chain, 0.05)
    if age_min is not None and age_min <= FAST_ENTRY_AGE_MIN_THRESHOLD:
        base *= FAST_ENTRY_FAILURE_MULTIPLIER
    if rng.random() < base:
        return f"simulated on-chain tx failure/revert ({base*100:.1f}% chance, age_min={age_min})"
    return None


def should_fill(chain: str, position_usd: float, liquidity_usd: Optional[float],
                 age_min: Optional[float] = None, seed: Optional[int] = None) -> dict:
    if chain not in FILL_REALISM_CHAINS:
        return {"fill": True}

    rng = random.Random(seed) if seed is not None else random.Random()

    reason = _liquidity_fill_check(position_usd, liquidity_usd, rng)
    if reason:
        return {"fill": False, "reason": f"liquidity: {reason}"}

    reason = _tx_failure_check(chain, age_min, rng)
    if reason:
        return {"fill": False, "reason": f"execution: {reason}"}

    return {"fill": True}


def realistic_cost_pct(base_cost_pct: float, position_usd: float,
                        liquidity_usd: Optional[float], rng: Optional[random.Random] = None) -> float:
    """Randomized cost_pct centered on base_cost_pct (existing deterministic
    estimate from compound_scalper.py), spread widening with thinner liquidity."""
    rng = rng or random.Random()
    if not liquidity_usd or liquidity_usd <= 0:
        spread = 0.08
    else:
        ratio = position_usd / liquidity_usd
        spread = 0.02 + min(ratio / HARD_REJECT_RATIO, 1.0) * 0.08
    jittered = rng.triangular(max(0.0, base_cost_pct - spread), base_cost_pct + spread * 1.5, base_cost_pct)
    return max(0.0, jittered)
