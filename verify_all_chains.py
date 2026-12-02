"""
3 Dec 2026 (Claude) -- one-command, read-only, zero-money-risk health check across
robinhood_chain, BSC, and Base: confirms RPC connectivity, whether real execution is
armed for each chain, and (robinhood_chain/base only, per get_real_wallet_usd's own
scope) the real live wallet balance. This NEVER calls execute_buy_*/execute_sell/
rpc_batch_call with real money -- it only ever makes read-only RPC calls
(eth_blockNumber, eth_gasPrice) and the existing get_real_wallet_usd() balance read,
exactly the same real, already-proven-safe calls Ali's own earlier probe scripts made.

This does NOT place a real trade. Ali explicitly ruled out any further "building" --
this is a read-only diagnostic, not new trading logic, same spirit as
probe_rpc_batching.py and probe_rpc_batching_bsc_base.py it reuses directly.

Run from the gem-alert-s1c_6 folder:
    python verify_all_chains.py
"""
import sys
import time

sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()

from executor.rpc_pool import rpc_call
from executor.config import EXECUTOR_CONFIG
from executor import swap_executor as swap

CHAINS = ["robinhood_chain", "bsc", "base"]

# 3 Dec 2026 (Claude, real bug found on Ali's own run): this used to be its OWN hardcoded
# copy of swap_executor.py's _BATCH_CONFIRMED_CHAINS set, written before bsc/base were added
# to the real one -- so this script kept reporting "batching not yet confirmed" for bsc/base
# even after they were genuinely wired in, because nobody updated this second copy. Reading it
# directly from swap_executor.py now instead of keeping a separate list means these two can
# never drift apart again -- whatever swap_executor.py's real _BATCH_CONFIRMED_CHAINS says IS
# what this script reports, always.
BATCH_CONFIRMED_CHAINS = swap._BATCH_CONFIRMED_CHAINS


def check_chain(chain: str) -> dict:
    out = {"chain": chain}

    # 1) RPC connectivity -- one real, read-only call, timed.
    t0 = time.time()
    r = rpc_call(chain, "eth_blockNumber", [])
    out["rpc_elapsed_s"] = round(time.time() - t0, 2)
    out["rpc_ok"] = bool(r.get("ok"))
    out["rpc_reason"] = r.get("reason") if not r.get("ok") else None
    out["block_number"] = r.get("result") if r.get("ok") else None

    # 2) Is real execution armed for this chain (key configured + EXECUTION_ENABLED)?
    out["execution_enabled"] = EXECUTOR_CONFIG.execution_enabled
    out["key_configured"] = EXECUTOR_CONFIG.ready_for_chain(chain)

    # 3) Real live wallet balance -- robinhood_chain/base only (bsc not wired for this,
    #    see get_real_wallet_usd's own docstring).
    if chain in ("robinhood_chain", "base"):
        try:
            out["real_wallet_usd"] = swap.get_real_wallet_usd(chain)
        except Exception as e:  # noqa: BLE001 -- never let a diagnostic crash the check
            out["real_wallet_usd"] = None
            out["real_wallet_error"] = f"{type(e).__name__}: {e}"
    else:
        out["real_wallet_usd"] = "n/a (get_real_wallet_usd only supports robinhood_chain/base)"

    # 4) Batching status -- from the code's own confirmed set, not re-tested here
    #    (that's probe_rpc_batching.py / probe_rpc_batching_bsc_base.py's job).
    out["batching_confirmed"] = chain in BATCH_CONFIRMED_CHAINS

    return out


def main():
    print("=" * 78)
    print("MULTI-CHAIN END-TO-END HEALTH CHECK -- robinhood_chain / bsc / base")
    print("Read-only. Makes NO real trades, sends NO transactions, spends NO money.")
    print("=" * 78)

    results = []
    for chain in CHAINS:
        print(f"\n--- {chain} ---")
        try:
            r = check_chain(chain)
        except Exception as e:  # noqa: BLE001
            print(f"  CHECK ITSELF FAILED (not a trading bug -- this script's own error): "
                  f"{type(e).__name__}: {e}")
            results.append({"chain": chain, "rpc_ok": False, "check_crashed": True})
            continue
        results.append(r)
        print(f"  RPC reachable:        {'YES' if r['rpc_ok'] else 'NO'}"
              + (f" ({r['rpc_reason']})" if not r["rpc_ok"] else f" (block {r['block_number']}, {r['rpc_elapsed_s']}s)"))
        print(f"  EXECUTION_ENABLED:    {r['execution_enabled']}")
        print(f"  Wallet key configured:{r['key_configured']}")
        print(f"  Real wallet balance:  {r['real_wallet_usd']}"
              + (f"  [error: {r['real_wallet_error']}]" if r.get("real_wallet_error") else ""))
        print(f"  RPC batching live:    {'CONFIRMED' if r['batching_confirmed'] else 'not yet confirmed -- using sequential calls'}")

        if r["rpc_ok"] and r["execution_enabled"] and r["key_configured"]:
            verdict = "READY -- RPC up, execution armed, key configured. A real buy/sell would be attempted if triggered."
        elif r["rpc_ok"] and not r["key_configured"]:
            verdict = "RPC OK but NO WALLET KEY configured for this chain -- any real buy/sell attempt would be refused safely (no money at risk)."
        elif r["rpc_ok"] and not r["execution_enabled"]:
            verdict = "RPC OK but EXECUTION_ENABLED is not 'true' -- the whole executor is inert by design (no money at risk)."
        else:
            verdict = "RPC UNREACHABLE -- cannot execute on this chain right now."
        print(f"  VERDICT: {verdict}")

    print("\n" + "=" * 78)
    print("SUMMARY")
    print("=" * 78)
    for r in results:
        ok = r.get("rpc_ok")
        print(f"  {r['chain']:18s} RPC={'OK' if ok else 'DOWN':5s}  "
              f"armed={r.get('execution_enabled') and r.get('key_configured')}  "
              f"batching={'confirmed' if r.get('batching_confirmed') else 'unconfirmed'}")
    print("=" * 78)


if __name__ == "__main__":
    main()
