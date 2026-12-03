path = "executor/swap_executor.py"
with open(path) as f:
    src = f.read()

old = '''# Checklist 5.3 / 5.5 (Sept 30 2026): every public buy/sell entry point
# retries once on a transient pre-send failure and reports its final result
# to Telegram -- see executor/trade_ops.py. Wrapped here, at the bottom, so
# callers that map these names at import time (entrypoint, compound_scalper)
# get the hardened versions.
from executor import trade_ops as _trade_ops  # noqa: E402

execute_buy_solana = _trade_ops.hardened("buy", "solana")(execute_buy_solana)
execute_buy_bsc = _trade_ops.hardened("buy", "bsc")(execute_buy_bsc)
execute_buy_robinhood_chain = _trade_ops.hardened("buy", "robinhood_chain")(execute_buy_robinhood_chain)
execute_sell = _trade_ops.hardened("sell")(execute_sell)'''

new = '''# Checklist 5.3 / 5.5 (Sept 30 2026): every public buy/sell entry point
# retries once on a transient pre-send failure and reports its final result
# to Telegram -- see executor/trade_ops.py. Wrapped here, at the bottom, so
# callers that map these names at import time (entrypoint, compound_scalper)
# get the hardened versions.
#
# 15 Nov 2026 (Ali, execution-speed visibility instruction): found while wiring real
# timing instrumentation through hardened() that execute_buy_base was the ONE real buy
# path never wrapped here -- solana/bsc/robinhood_chain all got the retry-once-on-
# transient-failure + Telegram notification treatment when this wrapping was first built
# (Sept 30 2026), but Base's buy function (added later, 3 Nov 2026) was never added to
# this list. A transient failure on a Base buy (e.g. a dropped RPC call, a 503) was
# silently NOT retried the way every other chain's buy already is, and Base buy attempts
# never got a Telegram notification either. Added here now, both to close that real gap
# and so Base buys get the same real elapsed_seconds timing as every other chain.
from executor import trade_ops as _trade_ops  # noqa: E402

execute_buy_solana = _trade_ops.hardened("buy", "solana")(execute_buy_solana)
execute_buy_bsc = _trade_ops.hardened("buy", "bsc")(execute_buy_bsc)
execute_buy_robinhood_chain = _trade_ops.hardened("buy", "robinhood_chain")(execute_buy_robinhood_chain)
execute_buy_base = _trade_ops.hardened("buy", "base")(execute_buy_base)
execute_sell = _trade_ops.hardened("sell")(execute_sell)'''

assert old in src, "wiring block anchor not found"
src = src.replace(old, new, 1)
with open(path, "w") as f:
    f.write(src)
print("patched: execute_buy_base now wrapped with hardened()")
