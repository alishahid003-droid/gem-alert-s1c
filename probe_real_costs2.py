"""
3 Dec 2026 (Claude, v2 -- fixed after the first version's own bug: it rebuilt router-call
encoding by hand and passed a raw address where a web3 Contract object was needed, caught
by Ali's real run with a real AttributeError). This version calls the EXACT already-proven
production price functions directly (executor.swap_executor._eth_price_usd for base,
_rhc_native_price_usd for robinhood_chain) instead of re-deriving quote calldata itself --
same real on-chain getAmountsOut/V4Quoter calls your real buy/sell path already depends on,
zero new logic, zero risk of re-making the same mistake.

Read-only. Makes NO real trades, sends NO transactions, spends NO money -- eth_call/
eth_gasPrice/eth_blockNumber only, exactly like verify_all_chains.py.

Run from the gem-alert-s1c_6 folder:
    python probe_real_costs2.py
"""
import sys
import time

sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()

from executor.rpc_pool import rpc_call
from executor import swap_executor as swap


def probe_rpc_basics(chain: str) -> dict:
    out = {"chain": chain}
    t0 = time.time()
    tip = rpc_call(chain, "eth_blockNumber", [])
    out["blocknum_latency_s"] = round(time.time() - t0, 3)
    out["rpc_ok"] = bool(tip.get("ok"))
    if not tip.get("ok"):
        print(f"  RPC unreachable: {tip.get('reason')}")
        return out
    print(f"  eth_blockNumber latency: {out['blocknum_latency_s']}s (block {tip['result']})")

    t0 = time.time()
    gasp = rpc_call(chain, "eth_gasPrice", [])
    out["gasprice_latency_s"] = round(time.time() - t0, 3)
    if gasp.get("ok"):
        gas_price_wei = int(gasp["result"], 16)
        out["gas_price_gwei"] = round(gas_price_wei / 1e9, 6)
        print(f"  Real eth_gasPrice: {out['gas_price_gwei']} gwei (latency {out['gasprice_latency_s']}s)")
    else:
        print(f"  eth_gasPrice failed: {gasp.get('reason')}")
    return out


def probe_base():
    print("\n--- base ---")
    out = probe_rpc_basics("base")
    if not out.get("rpc_ok"):
        return out
    t0 = time.time()
    try:
        price_usd = swap._eth_price_usd()
    except Exception as e:  # noqa: BLE001
        price_usd = None
        print(f"  _eth_price_usd raised: {type(e).__name__}: {e}")
    out["quote_latency_s"] = round(time.time() - t0, 3)
    if price_usd is None:
        print(f"  Real on-chain quote FAILED (latency {out['quote_latency_s']}s) -- pool may be unreachable right now")
    else:
        print(f"  Real on-chain quote succeeded: 1 ETH = ${price_usd:.2f} (latency {out['quote_latency_s']}s)")
    out["quote_ok"] = price_usd is not None
    out["quote_value"] = price_usd
    return out


def probe_robinhood_chain():
    print("\n--- robinhood_chain ---")
    out = probe_rpc_basics("robinhood_chain")
    if not out.get("rpc_ok"):
        return out
    # robinhood_chain has no fixed 1-native-unit price helper like base/bsc (its own
    # _rhc_native_price_usd takes a CANDIDATE TOKEN address, not a reference pair -- see its
    # 14 Nov 2026 docstring note) -- probe the real reference token already used in
    # production (_RHC_NATIVE_PRICE_REFERENCE_TOKEN) instead.
    ref_token = swap._RHC_NATIVE_PRICE_REFERENCE_TOKEN
    t0 = time.time()
    try:
        price_usd = swap._rhc_native_price_usd(ref_token)
    except Exception as e:  # noqa: BLE001
        price_usd = None
        print(f"  _rhc_native_price_usd raised: {type(e).__name__}: {e}")
    out["quote_latency_s"] = round(time.time() - t0, 3)
    if price_usd is None:
        print(f"  Real on-chain quote FAILED (latency {out['quote_latency_s']}s) -- reference pool may be thin/unreachable right now")
    else:
        print(f"  Real on-chain quote succeeded: 1 RHC native = ${price_usd:.6f} (latency {out['quote_latency_s']}s)")
    out["quote_ok"] = price_usd is not None
    out["quote_value"] = price_usd
    return out


def main():
    print("=" * 78)
    print("REAL GAS COST / LATENCY / QUOTE PROBE v2 -- robinhood_chain & base")
    print("Read-only. Calls the exact same proven production price functions your real")
    print("buy/sell path already depends on. Makes NO real trades, sends NO transactions,")
    print("spends NO money.")
    print("=" * 78)

    r1 = probe_robinhood_chain()
    r2 = probe_base()

    print("\n" + "=" * 78)
    print("SUMMARY")
    print("=" * 78)
    print(f"  robinhood_chain    blocknum={r1.get('blocknum_latency_s','?')}s  "
          f"gas={r1.get('gas_price_gwei','?')}gwei  quote_ok={r1.get('quote_ok','?')}  "
          f"quote_latency={r1.get('quote_latency_s','?')}s")
    print(f"  base               blocknum={r2.get('blocknum_latency_s','?')}s  "
          f"gas={r2.get('gas_price_gwei','?')}gwei  quote_ok={r2.get('quote_ok','?')}  "
          f"eth_usd={r2.get('quote_value','?')}  quote_latency={r2.get('quote_latency_s','?')}s")
    print("=" * 78)


if __name__ == "__main__":
    main()
