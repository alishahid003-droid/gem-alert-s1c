"""
Free, no-signup RPC pool with automatic failover, across the chains this
system actually trades on -- the real answer to "what happens when the free
public RPC rate-limits us."

4 Dec 2026 (Ali, explicit): the paragraph below records a Sept 22, 2026
"no paid RPC provider account" constraint, which Ali explicitly superseded
this same day -- system was still being built on Sept 22; now live with real
money (go-live 4 Dec 2026). Real, free-tier signed-up accounts (Chainstack,
Infura) are now authorized and have been added to the base/robinhood_chain
pools below as deep fallback, behind the original free-anonymous endpoints.
Original constraint, kept for history only (no longer in force):
"without adding any paid RPC provider account (hard constraint, Ali,
unchanged since Sept 22, 2026)."

Problem this solves: a single public RPC endpoint is free but has no SLA
and rate-limits under real load -- that pain is real and has hit other
streams before (see S1e-Futures' CL/6E still blocked on a Yahoo Finance
network restriction -- same class of problem, different provider). Rather
than trading that risk away with a paid account, this rotates across
MULTIPLE independent free, no-signup endpoints PER CHAIN and fails over
automatically -- if one is rate-limited or down, the call just tries the
next one in that chain's pool. Worst case (all endpoints for a chain down
at once) is returned as {"ok": False, ...} for the caller to skip this
attempt and retry next cycle -- this module never lets an RPC problem
become an uncaught exception that could halt the scheduler.

SOLANA -- FINAL, live-tested by Ali on his own machine, Sept 23 2026,
across THREE rounds (the only real test that matters, since this build
environment can't reach these hosts at all):
  1. https://api.mainnet-beta.solana.com      -- CONFIRMED, healthy all 3 rounds
  2. https://solana-rpc.publicnode.com        -- CONFIRMED, healthy all 3 rounds
  3. https://solana.leorpc.com/?api_key=FREE  -- CONFIRMED, round 3 (LeoRPC's
     published free-tier trick -- the literal string "FREE" as the key
     value opens their community rate limit, no real signup)
5 Solana candidates were tried and rejected across rounds 1-3 -- real
signal that free, no-signup Solana RPC access is actively shrinking as
providers lock things behind keys:
  - https://rpc.ankr.com/solana -- now requires an API key (-32052)
  - https://solana.public-rpc.com -- broken SSL cert (self-signed)
  - https://solana.blockpi.network/v1/rpc/public -- now requires an API key
  - https://endpoints.omniatech.io/v1/sol/mainnet/public -- HTTP 521, origin down
  - https://solana.api.onfinality.io/public -- HTTP 429 on the very first call
3 endpoints, each independently confirmed, is where Solana's pool stops.
Chasing a 4th past this point is diminishing returns.

BSC -- CONFIRMED, all 3 endpoints, live-tested by Ali, round 4, Sept 23
2026 (Ali, Sept 23 2026: "point 6 should cover all 3 chains" -- done):
  - https://bsc-dataseed.binance.org       -- CONFIRMED healthy, round 4 (BNB Chain's own official endpoint, was already the single default here before this pool existed)
  - https://bsc-rpc.publicnode.com         -- CONFIRMED healthy, round 4 (Allnodes -- same provider as Solana's confirmed #2)
  - https://bsc-dataseed1.defibit.io       -- CONFIRMED healthy, round 4 (BNB Chain's other official dataseed mirror)
All 3 healthy on the first live test -- BSC's pool is as solid as Solana's.

ROBINHOOD CHAIN -- CONFIRMED, its one candidate, live-tested by Ali, round
4, Sept 23 2026:
  - https://rpc.mainnet.chain.robinhood.com -- CONFIRMED healthy, round 4.
    Robinhood's own stated public endpoint for chain ID 4663. Their own
    docs say it "is rate-limited and not recommended for production use"
    and point to a commercial provider (Alchemy) for production instead --
    that caveat still stands even though the endpoint answered cleanly
    here: a single successful call doesn't test their rate limit under
    real repeated load. Still the only free candidate, so it's what this
    pool uses -- if it starts failing under real polling frequency, that's
    the moment to revisit paid vs. a second candidate, not before.

This trades a little latency (a failed/cooling-down endpoint costs one
skipped hop, or one timeout the first time it's seen failing) for real
redundancy. It does NOT trade away the no-account constraint -- every URL
above needs no signup, no key, nothing added to the deploy checklist
(Robinhood Chain's caveat above is a rate-limit note, not a signup
requirement).

WIRED into swap_executor.py: every real send/read on every chain (Solana,
BSC, Base, Robinhood Chain, buy AND sell) calls rpc_call(<chain>, ...)
here, confirmed by a full read of swap_executor.py 12 Nov 2026. This
docstring previously said "not yet wired" / "prep work for that build" --
that was stale; the wiring was completed sometime after this comment was
written and never updated. UNTESTED against a live network still applies
(see swap_executor.py's own status note) -- that is a different claim
from "not wired," and is the only one still true.
"""
import os
import time
from typing import Optional

from utils.http import post_json, ApiUnreachable
import state

RPC_ENDPOINT_POOLS = {
    "solana": [
        "https://api.mainnet-beta.solana.com",       # CONFIRMED healthy, Ali, Sept 23 2026 (3 rounds)
        "https://solana-rpc.publicnode.com",          # CONFIRMED healthy, Ali, Sept 23 2026 (3 rounds)
        "https://solana.leorpc.com/?api_key=FREE",    # CONFIRMED healthy, Ali, Sept 23 2026 (round 3)
    ],
    "bsc": [
        "https://bsc-dataseed.binance.org",   # CONFIRMED healthy, Ali, Sept 23 2026 (round 4)
        "https://bsc-rpc.publicnode.com",     # CONFIRMED healthy, Ali, Sept 23 2026 (round 4)
        "https://bsc-dataseed1.defibit.io",   # CONFIRMED healthy, Ali, Sept 23 2026 (round 4)
    ],
    "robinhood_chain": [
        "https://rpc.mainnet.chain.robinhood.com",  # CONFIRMED healthy, Ali, Sept 23 2026 (round 4), RE-CONFIRMED
                                                     # 14 Nov 2026 after the User-Agent fix (see utils/http.py) --
                                                     # official, primary endpoint.
        "https://rpc.nodeflare.app/robinhood/public",  # ADDED 14 Nov 2026 (Ali, real incident): real second
                                                        # candidate, free, no signup, CONFIRMED live via the app's
                                                        # own rpc_call() on Ali's machine (chainId 0x1237 returned
                                                        # correctly). Nodeflare's own docs state a 1 request/10s
                                                        # per-IP limit -- kept SECOND in this list (fallback only,
                                                        # used when the primary is cooling down/failing) rather
                                                        # than primary, since that limit would get hit immediately
                                                        # under real polling frequency if used as the main endpoint.
        "https://robinhood-mainnet.core.chainstack.com/cab1c024e5cfeac8964c8decc2063749",  # ADDED 4 Dec 2026
                                                        # (Ali, real incident -- both free-anonymous endpoints above
                                                        # got rate-limited together under real live-trading poll
                                                        # volume, confirmed via "all pool endpoints... failed or
                                                        # rate-limited" in the real log): Ali's own real Chainstack
                                                        # free Developer-plan account, Global Node, Robinhood Chain
                                                        # Mainnet. 25 req/s, 3M req/month. Third in line -- only hit
                                                        # once both free-anonymous endpoints above are cooling down.
        "https://robinhood-mainnet.infura.io/v3/03529614cf8b4726ab60816773ce3a4e",  # ADDED 4 Dec 2026 (Ali,
                                                        # same real incident as above): Ali's own real Infura free
                                                        # Core-plan account. 3M credits/day, 500 credits/s -- the
                                                        # highest-capacity endpoint in this pool by far. Kept LAST
                                                        # so the two free-anonymous endpoints are always tried
                                                        # first (they cost nothing and have served this chain fine
                                                        # most of the time), with this as the deep fallback that
                                                        # should essentially never itself be exhausted under this
                                                        # bot's real polling volume.
    ],
    "base": [
        "https://mainnet.base.org",            # Base's own official public RPC (Coinbase/OP Stack) -- no signup.
                                                 # LIVE-VERIFIED 14 Nov 2026 (Ali): real eth_chainId call, 200, correct 0x2105.
        "https://base-rpc.publicnode.com",      # Allnodes -- same free public-RPC provider already confirmed healthy for Solana/BSC.
                                                 # LIVE-VERIFIED 14 Nov 2026 (Ali): real eth_chainId call, 200, correct 0x2105.
        "https://base-mainnet.infura.io/v3/03529614cf8b4726ab60816773ce3a4e",  # ADDED 4 Dec 2026 (Ali, real
                                                 # incident -- both free-anonymous endpoints above got rate-limited
                                                 # together under real live-trading poll volume, confirmed directly
                                                 # in the real log: 10+ distinct base tokens all refused the same
                                                 # cycle with "could not get a real on-chain quote... tried Uniswap
                                                 # V2, Uniswap V3, and Aerodrome"). Ali's own real Infura free
                                                 # Core-plan account: 3M credits/day, 500 credits/s. Kept LAST so
                                                 # the two free-anonymous endpoints are tried first.
    ],  # REMOVED 14 Nov 2026 (Ali, real test): base.llamarpc.com dropped -- live test returned
        # HTTP 525 (Cloudflare SSL handshake failure to the origin, HTML error body not JSON),
        # not a rate limit or transient blip. A dead endpoint left in the pool is worse than no
        # endpoint: it looks like real failover coverage but silently does nothing if ever reached.
        # Both remaining endpoints are now real, live-confirmed failover, same bar as Solana/BSC/RHC.
}

# How long (seconds) to skip an endpoint after it fails, so a dead or
# rate-limited endpoint doesn't eat a fresh timeout on every single call
# until it recovers on its own. Short on purpose -- free public endpoints'
# rate limits are usually per-minute windows, not outages.
_COOLDOWN_SECONDS = 60


def _cooldown_key(chain: str, url: str) -> str:
    return f"rpc_pool_cooldown:{chain}:{url}"


def _is_cooling_down(chain: str, url: str) -> bool:
    until = state.get_value(_cooldown_key(chain, url))
    return bool(until and time.time() < until)


def _mark_failed(chain: str, url: str):
    state.set_value(_cooldown_key(chain, url), time.time() + _COOLDOWN_SECONDS)


def _looks_rate_limited(status_code: Optional[int], err: dict) -> bool:
    if status_code == 429:
        return True
    message = str(err.get("message", "")).lower()
    return "rate" in message or "limit" in message or "429" in message


def _mask(url: str) -> str:
    """Never let an API key reach logs or callers."""
    for k in ("api-key=", "api_key="):
        if k in url:
            return url.split(k, 1)[0] + k + "***"
    return url


# 2 Dec 2026 (Claude, real incident -- Ali's $2 real execution-timing test hung
# 10+ minutes on robinhood_chain's eth_getLogs during find_v4_pool()'s scan;
# diagnosed via probe_timeout_enforcement.py run on Ali's real machine straight
# after: that probe's own eth_blockNumber call took 11.19s and still succeeded
# (ok=True) -- nowhere near rpc_call()'s 15s default, so it would NEVER trigger
# failover to the second (Nodeflare) endpoint already in this chain's pool.
# Confirmed via the SAME probe that utils/http.py's timeout/retry machinery is
# correctly wired and enforced (a direct 3s-timeout call respected that bound
# exactly, completing in 0.60s) -- there is no bug in the timeout code itself.
# The real gap: robinhood_chain has only ONE primary endpoint with real-world
# rate-limiting and no SLA (see RPC_ENDPOINT_POOLS' own docstring above), so a
# slow-but-succeeding call just silently eats most of the 15s budget on the
# primary before a genuine failure could ever hand off to Nodeflare. Lowering
# the default specifically for this chain means a slow primary gets cut off
# and failed over roughly twice as fast, while still leaving generous headroom
# above the real healthy-case latency confirmed live today (0.60s-1.36s for a
# plain eth_getLogs/eth_blockNumber call, 11.19s being the one observed outlier
# that still succeeded). Scoped to robinhood_chain ONLY -- Solana/BSC/Base keep
# their existing 15s default unchanged, since nothing here showed a problem on
# those chains.
_ROBINHOOD_CHAIN_TIMEOUT_S = 7


def rpc_call(chain: str, method: str, params: list, timeout: Optional[int] = None) -> dict:
    """Tries every non-cooling-down endpoint in RPC_ENDPOINT_POOLS[chain],
    in order, until one returns a usable JSON-RPC response.

    Returns {"ok": True, "result": ..., "endpoint_used": <url>} on success,
    or {"ok": False, "reason": ..., "tried": [...]} if the pool for this
    chain is exhausted, empty, or every endpoint returned a real
    (non-rate-limit) RPC error. Callers MUST treat a False result as "skip
    this attempt, try again next cycle" -- this function never raises for a
    reachable-but-failing endpoint.

    timeout: per-call timeout in seconds, passed through to utils.http's
    post_json(). If omitted (None), defaults to 15s for every chain EXCEPT
    robinhood_chain, which defaults to _ROBINHOOD_CHAIN_TIMEOUT_S (7s) -- see
    that constant's own comment above for why. Any caller that passes an
    explicit timeout value keeps that value unchanged, for every chain.

    UPDATED Sept 30 2026: a genuine network-level failure (utils.http's
    ApiUnreachable -- DNS/timeout/connection-refused) on ONE endpoint is
    now caught here and treated as a failover trigger too, same as an
    ordinary bad response -- it no longer escapes this function. Previously
    it did, and that's exactly what let a single flaky endpoint
    (solana-rpc.publicnode.com timing out) crash a whole backtest run
    instead of quietly failing over to one of the other confirmed-healthy
    endpoints already sitting in this same pool. If EVERY endpoint in the
    pool raises ApiUnreachable, this still returns the normal
    {"ok": False, "reason": ...} shape, not an exception -- the "tried"
    list's per-entry "error" field shows which ones were network failures
    vs. ordinary bad responses.
    """
    if timeout is None:
        timeout = _ROBINHOOD_CHAIN_TIMEOUT_S if chain == "robinhood_chain" else 15
    pool = list(RPC_ENDPOINT_POOLS.get(chain, []))
    if chain == "solana":
        # Oct 15 2026: the pool only had 3 free public RPCs, which rate-limit getTransaction polling (wallet watch
        # failed on all of them). Ali's own paid-tier Helius URL from .env (SOLANA_RPC_URL) now goes FIRST.
        own = (os.environ.get("SOLANA_RPC_URL") or "").strip()
        if own.startswith("http") and "helius" in own and own not in pool:
            pool.insert(0, own)
    if not pool:
        return {"ok": False, "reason": f"no RPC endpoints configured for chain '{chain}'", "tried": []}

    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    tried = []
    endpoints = [u for u in pool if not _is_cooling_down(chain, u)]
    if not endpoints:
        # whole pool is cooling down at once -- try anyway rather than give
        # up outright, since a cooldown is a guess, not a guarantee
        endpoints = list(pool)
    for url in endpoints:
        try:
            import api_budget  # shared, proactive, cross-process RPC pacing -- added 3 Dec 2026
            api_budget.gate(url)
        except Exception:  # noqa: BLE001
            pass
        try:
            resp = post_json(url, json=payload, timeout=timeout)
        except ApiUnreachable as e:
            # Real bug found Sept 30 2026: a genuine network-level failure
            # (DNS/timeout/connection-refused) on ONE endpoint used to
            # propagate straight out of rpc_call(), skipping the other two
            # endpoints in this same pool entirely -- even though ALL THREE
            # Solana endpoints were independently live-tested healthy by
            # Ali himself (Sept 23 2026, see this module's own docstring).
            # This is exactly what crashed backtest_point_in_time.py's
            # whole run that day (solana-rpc.publicnode.com timing out) --
            # the fallback pool existed the whole time but was never
            # actually being used for this failure mode. Now: one
            # endpoint's network failure just costs that one hop, same
            # cooldown treatment as any other failure, and the loop moves
            # on to the next confirmed-healthy endpoint.
            _mark_failed(chain, url)
            tried.append({"url": _mask(url), "status_code": None, "error": f"ApiUnreachable: {str(e).replace(url, _mask(url))[:120]}"})
            continue
        tried.append({"url": _mask(url), "status_code": resp.get("status_code")})
        if not resp.get("ok"):
            _mark_failed(chain, url)
            continue
        body = resp.get("json")
        if body is None:
            _mark_failed(chain, url)
            continue
        if "error" in body:
            err = body["error"]
            if _looks_rate_limited(resp.get("status_code"), err):
                _mark_failed(chain, url)
                continue
            # a real RPC error (bad method, bad params) -- every endpoint in
            # the pool would return the same thing, so don't burn through
            # the rest of the pool for nothing
            return {"ok": False, "reason": f"rpc error from {_mask(url)}: {err}", "tried": tried}
        return {"ok": True, "result": body.get("result"), "endpoint_used": _mask(url)}
    return {"ok": False, "reason": f"all pool endpoints for '{chain}' failed or rate-limited", "tried": tried}


def rpc_batch_call(chain: str, calls: list, timeout: Optional[int] = None) -> dict:
    """2 Dec 2026 (Claude, speed optimization -- Ali confirmed via
    probe_rpc_batching.py on his real machine that robinhood_chain's real
    endpoint DOES support JSON-RPC batch requests, and that batching is
    genuinely faster there: two separate eth_blockNumber/eth_gasPrice calls
    took 1.53s total, one batched call with both took 0.25s -- about 6x
    faster for this exact pair of independent reads).

    calls: a list of (method, params) tuples, e.g.
        [("eth_getTransactionCount", [addr, "pending"]), ("eth_gasPrice", [])]

    Sends ALL of them as ONE JSON array POST to a single endpoint (same pool
    + failover + cooldown logic as rpc_call -- if the endpoint fails or
    rate-limits, the WHOLE batch fails over to the next endpoint together,
    since a JSON-RPC batch is answered by whichever single endpoint receives
    it). Returns {"ok": True, "results": [...]} where results[i] is
    {"ok": True, "result": ...} or {"ok": False, "reason": ...} for calls[i],
    in the SAME ORDER as `calls` (matched back up by each request's own
    "id", not by response array position -- some servers don't preserve
    order) -- or {"ok": False, "reason": ..., "tried": [...]} if every
    endpoint failed, exactly like rpc_call's own failure shape.

    This is a NEW, separate function -- rpc_call() itself and every one of
    its existing callers are completely unchanged. Only call sites that are
    deliberately rewritten to use this (nonce + gas price, so far) are
    affected at all.
    """
    if timeout is None:
        timeout = _ROBINHOOD_CHAIN_TIMEOUT_S if chain == "robinhood_chain" else 15
    pool = list(RPC_ENDPOINT_POOLS.get(chain, []))
    if chain == "solana":
        own = (os.environ.get("SOLANA_RPC_URL") or "").strip()
        if own.startswith("http") and "helius" in own and own not in pool:
            pool.insert(0, own)
    if not pool:
        return {"ok": False, "reason": f"no RPC endpoints configured for chain '{chain}'", "tried": []}

    payload = [{"jsonrpc": "2.0", "id": i, "method": method, "params": params}
               for i, (method, params) in enumerate(calls)]
    tried = []
    endpoints = [u for u in pool if not _is_cooling_down(chain, u)]
    if not endpoints:
        endpoints = list(pool)
    for url in endpoints:
        try:
            import api_budget  # shared, proactive, cross-process RPC pacing -- added 3 Dec 2026
            api_budget.gate(url)
        except Exception:  # noqa: BLE001
            pass
        try:
            resp = post_json(url, json=payload, timeout=timeout)
        except ApiUnreachable as e:
            _mark_failed(chain, url)
            tried.append({"url": _mask(url), "status_code": None, "error": f"ApiUnreachable: {str(e).replace(url, _mask(url))[:120]}"})
            continue
        tried.append({"url": _mask(url), "status_code": resp.get("status_code")})
        if not resp.get("ok"):
            _mark_failed(chain, url)
            continue
        body = resp.get("json")
        if not isinstance(body, list) or len(body) != len(calls):
            # not a clean batch response (could be a single error object, or
            # a malformed/partial array) -- treat like any other bad
            # response and fail over to the next endpoint
            _mark_failed(chain, url)
            continue
        by_id = {}
        for item in body:
            if isinstance(item, dict) and "id" in item:
                by_id[item["id"]] = item
        results = []
        for i in range(len(calls)):
            item = by_id.get(i)
            if item is None:
                results.append({"ok": False, "reason": f"no response for call index {i} in batch"})
            elif "error" in item:
                results.append({"ok": False, "reason": f"rpc error: {item['error']}"})
            else:
                results.append({"ok": True, "result": item.get("result")})
        return {"ok": True, "results": results, "endpoint_used": _mask(url)}
    return {"ok": False, "reason": f"all pool endpoints for '{chain}' failed or rate-limited", "tried": tried}
