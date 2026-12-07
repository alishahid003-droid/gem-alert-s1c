"""Copy-trading alternative for Base / BSC / Robinhood chain (no KOL feed covers them).
Free data only: GeckoTerminal pool trades (tx_from_address, buy/sell). Two jobs, both budgeted:
 LEARN : for trending pools (coins that already ran) record which wallets bought among the first EARLY_N buys.
         A wallet seen early in >= SMART_MIN_POOLS distinct winning pools becomes 'smart' (per chain).
         Wallets that trade like bots (many trades in one pool) are ignored. Survivor-biased; paper evidence only.
 WATCH : for fresh candidate pools, fetch recent trades (a few per cycle) and flag pools a smart wallet is buying.
Result: p['smart_n'] on the candidate -> 'smart_wallet' confirmation in multichain_sniper.Scanner."""
import os
import time

KEY = "evm_wallets_v1"          # {chain: {wallet: [pool, ...]}}
KEY_LEARNED = "evm_learned_pools_v1"
KEY_HITS = "evm_smart_hits_v1"  # {chain|pool: {n, ts}}
EARLY_N = 25
BOT_TRADES = 6                  # >6 trades in one pool = bot, skip
SMART_MIN_POOLS = int(os.environ.get("EVM_SMART_MIN_POOLS", "3"))


def parse_trades(body) -> list:
    out = []
    for t in (body or {}).get("data", []) or []:
        a = t.get("attributes") or {}
        w = a.get("tx_from_address")
        if w:
            out.append({"wallet": w.lower(), "kind": a.get("kind"), "ts": a.get("block_timestamp") or "", "usd": a.get("volume_in_usd")})
    return sorted(out, key=lambda x: x["ts"])          # oldest first (ISO strings sort correctly)


def early_buyers(trades: list, n: int = EARLY_N) -> set:
    counts = {}
    for t in trades:
        counts[t["wallet"]] = counts.get(t["wallet"], 0) + 1
    buys = [t["wallet"] for t in trades if t["kind"] == "buy"][:n]
    return {w for w in buys if counts[w] <= BOT_TRADES}


def learn_pool(state, chain: str, pool: str, trades: list) -> int:
    done = state.get_value(KEY_LEARNED) or []
    tag = f"{chain}|{pool}"
    if tag in done:
        return 0
    book = state.get_value(KEY) or {}
    cb = book.setdefault(chain, {})
    ws = early_buyers(trades)
    for w in ws:
        lst = cb.setdefault(w, [])
        if pool not in lst:
            lst.append(pool)
    state.set_value(KEY, book)
    state.set_value(KEY_LEARNED, (done + [tag])[-3000:])
    return len(ws)


def smart_set(state, chain: str) -> set:
    return {w for w, pools in ((state.get_value(KEY) or {}).get(chain) or {}).items() if len(pools) >= SMART_MIN_POOLS}


def check_pool(state, chain: str, pool: str, trades: list, now: float = None) -> int:
    """How many distinct smart wallets bought this pool; stored for the scanner."""
    smart = smart_set(state, chain)
    n = len({t["wallet"] for t in trades if t["kind"] == "buy" and t["wallet"] in smart})
    if n:
        hits = state.get_value(KEY_HITS) or {}
        hits[f"{chain}|{pool}"] = {"n": n, "ts": now or time.time()}
        state.set_value(KEY_HITS, hits)
    return n


def hit_n(state, chain: str, pool: str, now: float = None, max_age: float = 3600) -> int:
    e = (state.get_value(KEY_HITS) or {}).get(f"{chain}|{pool}")
    return int(e["n"]) if e and (now or time.time()) - e["ts"] < max_age else 0


def cycle(state, slugs: dict, candidates: list, fetch, trending_fetch, now: float = None,
          learn_per_cycle: int = 1, watch_per_cycle: int = 1) -> dict:
    """fetch(slug, pool) -> trades json ; trending_fetch(slug) -> pools json. Few calls per cycle (GeckoTerminal 30/min is shared)."""
    now = now or time.time()
    # 7 Dec 2026 (Claude, Ali: "find the exact cause" -- real finding: multichain_sniper.py's
    # cycle-timing log showed evm_wallets.cycle() taking 133.5s of a 311s total cycle. This
    # function made up to 5 sequential GeckoTerminal calls per run historically; watch_per_cycle cut 3->1 on 8 Dec 2026 (after live measurement showed 5+ independent callers sharing one rate-limited GeckoTerminal budget caused real cross-caller queueing, avg cycle 367.5s vs 45s target) so this now makes up to 2 calls per run (watch_per_cycle fetches +
    # 1 trending_fetch + up to learn_per_cycle more fetches), the same rate-limited API already
    # shown throwing 429s and 52s-latency spikes elsewhere tonight. Adds per-call timing to the
    # returned stats dict -- read-only, no call added/removed/reordered, no logic changed -- so
    # the caller's existing cycle-timing log can show exactly which of these calls are slow,
    # instead of the single lump-sum 133.5s figure it had before.
    # 7 Dec 2026 (Claude, Ali: "add spacing inside evm_wallets.cycle()" -- real finding: the
    # live api_calls log shows we're only at ~4-9 GeckoTerminal calls/min, well under their
    # documented 30/min free-tier limit, yet ~23% of calls still 429 -- every single 429 was
    # measured landing 0-4s after the previous call, every clean 200 had a 17s+ gap. Their free
    # tier throttles burst/concurrency, not just the per-minute average. This function's own
    # watch_fetch/trending_fetch/learn_fetch calls were the ones landing back-to-back with no
    # gap at all (0.0s in several real logged cycles). Fix: a flat 3s sleep after each real call
    # inside this function (skipped after the very last one, so no dead time with nothing after
    # it) -- same call count, same logic, just spaced out enough to stop tripping their burst
    # limiter. The main 3-chain fetch loop in multichain_sniper.py already has its own 2.5s
    # sleep per chain and is untouched here.
    _CALL_SPACING_SEC = 3.0
    st = {"learned": 0, "watched": 0, "call_seconds": []}
    # WATCH: freshest candidates that have a pool address
    fresh = sorted((c for c in candidates if c.get("pool") and c["chain"] in slugs), key=lambda c: -(c.get("created") or 0))
    watch_list = fresh[:watch_per_cycle]
    for i, c in enumerate(watch_list):
        if not smart_set(state, c["chain"]):
            continue
        _t0 = time.time()
        body = fetch(slugs[c["chain"]], c["pool"])
        st["call_seconds"].append({"kind": "watch_fetch", "chain": c["chain"], "seconds": round(time.time() - _t0, 2)})
        if body:
            check_pool(state, c["chain"], c["pool"], parse_trades(body), now)
            st["watched"] += 1
        time.sleep(_CALL_SPACING_SEC)
    # LEARN: one trending pool per cycle, rotating chains
    chains = sorted(slugs)
    if chains:
        chain = chains[int(now // 45) % len(chains)]
        _t0 = time.time()
        tp = trending_fetch(slugs[chain])
        st["call_seconds"].append({"kind": "trending_fetch", "chain": chain, "seconds": round(time.time() - _t0, 2)})
        done = set(state.get_value(KEY_LEARNED) or [])
        _learn_pools = [p for p in ((tp or {}).get("data", []) or [])
                        if (p.get("attributes") or {}).get("address")
                        and f"{chain}|{(p.get('attributes') or {}).get('address')}" not in done][:max(0, learn_per_cycle)]
        if _learn_pools:
            time.sleep(_CALL_SPACING_SEC)
        for j, pool in enumerate(_learn_pools):
            addr = (pool.get("attributes") or {}).get("address")
            _t0 = time.time()
            body = fetch(slugs[chain], addr)
            st["call_seconds"].append({"kind": "learn_fetch", "chain": chain, "seconds": round(time.time() - _t0, 2)})
            if body:
                st["learned"] += learn_pool(state, chain, addr, parse_trades(body))
            if j < len(_learn_pools) - 1:
                time.sleep(_CALL_SPACING_SEC)
    return st
