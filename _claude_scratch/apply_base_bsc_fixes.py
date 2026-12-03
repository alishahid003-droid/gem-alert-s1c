"""
Patch script, 14 Nov 2026 (Ali, explicit go-ahead): fixes 3 of the 4 open
Base/BSC items from tonight's audit, all previously confirmed by Ali:

1. Base sell gas limit: 250k (shared _sign_and_send_evm_tx default) -> explicit
   2_500_000 on BOTH the approve() and swap() calls in _sell_base, matching
   RHC's proven real-world limit (RHC needed exactly this after a real
   gas-hungry token call failed at a lower limit tonight).

2. Base sell fallback: amount_out_min=0-if-no-quote -> shrink-and-retry the
   QUOTE down to 1% of the original ask, refuse the sell outright only if
   even the smallest size can't get a quote. Exact same shape as RHC's
   already-fixed sell path (see swap_executor.py ~line 1730), adapted for
   Uniswap V2's clean getAmountsOut (no revert-decoding needed, unlike V4).

3. BSC sell fallback: identical fix to #2, same reasoning, same shape.

(Item 4 -- live-testing Base's RPC pool -- is a live run, not a code
change, handled separately by test_base_rpc_pool.py.)
"""
import ast
import sys

PATH = "executor/swap_executor.py"

with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

# --- 1. Base sell gas limit: explicit 2.5M on both approve and swap calls ---
OLD_BASE_APPROVE = '        approve_result = _sign_and_send_evm_tx("base", BASE_CHAIN_ID, account, token_checksum, 0, approve_calldata)'
NEW_BASE_APPROVE = '        approve_result = _sign_and_send_evm_tx("base", BASE_CHAIN_ID, account, token_checksum, 0, approve_calldata,\n                                                     gas=2_500_000)  # ADDED 14 Nov 2026 (Ali): matches RHC\'s\n                                                     # proven real-world limit -- Base sells into the same\n                                                     # class of untrusted, fee-on-transfer-capable tokens as\n                                                     # RHC, and the shared helper\'s 250k default was never\n                                                     # live-tested against one.'
if OLD_BASE_APPROVE not in src:
    print("FATAL: Base approve() call site not found verbatim -- aborting, no changes written.")
    sys.exit(1)
src = src.replace(OLD_BASE_APPROVE, NEW_BASE_APPROVE, 1)

OLD_BASE_SWAP = '    swap_result = _sign_and_send_evm_tx("base", BASE_CHAIN_ID, account, router_addr, 0, swap_calldata)'
NEW_BASE_SWAP = '    swap_result = _sign_and_send_evm_tx("base", BASE_CHAIN_ID, account, router_addr, 0, swap_calldata,\n                                           gas=2_500_000)  # ADDED 14 Nov 2026 (Ali): see approve() call above'
if OLD_BASE_SWAP not in src:
    print("FATAL: Base swap() call site not found verbatim -- aborting, no changes written.")
    sys.exit(1)
src = src.replace(OLD_BASE_SWAP, NEW_BASE_SWAP, 1)

# --- 2. Base sell fallback: shrink-and-retry instead of amount_out_min=0 ---
OLD_BASE_FALLBACK = '''    filled_usd = None
    amount_out_min = 0  # falls back to 0 only if the quote itself is unavailable -- same reasoning as
                         # BSC/RHC's sell paths: a sell that fails to execute (e.g. during a rug, exactly
                         # when this call is most likely to be degraded) is worse than one that executes
                         # unprotected.
    try:
        eth_out_wei = _base_get_amounts_out(router, raw_amount, [token_checksum, Web3.to_checksum_address(WETH_BASE)])
        if eth_out_wei:
            amount_out_min = int(eth_out_wei * (1 - BASE_SELL_SLIPPAGE_TOLERANCE))
            eth_price = _eth_price_usd()
            if eth_price:
                filled_usd = (eth_out_wei / 10**18) * eth_price
    except Exception:  # noqa: BLE001 -- pricing must never block a real sell
        filled_usd = None
'''
NEW_BASE_FALLBACK = '''    # FIXED 14 Nov 2026 (Ali, explicit go-ahead, same root cause as RHC's sell path):
    # the OLD amount_out_min=0 fallback let a sell proceed UNPROTECTED whenever the
    # quote failed -- exactly the dangerous pattern that caused tonight's real RHC
    # losses, just reached via a different mechanism (V2's quote simply failing/no
    # answer, vs V4's revert-hides-the-real-answer). Fix: shrink the amount and
    # retry the QUOTE (never the real tx) down to 1% of the original ask; refuse
    # the sell outright if even the smallest size can't get a quote. Mirrors
    # RHC's sell path exactly (see swap_executor.py's robinhood_chain sell, ~line 1730).
    weth_checksum_sell = Web3.to_checksum_address(WETH_BASE)
    eth_out_wei = _base_get_amounts_out(router, raw_amount, [token_checksum, weth_checksum_sell])
    original_raw_amount = raw_amount
    _shrink_steps = [0.5, 0.25, 0.10, 0.05, 0.01]  # 50% -> 1% of original ask
    _shrink_idx = 0
    while not eth_out_wei and _shrink_idx < len(_shrink_steps):
        shrink_fraction = _shrink_steps[_shrink_idx]
        shrunk_amount = int(original_raw_amount * shrink_fraction)
        _shrink_idx += 1
        if shrunk_amount <= 0:
            continue
        print(f"[swap_executor] base sell: no quote at {raw_amount} raw units -- "
              f"retrying quote at {shrink_fraction:.0%} of original ask ({shrunk_amount} raw units)", flush=True)
        requoted = _base_get_amounts_out(router, shrunk_amount, [token_checksum, weth_checksum_sell])
        if requoted:
            raw_amount = shrunk_amount
            eth_out_wei = requoted
            print(f"[swap_executor] base sell: quote succeeded at {shrink_fraction:.0%} size -- "
                  f"selling {raw_amount} raw units instead of the original {original_raw_amount}", flush=True)

    if not eth_out_wei:
        return ExecutionResult(False, f"no real on-chain quote available even at the smallest tested size "
                                       f"({_shrink_steps[-1]:.0%} of {original_raw_amount} raw units) -- "
                                       f"refusing to send an unprotected (amount_out_min=0) swap")

    amount_out_min = int(eth_out_wei * (1 - BASE_SELL_SLIPPAGE_TOLERANCE))
    filled_usd = None
    try:
        eth_price = _eth_price_usd()
        if eth_price:
            filled_usd = (eth_out_wei / 10**18) * eth_price
    except Exception:  # noqa: BLE001 -- pricing must never block a real sell
        filled_usd = None
'''
if OLD_BASE_FALLBACK not in src:
    print("FATAL: Base sell-fallback block not found verbatim -- aborting, no changes written.")
    sys.exit(1)
src = src.replace(OLD_BASE_FALLBACK, NEW_BASE_FALLBACK, 1)

# --- 3. BSC sell fallback: identical fix ---
OLD_BSC_FALLBACK = '''    filled_usd = None
    amount_out_min = 0  # falls back to 0 only if the quote itself is unavailable -- a sell that fails
                         # to execute (e.g. during a rug, exactly when this call is most likely to be
                         # degraded) is worse than one that executes unprotected; see the RHC sell path's
                         # identical reasoning.
    try:
        bnb_out_wei = _bsc_get_amounts_out(router, raw_amount, [token_checksum, Web3.to_checksum_address(WBNB_BSC)])
        if bnb_out_wei:
            amount_out_min = int(bnb_out_wei * (1 - BSC_SELL_SLIPPAGE_TOLERANCE))
            bnb_price = _bnb_price_usd()
            if bnb_price:
                filled_usd = (bnb_out_wei / 10**18) * bnb_price
    except Exception:  # noqa: BLE001 -- pricing must never block a real sell
        filled_usd = None
'''
NEW_BSC_FALLBACK = '''    # FIXED 14 Nov 2026 (Ali, explicit go-ahead): identical fix to Base's sell path
    # (see _sell_base's matching comment) -- shrink-and-retry the quote instead of
    # falling back to an unprotected amount_out_min=0 swap.
    wbnb_checksum_sell = Web3.to_checksum_address(WBNB_BSC)
    bnb_out_wei = _bsc_get_amounts_out(router, raw_amount, [token_checksum, wbnb_checksum_sell])
    original_raw_amount = raw_amount
    _shrink_steps = [0.5, 0.25, 0.10, 0.05, 0.01]  # 50% -> 1% of original ask
    _shrink_idx = 0
    while not bnb_out_wei and _shrink_idx < len(_shrink_steps):
        shrink_fraction = _shrink_steps[_shrink_idx]
        shrunk_amount = int(original_raw_amount * shrink_fraction)
        _shrink_idx += 1
        if shrunk_amount <= 0:
            continue
        print(f"[swap_executor] bsc sell: no quote at {raw_amount} raw units -- "
              f"retrying quote at {shrink_fraction:.0%} of original ask ({shrunk_amount} raw units)", flush=True)
        requoted = _bsc_get_amounts_out(router, shrunk_amount, [token_checksum, wbnb_checksum_sell])
        if requoted:
            raw_amount = shrunk_amount
            bnb_out_wei = requoted
            print(f"[swap_executor] bsc sell: quote succeeded at {shrink_fraction:.0%} size -- "
                  f"selling {raw_amount} raw units instead of the original {original_raw_amount}", flush=True)

    if not bnb_out_wei:
        return ExecutionResult(False, f"no real on-chain quote available even at the smallest tested size "
                                       f"({_shrink_steps[-1]:.0%} of {original_raw_amount} raw units) -- "
                                       f"refusing to send an unprotected (amount_out_min=0) swap")

    amount_out_min = int(bnb_out_wei * (1 - BSC_SELL_SLIPPAGE_TOLERANCE))
    filled_usd = None
    try:
        bnb_price = _bnb_price_usd()
        if bnb_price:
            filled_usd = (bnb_out_wei / 10**18) * bnb_price
    except Exception:  # noqa: BLE001 -- pricing must never block a real sell
        filled_usd = None
'''
if OLD_BSC_FALLBACK not in src:
    print("FATAL: BSC sell-fallback block not found verbatim -- aborting, no changes written.")
    sys.exit(1)
src = src.replace(OLD_BSC_FALLBACK, NEW_BSC_FALLBACK, 1)

with open(PATH, "w", encoding="utf-8") as f:
    f.write(src)

with open(PATH, "r", encoding="utf-8") as f:
    final_src = f.read()
try:
    ast.parse(final_src)
except SyntaxError as exc:
    print(f"FATAL: patched file has a syntax error: {exc}")
    sys.exit(1)

print("OK: all 3 fixes applied (Base gas limit x2, Base sell fallback, BSC sell fallback). Syntax verified.")
