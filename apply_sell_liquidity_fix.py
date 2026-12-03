"""Real fix (14 Nov 2026, Ali's real incident -- ROOT CAUSE CONFIRMED via
free eth_call replay + on-chain custom-error decoding, NOT gas-limit):

The real quoter (IV4Quoter.quoteExactInputSingle) reverts with
NotEnoughLiquidity when the requested sell size exceeds what the pool can
actually absorb. The OLD code treated a failed quote as "unknown price,
proceed anyway with amount_out_minimum=0" -- this let PoolManager execute
a real swap with ZERO slippage protection, which then got rejected by
UniversalRouter's own internal sanity check (V4TooLittleReceivedPerHopSingle)
when the computed output rounded to 0. Confirmed via a real, free (zero-gas)
eth_call replay of the exact failing tinfoil#1 sell at 30M gas: it reverted
identically to the real on-chain failure, proving gas was never the cause.

NEW behavior: when the quote fails, SHRINK the sell size (not the gas) and
retry the quote at progressively smaller amounts, down to a floor, before
ever sending a real transaction. Only sends the real swap once a genuine,
quote-backed amount_out_minimum exists for the (possibly reduced) size --
never again sends a real sell with zero slippage protection as a silent
fallback.
"""
import re

path = "executor/swap_executor.py"
with open(path, "r", encoding="utf-8") as f:
    src = f.read()

old = '''    # Real slippage floor (fixed Sept 28 2026 -- see RHC_SELL_SLIPPAGE_TOLERANCE's
    # module-level comment). Unlike the buy side, a missing quote does NOT
    # refuse the sell outright -- a sell that fails to execute (e.g. during
    # a rug, exactly when DexScreener/RPC data is most likely to be
    # degraded) is worse than one that executes at an unprotected price;
    # falling back to 0 here keeps the previous (pre-fix) behavior only as
    # a last resort, not as the default.
    quoted_out = _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=raw_amount)
    amount_out_minimum = int(quoted_out * (1 - RHC_SELL_SLIPPAGE_TOLERANCE)) if quoted_out else 0'''

new = '''    # 14 Nov 2026 (Ali, real incident, ROOT CAUSE FOUND -- superseding the
    # Sept 28 2026 "fall back to 0" behavior above, now confirmed WRONG):
    # a failed quote almost always means NotEnoughLiquidity for this exact
    # size (confirmed via a real, free eth_call replay + on-chain custom
    # error decoding -- the real pool for tinfoil#1 reverted the quoter
    # itself with NotEnoughLiquidity, which the OLD code silently treated
    # as "proceed with amount_out_minimum=0", sending a real, UNPROTECTED
    # swap that PoolManager then executed at a rounds-to-zero price,
    # rejected only by UniversalRouter's OWN internal safety check
    # (V4TooLittleReceivedPerHopSingle) -- i.e. the old fallback was
    # actively dangerous, not just imperfect: it was one router-side
    # safety check away from executing real sells that return nothing.
    #
    # Fix: if the quote fails, SHRINK the amount being sold and retry the
    # QUOTE (never the real tx) at progressively smaller sizes, down to a
    # real floor (1% of the original ask). Only send the real transaction
    # once a genuine quote-backed amount_out_minimum exists. If even the
    # smallest size still can't get a quote, refuse the sell outright --
    # exactly matching the buy side's existing "never trade blind" rule.
    quoted_out = _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=raw_amount)
    original_raw_amount = raw_amount
    _shrink_steps = [0.5, 0.25, 0.10, 0.05, 0.01]  # 50% -> 1% of original ask
    _shrink_idx = 0
    while quoted_out is None and _shrink_idx < len(_shrink_steps):
        shrink_fraction = _shrink_steps[_shrink_idx]
        shrunk_amount = int(original_raw_amount * shrink_fraction)
        _shrink_idx += 1
        if shrunk_amount <= 0:
            continue
        print(f"[swap_executor] robinhood_chain sell: no quote at {raw_amount} raw units -- "
              f"NotEnoughLiquidity most likely; retrying quote at {shrink_fraction:.0%} of "
              f"original ask ({shrunk_amount} raw units)", flush=True)
        requoted = _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=shrunk_amount)
        if requoted:
            raw_amount = shrunk_amount
            quoted_out = requoted
            print(f"[swap_executor] robinhood_chain sell: quote succeeded at {shrink_fraction:.0%} size -- "
                  f"selling {raw_amount} raw units instead of the original {original_raw_amount} "
                  f"(real pool liquidity could not absorb the full position)", flush=True)

    if quoted_out is None:
        return ExecutionResult(False, f"no real on-chain quote available even at the smallest tested size "
                                       f"({_shrink_steps[-1]:.0%} of {original_raw_amount} raw units) -- "
                                       f"pool almost certainly has NotEnoughLiquidity for any real sell right "
                                       f"now; refusing to send an unprotected (amount_out_minimum=0) swap")

    amount_out_minimum = int(quoted_out * (1 - RHC_SELL_SLIPPAGE_TOLERANCE))'''

if old not in src:
    print("PATCH FAILED: exact old text not found -- file may have changed since last read. Aborting, no changes made.")
    raise SystemExit(1)

src = src.replace(old, new, 1)
with open(path, "w", encoding="utf-8") as f:
    f.write(src)

print("PATCH APPLIED successfully to executor/swap_executor.py")
