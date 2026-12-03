"""
Patch script: adds a real on-chain pool-depth check to execute_buy_robinhood_chain,
so a buy is sized against what the pool can ACTUALLY absorb, not just whether a
quote exists at all. This closes the exact gap tinfoil#1 exposed on 14 Nov 2026:
the pool held real tokens (11,371 total) but could not fill the tested trade size
at any price tick we probed -- the buy-side check at the time would have accepted
a smaller buy (it only checks "is there a quote", binary), leaving an entry that
may be structurally hard to exit later even though it passed every existing check.

Method: price-impact probe. Quote the REAL requested size, then quote a small
reference size (0.5% of the requested amount, floor 1e14 wei = 0.0001 native ETH)
on the same pool/direction. Compare per-unit price at each size. A big gap between
them means the requested size is eating real depth -- i.e. genuine price impact,
not just "a quote exists". Refuse the buy if implied impact exceeds a hard cap.

This reuses _rhc_quote_exact_input_single exactly as-is (now correctly parsing
the V4Quoter's by-design revert, per the 14 Nov 2026 fix) -- no new RPC method,
no new dependency, same fail-closed posture as the rest of this file: any
missing/unavailable reference quote means "can't verify depth" and the buy is
refused rather than guessed through.
"""
import ast
import sys

PATH = "executor/swap_executor.py"

with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

OLD_CONST = (
    "RHC_BUY_SLIPPAGE_TOLERANCE = 0.20\n"
    "RHC_SELL_SLIPPAGE_TOLERANCE = 0.25  # wider than buy -- a rug-triggered sell needs to land, not get optimal price\n"
)
NEW_CONST = (
    "RHC_BUY_SLIPPAGE_TOLERANCE = 0.20\n"
    "RHC_SELL_SLIPPAGE_TOLERANCE = 0.25  # wider than buy -- a rug-triggered sell needs to land, not get optimal price\n"
    "\n"
    "# ADDED 14 Nov 2026 (Ali, real incident -- tinfoil#1): max allowed price impact on a buy,\n"
    "# measured by comparing the real requested-size quote against a tiny reference-size quote\n"
    "# on the same pool/direction (see _rhc_price_impact_pct). A pool can hold real total\n"
    "# liquidity (tinfoil#1 had 11,371 real tokens in PoolManager) and still not be able to fill\n"
    "# a given trade size without brutal slippage, because Uniswap v4 liquidity is concentrated\n"
    "# at specific price ticks -- total balance across all ticks does not mean fillable depth at\n"
    "# any one tick. 35% is deliberately generous (this is a sniper buying brand-new, genuinely\n"
    "# thin launches on purpose) -- it is a backstop against the cases bad enough that the exit\n"
    "# is structurally compromised before the buy even lands, not a tight market-maker-grade cap.\n"
    "RHC_BUY_MAX_PRICE_IMPACT_PCT = 0.35\n"
    "# Reference size for the price-impact probe: 0.5% of the requested buy, floored at this many\n"
    "# wei (0.0001 native RHC ether) so the probe itself never becomes economically meaningless on\n"
    "# a tiny buy.\n"
    "RHC_BUY_IMPACT_REFERENCE_FLOOR_WEI = 100_000_000_000_000  # 1e14 wei = 0.0001 native ETH\n"
)
if OLD_CONST not in src:
    print("FATAL: constant block not found verbatim -- aborting, no changes written.")
    sys.exit(1)
src = src.replace(OLD_CONST, NEW_CONST, 1)

ANCHOR = "def _rhc_quote_exact_input_single(pool_key: dict, zero_for_one: bool, exact_amount: int) -> Optional[int]:"
if ANCHOR not in src:
    print("FATAL: _rhc_quote_exact_input_single def line not found verbatim -- aborting, no changes written.")
    sys.exit(1)

HELPER = '''

def _rhc_price_impact_pct(pool_key: dict, zero_for_one: bool, exact_amount: int) -> Optional[float]:
    """ADDED 14 Nov 2026 (Ali, real incident -- tinfoil#1, see
    RHC_BUY_MAX_PRICE_IMPACT_PCT's module-level comment for the why).

    Returns the real on-chain price impact of buying exact_amount at this
    pool, as a fraction (0.10 = 10% worse per-unit price than a tiny
    reference trade), or None if it can't be measured (either quote
    unavailable) -- callers must treat None as "depth unknown, refuse",
    the same fail-closed posture _rhc_quote_exact_input_single's own
    callers already use for "no quote at all".

    Method: quote the real requested size and a tiny reference size on
    the SAME pool_key/zero_for_one, then compare out-per-in at each size.
    A real, deep pool gives nearly the same per-unit price at both sizes
    (near-0% impact). A thin pool gives a much worse per-unit price at
    the larger size -- that gap IS the real, on-chain-verified price
    impact, not a guess from total pool balance (which tinfoil#1 proved
    is NOT the same thing -- see executor/swap_executor.py's 14 Nov 2026
    sell-side comment)."""
    if exact_amount <= 0:
        return None
    reference_amount = max(int(exact_amount * 0.005), RHC_BUY_IMPACT_REFERENCE_FLOOR_WEI)
    if reference_amount >= exact_amount:
        return None

    real_quote = _rhc_quote_exact_input_single(pool_key, zero_for_one, exact_amount)
    if real_quote is None or real_quote <= 0:
        return None
    reference_quote = _rhc_quote_exact_input_single(pool_key, zero_for_one, reference_amount)
    if reference_quote is None or reference_quote <= 0:
        return None

    real_price_per_unit = real_quote / exact_amount
    reference_price_per_unit = reference_quote / reference_amount
    if reference_price_per_unit <= 0:
        return None

    impact = 1 - (real_price_per_unit / reference_price_per_unit)
    return max(impact, 0.0)

'''
src = src.replace(ANCHOR, HELPER.strip("\n") + "\n\n\n" + ANCHOR, 1)

OLD_BUY_HOOK = (
    "    why = rhc_round_trip_refusal(amount_in_wei,\n"
    "                                 _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=quoted_out))\n"
    "    if why:\n"
    "        return ExecutionResult(False, f\"refused before buying: {why}\")\n"
    "    amount_out_minimum = int(quoted_out * (1 - RHC_BUY_SLIPPAGE_TOLERANCE))\n"
)
NEW_BUY_HOOK = (
    "    why = rhc_round_trip_refusal(amount_in_wei,\n"
    "                                 _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=quoted_out))\n"
    "    if why:\n"
    "        return ExecutionResult(False, f\"refused before buying: {why}\")\n"
    "\n"
    "    # ADDED 14 Nov 2026 (Ali, real incident -- tinfoil#1): real pool-depth check, not just\n"
    "    # \"a quote exists\". See RHC_BUY_MAX_PRICE_IMPACT_PCT's module-level comment. Fails\n"
    "    # closed exactly like every other pre-buy check in this function: unmeasurable depth\n"
    "    # refuses the buy, it never proceeds on a guess.\n"
    "    impact = _rhc_price_impact_pct(pool_key, zero_for_one=True, exact_amount=amount_in_wei)\n"
    "    if impact is None:\n"
    "        return ExecutionResult(False, \"could not measure real on-chain pool depth for this buy size \"\n"
    "                                       \"-- refusing rather than guess whether it's safely fillable\")\n"
    "    if impact > RHC_BUY_MAX_PRICE_IMPACT_PCT:\n"
    "        return ExecutionResult(False, f\"refused before buying: real price impact {impact * 100:.1f}% \"\n"
    "                                       f\"exceeds the {RHC_BUY_MAX_PRICE_IMPACT_PCT * 100:.0f}% cap -- pool \"\n"
    "                                       f\"cannot absorb this size without severe slippage (thin tick depth, \"\n"
    "                                       f\"not total balance -- see tinfoil#1, 14 Nov 2026)\")\n"
    "\n"
    "    amount_out_minimum = int(quoted_out * (1 - RHC_BUY_SLIPPAGE_TOLERANCE))\n"
)
if OLD_BUY_HOOK not in src:
    print("FATAL: buy-path hook anchor not found verbatim -- aborting, no changes written.")
    sys.exit(1)
src = src.replace(OLD_BUY_HOOK, NEW_BUY_HOOK, 1)

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)

with open(PATH, "r", encoding="utf-8") as f:
    final_src = f.read()
try:
    ast.parse(final_src)
except SyntaxError as exc:
    print(f"FATAL: patched file has a syntax error: {exc}")
    sys.exit(1)

print("OK: constant added, _rhc_price_impact_pct helper added, buy-path hook wired in. Syntax verified.")
