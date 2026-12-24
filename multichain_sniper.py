"""Fast multi-chain sniper: Solana (non-pump launchpads incl. StonkFun/LaunchLab), BSC, Base, Robinhood Chain.

Same lanes, books, stakes and EXIT ENGINE as the pump.fun sniper (executor.paper_ledger early rules,
books Core 1/2/3 + Compound), but fed by price-action instead of wallet data:
  * GeckoTerminal new_pools per chain (free, keyless, 30 calls/min -> we use ~12/min)
  * StonkFun's own keyless /tokens?sort=newest feed (pre-graduation launches with market data)
Entry = confirmations on live pool data (buy pressure, unique buyers, velocity, volume vs liquidity,
freshness, growth since first seen) + GoPlus honeypot/tax gate on EVM chains.

HONEST LIMITS: GeckoTerminal only lists a coin once it has a DEX pool, so four.meme / launchpad
bonding-curve phase BEFORE the pool exists is not seen; new_pools returns the newest ~20 pools per
call, so on very busy chains some launches are missed. Thresholds are untuned guesses until the
24h data is analysed.

LIVE WIRING (8 Nov 2026, Ali): act() is PAPER ONLY by default -- this has not changed. A real
buy additionally fires ONLY when ALL of these hold at once: (1) the book/lane is listed in the
LIVE_BOOKS env var (e.g. LIVE_BOOKS=compound, or LIVE_BOOKS=compound,sprint,core1,core2), (2)
for sprint/core1/core2 specifically, the Phase-1 $300 cascade live-pause is not set (see
executor.books.is_cascade_live_paused() / clear_cascade_live_pause() -- auto-set the instant the
cascade fires, cleared ONLY by Ali's explicit go, no timeout), (3) the coin's chain is
robinhood_chain or base (the only two chains with a real buy/sell path at all -- solana is
data/pattern-ID only and is NEVER live-armed, bsc has no real adapter either), and (4)
executor.config.EXECUTOR_CONFIG.ready_for_chain(chain) passes (EXECUTION_ENABLED=true + the real
EXECUTION_RHC_PRIVATE_KEY/EXECUTION_BASE_PRIVATE_KEY is set). A real buy's success/failure is
recorded on the paper position (live, live_attempted, live_ok, live_reason, live_tx,
live_amount_tokens) via paper_ledger.update_live_fields(); any failure or exception in the real
path is swallowed and never blocks or breaks the paper trade it mirrors. The matching real sell
lives in executor.paper_ledger._sell().
"""
import os, time, json, datetime, threading, traceback
from collections import deque
from typing import Optional

import state
import reasoning_log

GT_SLUGS = {"solana": "solana", "bsc": "bsc", "base": "base"}

# 18 Nov 2026 (Ali, explicit instruction): pure observation logging, added to let a FUTURE
# session measure sprint's real candidate-qualification rate (age_min<=10 AND confirmations>=5,
# see Scanner.evaluate()'s lanes logic below) -- real data on this never existed anywhere in the
# codebase, which blocked building a trustworthy Phase 2 time estimate (compound+sprint). This
# function is write-only and read by nothing in the live decision path: it never returns a value
# used by any caller, is wrapped in try/except so a failure here can NEVER raise into or alter
# the real scan/buy/sell loop, and does not touch .gem_alert_state.json or any other file the
# live bot reads from. Ali's explicit requirement: "paper trade or anything should not overlap
# with the real trading and creating a mess and a havoc for us" -- satisfied by this being
# strictly additive (one new append-only file, logs/candidate_eval.jsonl) and never read back by
# any part of this bot.
_CANDIDATE_EVAL_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "candidate_eval.jsonl")
# 4 Dec 2026 (Ali, real incident -- the robinhood_chain young+weak-confirmation gate below
# (added 30 Nov 2026) silently drops a coin with ZERO trace anywhere, which made it
# impossible to measure how much real robinhood_chain volume it's actually cutting. Separate,
# dedicated log file (NOT candidate_eval.jsonl) so this visibility addition can never alter
# the meaning of the existing no-pop/win-rate analysis, which reads candidate_eval.jsonl as
# "candidates that were evaluated", not "candidates that were rejected before evaluation".
_RHC_GATE_REJECT_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "rhc_young_weak_conf_rejected.jsonl")


def _log_candidate_eval(p: dict, now: float, age_min: float, confirmations, lanes) -> None:
    # 18 Nov 2026 (fix, same day): pytest sets PYTEST_CURRENT_TEST for every test it runs --
    # guard on it so running the test suite can NEVER write synthetic/fixture candidates into
    # this real log, no matter which test calls Scanner.evaluate() directly or whether that
    # test remembers to monkeypatch _CANDIDATE_EVAL_LOG. Confirmed real contamination from
    # exactly this gap tonight: 45 fixture rows (ts=10000.0, addrs like "0xrh30k"/"SolBig")
    # from 3 separate test-suite runs landed in the real logs/candidate_eval.jsonl before this
    # guard existed. File was truncated clean once found; this stops it recurring.
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    # 19 Nov 2026 (Ali, explicit instruction): added mcap/liq -- both already present on `p`
    # (Scanner.evaluate() reads them at its very first line: mcap, liq = p.get("mcap"), p.get("liq")),
    # just never logged here before. This is purely additive to the row shape -- nothing else
    # about what gets logged or when changes.
    try:
        rec = {
            "ts": now,
            "chain": p.get("chain"),
            "addr": p.get("addr"),
            "mcap": p.get("mcap"),
            "liq": p.get("liq"),
            "age_min": round(age_min, 2) if age_min is not None else None,
            "confirmations": list(confirmations) if confirmations is not None else None,
            "n_confirmations": len(confirmations) if confirmations is not None else None,
            "lanes": list(lanes) if lanes else [],
            "qualifies_sprint": bool(lanes and "sprint" in lanes),
            # 1 Dec 2026 (Ali: "there must be something existing in our data... find and analyze"
            # -- the no-pop pattern investigation): these 5-min trade-pressure fields are already
            # read into p at the top of Scanner.evaluate() (buys5/sells5/buyers5/vol5/chg5/chg1h)
            # and used to DECIDE confirmations/lanes above, but were never themselves logged here --
            # so every past no-pop-vs-winner comparison could only see the final yes/no confirmation
            # tags, never the actual underlying numbers that produced them. Purely additive (same
            # convention as the 19 Nov mcap/liq addition above): reads fields already present on p,
            # changes nothing about what gets logged for confirmations/lanes/mcap/liq, and changes
            # no trading decision at all. Lets a future pattern search test the real numbers
            # ("5-min buyer count under X", "5-min volume under $Y") instead of only the coarser
            # boolean tags, once enough post-deploy data accumulates.
            "buys5": p.get("buys5"),
            "sells5": p.get("sells5"),
            "buyers5": p.get("buyers5"),
            "vol5": p.get("vol5"),
            "chg5": p.get("chg5"),
            "chg1h": p.get("chg1h"),
        }
        os.makedirs(os.path.dirname(_CANDIDATE_EVAL_LOG), exist_ok=True)
        with open(_CANDIDATE_EVAL_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:  # noqa: BLE001 -- logging must never break the real scan/decision loop
        pass
RHC_CANDIDATES = ("robinhood-chain", "robinhood", "robinhood_chain")
# 28 Oct 2026 (Ali): 1,023 early-sniper trades across all four chains, full history, show bsc/base/
# robinhood_chain are not viable -- bsc is a flat 0% win rate across 37 trades (every single one a
# loss, -$1,073 total); base and robinhood_chain both have >55% of their trades die unpriced before
# ever getting a chance to win, and lose money overall (-$1,045 and -$2,517) despite higher win rates
# than solana, because the wins aren't big enough to cover that dead-on-arrival rate. solana is the
# only chain with real volume (753 trades) and no single-chain catastrophe -- still losing overall
# (-$11,047, 15.5% win rate) but that is a strategy-tuning problem, not "this chain cannot work at
# all" the way bsc/base/robinhood_chain's numbers show. Disabled by default; re-enable one chain by
# removing it from DISABLED_CHAINS (env override) if/when its numbers improve enough to justify it.
# 28 Oct 2026: robinhood_chain re-enabled -- layers/layer14_revival.fetch_dexscreener_batch now
# falls back to GeckoTerminal per-token when DexScreener has no pool indexed yet (the actual cause
# of its 59% dead-on-arrival rate, not a strategy problem -- see that module's GT_FALLBACK_CHAINS
# comment). bsc/base remain disabled on their own merits (bsc: 0% win rate flat; base: still losing
# overall even accounting for its dead-on-arrival rate).
# 28 Oct 2026 (Ali): base re-enabled -- its growth+volume gate (Scanner.evaluate(), a few
# lines below) is now attached, fitted to the chain-specific evidence (91.7% win / +$493.02
# net on that slice, vs 8.3% win / -$1,538.37 on everything else). bsc stays disabled: its
# full-history win rate was a flat 0% (37/37 losses, -$1,073.49) with no filtered slice found
# that flips it, unlike base and robinhood_chain.
#
# 29 Oct 2026 (Ali): solana stays in this set's POLLING (slugs), but is now separately gated
# OFF from the books inside Scanner.evaluate() (MC_SOLANA_ENABLED, default 0) -- it was never
# chain-disabled like bsc because the separate layers/layer17_early_entry.py pipeline (a
# different solana feed) DOES have a real, evidenced gate and must keep trading. This file's
# OWN solana path never had an equivalent gate and was costing -$17,404.56 (972 trades, 12.1%
# win) unfiltered into every module. See the gate's own comment a few lines below for the full
# audit.
# 8 Dec 2026 (Ali, explicit instruction): real execution restricted to base + robinhood_chain
# only -- no solana in the real loop's calls, cycle, or execution. Safe to add here: solana real
# TRADING in this file was already blocked (MC_SOLANA_ENABLED default 0, see the gate a few lines
# below and its full audit above -- solana's own real history here was -$17,404.56, 972 trades,
# 12.1% win, already fully gated off from acting). This only stops POLLING solana (the GT fetch
# in run_loop's slugs dict), which was pure wasted GeckoTerminal call volume on an already
# trade-disabled chain, competing with base/robinhood_chain for the same already-at-ceiling
# budget. layer17_early_entry.py's own solana pipeline is confirmed separate (no import of this
# file or GT_SLUGS) and is unaffected by this change.
# 25 Dec 2026 (Ali-requested train/test re-validation): base re-disabled. The growth+volume
# gate above (91.7% win / +$493.02, documented 28 Oct) is still active in code but is no
# longer delivering those results -- full real-chain re-validation on 19 Nov-24 Dec data
# (108 trades, chronological 60/40 split) found base's actual weekly win rate ranging
# 0%-37.5%, never near 91.7%, including its single largest week (n=68, 30 Nov) at only
# 5.9%. No other filter dimension (mcap/liq ratio, n_confirmations, age) survived
# train/test validation for base either -- nothing clean enough to re-fit the gate to.
# Pausing base entirely rather than guessing at a replacement; re-enable (remove "base"
# below) only once a genuinely validated base-specific pattern is found, the same bar
# robinhood_chain and base itself were held to on 28 Oct.
DISABLED_CHAINS = {c.strip() for c in os.environ.get("MC_DISABLED_CHAINS", "bsc,solana,base").split(",") if c.strip()}
# 9 Nov 2026 (Claude, dead-on-arrival guard -- see act()'s own comment for the full incident
# review): scoped to the chains the real incidents happened on. robinhood_chain already has
# fetch_dexscreener_batch's GT fallback (e55d07a, 27 Oct) -- that fix alone did NOT fully close
# the gap (all 8 real written_off incidents found happened after it landed), so this precheck is
# additive, not redundant. base included for the same reason (same real incident pattern found on
# it too). solana is paper/pattern-only here and already excluded earlier in this file by its own
# gate; bsc stays out since it's disabled by default already (0% win rate, unrelated reason).
DEAD_ON_ARRIVAL_PRECHECK_CHAINS = {"robinhood_chain", "base"}
DEAD_ON_ARRIVAL_CACHE_TTL_SEC = 30 * 60  # matches paper_ledger.py's write-off cache-set TTL expectation


def _f(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


def _num(x) -> Optional[float]:
    try:
        return float(x) if x is not None else None
    except (TypeError, ValueError):
        return None


def _ts(s) -> Optional[float]:
    if not s:
        return None
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def parse_pools(gt_json, chain: str) -> list:
    """GeckoTerminal pools JSON -> normalized candidate dicts."""
    out = []
    for pool in (gt_json or {}).get("data", []) or []:
        a = pool.get("attributes") or {}
        rel = ((pool.get("relationships") or {}).get("base_token") or {}).get("data") or {}
        rid = rel.get("id") or ""
        addr = rid.split("_", 1)[1] if "_" in rid else None
        if not addr:
            continue
        m5 = (a.get("transactions") or {}).get("m5") or {}
        out.append({
            "chain": chain, "addr": addr, "name": a.get("name") or addr[:8], "src": "gt", "pool": a.get("address"),
            "dex": (((pool.get("relationships") or {}).get("dex") or {}).get("data") or {}).get("id"),
            "mcap": _num(a.get("market_cap_usd")) or _num(a.get("fdv_usd")),
            "liq": _num(a.get("reserve_in_usd")),
            "created": _ts(a.get("pool_created_at")),
            "buys5": m5.get("buys"), "sells5": m5.get("sells"), "buyers5": m5.get("buyers"),
            "vol5": _num((a.get("volume_usd") or {}).get("m5")),
            "chg5": _num((a.get("price_change_percentage") or {}).get("m5")),
            "chg1h": _num((a.get("price_change_percentage") or {}).get("h1")),
        })
    return out


def parse_stonk(body) -> list:
    toks = (body or {}).get("data") or (body or {}).get("tokens") or []
    out = []
    for t in toks:
        if not isinstance(t, dict) or not t.get("mint"):
            continue
        m = t.get("market") or {}
        out.append({
            "chain": "solana", "addr": t["mint"], "name": t.get("symbol") or t.get("name") or t["mint"][:8],
            "src": "stonkfun", "dex": "stonkfun", "mcap": _num(m.get("marketCapUsd")),
            "liq": _num(m.get("liquidityUsd")), "created": _ts(t.get("createdAt")),
            "vol24": _num(m.get("volume24hUsd")), "grad": _num(t.get("graduationProgress")),
            "buys5": None, "sells5": None, "buyers5": None, "vol5": None, "chg5": None, "chg1h": None,
        })
    return out


class Scanner:
    def __init__(self):
        self.hist = {}      # (chain, addr) -> deque[(ts, mcap)]
        self.first = {}     # (chain, addr) -> (ts, mcap)

    def see(self, p: dict, now: float):
        k = (p["chain"], p["addr"])
        if p.get("mcap"):
            self.first.setdefault(k, (now, p["mcap"]))
            h = self.hist.setdefault(k, deque(maxlen=40))
            h.append((now, p["mcap"]))
        return k

    def _evaluate_inner(self, p: dict, now: float) -> Optional[dict]:
        k = self.see(p, now)
        mcap, liq = p.get("mcap"), p.get("liq")
        cap = _f("MC_MAX_MCAP_USD", 60_000)
        # Oct 13 2026: 60k stops the moonshot lanes chasing (all 13 first-run entries above $50k lost), but real
        # runners also keep running after 60k. Solana coins up to MC_MOMENTUM_MAX_MCAP_USD may enter ONLY the
        # core1 momentum bucket and only with >=4 confirmations -- its own bucket so the data can judge it.
        chain = p["chain"]
        rhc = chain in ("robinhood", "robinhood_chain")
        # Oct 13 2026 winners replay: Robinhood runners open above $60k (MOW/VRAX/CLAUDIA) and Solana runners
        # can open above $250k (LOAD/Orca CLAUDIA). Both get their own PROBE-size lanes (needs 5 confirmations).
        wide_cap = _f("MC_RHC_MAX_MCAP_USD", 250_000) if rhc else _f("MC_BIG_MAX_MCAP_USD", 1_000_000) if chain == "solana" else cap
        big = bool(mcap and mcap > (_f("MC_MOMENTUM_MAX_MCAP_USD", 250_000) if chain == "solana" else cap) and mcap <= wide_cap)
        momentum = bool(mcap and mcap > cap and chain == "solana"
                        and mcap <= _f("MC_MOMENTUM_MAX_MCAP_USD", 250_000))
        if not mcap or mcap < _f("MC_MIN_MCAP_USD", 3000) or (mcap > cap and not momentum and not big):
            print(f"[multichain] filtered: min_mcap_floor chain={chain} addr={p.get('addr')} mcap={mcap} liq={liq}", flush=True)
            return None
        # 29 Oct 2026 (Ali): "if any of these [smart wallet, dev reputation, verified virality]
        # should highlight for that particular coin ... that module should be working on this,
        # on that coin specifically, not bifurcating it to any other module" -- the chain-specific
        # gates below (base growth+volume, robinhood_chain mcap floor, solana blocked) are a
        # DIFFERENT decision from the quality-signal check here and must stay untouched; this is
        # the one required override path, placed before any of those gates so a real smart-wallet
        # hit is never thrown away by a chain filter it happens to fail.
        #
        # evm_wallets.hit_n is the free, keyless, already-built base/bsc/robinhood_chain analogue
        # of layer17's smart-wallet signal (GeckoTerminal pool trades, wallet early in >=3 winning
        # pools -> "smart"). Checked the real evidence before wiring this in: 8 smart_wallet-tagged
        # multichain trades exist all-time (all robinhood_chain; 0 base/bsc/solana hits so far),
        # 37.5% win / -$124.24 net -- thin and not yet profitable, same shape as layer17's own
        # smart_wallet result (also thin, also net-negative). CRITICALLY, 6 of those 8 (75%) sit
        # BELOW the robinhood_chain $30k mcap floor and were being thrown away by that gate before
        # ever reaching a book -- no evidence was accumulating on them at all. Routing smart_wallet
        # hits into the dev_list book (shared with layer17's own quality-signal routing) regardless
        # of chain-gate outcome fixes that: the coin trades on this signal alone, specifically, and
        # real evidence keeps accumulating the way Ali asked for ("should also start working and
        # giving some analysis on the paper testing at least"), without touching core1/core2/sprint/
        # compound's existing filtered routing for anything else.
        if p.get("pool"):
            try:
                import evm_wallets
                if evm_wallets.hit_n(state, chain, p["pool"], now) >= 1:
                    age_min_sw = max(0.0, (now - (p.get("created") or self.first[k][0])) / 60.0)
                    raw_snapshot_sw = {"buys5": p.get("buys5"), "sells5": p.get("sells5"), "buyers5": p.get("buyers5"),
                                        "vol5": p.get("vol5"), "vol24": p.get("vol24"), "chg5": p.get("chg5"), "chg1h": p.get("chg1h")}
                    return {"chain": p["chain"], "addr": p["addr"], "name": p["name"], "src": p["src"], "mcap": mcap,
                            "liq": liq, "age_min": round(age_min_sw, 1), "confirmations": ["smart_wallet"],
                            "lanes": ["dev_list"], "lane": "dev_list", "potential": "smart_wallet_signal",
                            "tier": "probe", "raw": raw_snapshot_sw}
            except Exception:  # noqa: BLE001
                pass
        # 29 Oct 2026 (Ali): second quality-signal source for the same bypass module, per his
        # instruction to wire in "multiple good enough free ones" once the first (smart_wallet,
        # above) was live. trend_feeds.py is a free, keyless, already-built virality detector
        # (Google Trends/Reddit/Wikipedia/Bluesky/Mastodon/trends24-Twitter-mirror/TikTok) that
        # already feeds layer17's solana pipeline's "narrative_first" tag (worker_early_watch.
        # claim_trend_term, state key trend_first_v1, keyed by TERM not by chain/pipeline -- so
        # "first coin anywhere to match a trending phrase" is exactly the right semantics here,
        # shared cleanly across both pipelines rather than needing a second dedup mechanism).
        # layer17's own narrative_first evidence: 4 trades/3 coins, 25% win, +$9.59 net -- real
        # but too thin alone to gate on; same principle as smart_wallet above: wire it in so
        # evidence accumulates on base/bsc/robinhood_chain too, where it has never run at all
        # (GeckoTerminal's new_pools feed has a name/symbol field, matched the same way layer17
        # matches mint/symbol against trending terms).
        #
        # Honest scope note: dev-reputation (good_dev/repeat_grad) does NOT get the same
        # treatment here -- layer17's dev-reputation signals are keyed off creator/deployer
        # wallet addresses from pump.fun-style launch logs (early_log/*.jsonl, dev_rank.py),
        # and GeckoTerminal's new_pools feed (this file's only data source) carries no
        # creator/deployer field at all for base/bsc/robinhood_chain. Wiring dev-reputation in
        # here would require a genuinely new data source (e.g. on-chain contract-deploy tracing
        # via a block explorer API), not just reusing existing code -- flagged rather than
        # silently skipped.
        try:
            import worker_early_watch as _wew
            terms = _wew.hot_terms()
            if terms:
                nm = (p.get("name") or "")
                sq = "".join(ch for ch in nm.lower() if ch.isalnum())
                hit_term = None
                for t in terms:
                    if " " in t and len(t) >= 7 and t.replace(" ", "") in sq:
                        hit_term = t
                        break
                if hit_term and _wew.claim_trend_term(hit_term, f"{chain}:{p['addr']}"):
                    age_min_nf = max(0.0, (now - (p.get("created") or self.first[k][0])) / 60.0)
                    raw_snapshot_nf = {"buys5": p.get("buys5"), "sells5": p.get("sells5"), "buyers5": p.get("buyers5"),
                                        "vol5": p.get("vol5"), "vol24": p.get("vol24"), "chg5": p.get("chg5"), "chg1h": p.get("chg1h")}
                    return {"chain": p["chain"], "addr": p["addr"], "name": p["name"], "src": p["src"], "mcap": mcap,
                            "liq": liq, "age_min": round(age_min_nf, 1), "confirmations": ["narrative_first"],
                            "lanes": ["dev_list"], "lane": "dev_list", "potential": "narrative_first_signal",
                            "tier": "probe", "raw": raw_snapshot_nf}
        except Exception:  # noqa: BLE001
            pass
        # 28 Oct 2026 (Ali): systematic audit of every confirmation tag, tag combination, and
        # numeric field survivable on closed trade records (mechanical tags turned out to carry
        # almost no edge once isolated per chain -- the earlier 'growth' finding was a base-chain
        # effect, not solana/robinhood_chain; see git history for the full reversal). The one
        # clean, chain-specific, real-sample-size signal that DID hold up: robinhood_chain entry
        # mcap bucketed by size (n=163 all-time):
        #   <5k: 0.0% win  5-10k: 5.6%  10-20k: 14.8%  20-50k: 39.1%  >=50k: 48.3% win, net +$230.87
        # >=50k is the ONLY profitable filtered slice found anywhere in this audit for this chain.
        # Solana showed the opposite shape (worst at both extremes, best at 10-20k, but even
        # that best bucket stays net-negative at -$3,461.63/113 trades) -- no mcap or tag filter
        # found makes solana profitable; this is a genuine negative result, not an oversight.
        #
        # 28 Oct 2026 (Ali, later same day): re-audited after ~50hrs/185 trades/130 unique
        # coins accumulated (vs n=24 when >=50k was first set) because the >=50k slice's win
        # rate was visibly eroding as more trades came in (56.3% -> 54.5% -> 40.0% across three
        # checkpoints). Re-bucketing on the larger sample found the >=50k floor was cutting out
        # a BETTER-performing band: unique-coin win rate by mcap band, no-biglaunch, any age:
        #   $0-30k: 11.2% win (bad, correctly excluded)  $30-50k: 55.0% win  $50-70k: 39.3% win
        # Lowered the floor to $30k. Full comparison at the new floor (n=71 trades/48 coins):
        # 45.1% win trade-level / 45.8% coin-level, net +$220.82 -- vs the old >=50k floor's
        # eroded n=35/21-coin, 40.0% win, +$279.91. Bigger, more trustworthy sample, similar or
        # better rate. Fail side (mcap<30k or biglaunch) stayed at 10.5% win / -$3,109.18 net on
        # n=114/82 coins -- the floor change is a real reclassification, not noise.
        if rhc and mcap < _f("MC_RHC_MIN_MCAP_USD", 30_000):
            print(f"[multichain] filtered: rhc_mcap_floor chain={chain} addr={p.get('addr')} mcap={mcap} liq={liq}", flush=True)
            return None
        # 31 Oct 2026 (Ali): combined the $30k floor above (still correct, re-confirmed on the
        # newest data too) with a NEW $50k ceiling -- Ali's ask was "a combination... a slab...
        # from your finding to the previous finding" rather than picking one over the other.
        # Fine-grained mcap slab on robinhood_chain's most recent real trades (n=24, both the
        # current state and the Oct 26 pre-reset snapshot combined):
        #   $30-40k: 72.7% win, EV/$1=+0.68 (n=11)   $40-50k: 50.0% win, EV/$1=+0.11 (n=6)
        #   $50-60k: 0.0% win, EV/$1=-0.64 (n=7, 6 unique coins, every one a loss)
        # A clean, monotonic decay, not noise -- and it reconciles with the 28 Oct history
        # above, not contradicts it: that audit already showed the old >=$50k floor's win rate
        # eroding over time (56.3% -> 54.5% -> 40.0% across its own checkpoints) before the
        # floor was dropped to $30k with no ceiling. This is that same erosion continuing past
        # where that audit left off, now crossing into a real negative band. $30-50k (where
        # both the old and new data agree) stays open; only $50k+ is newly excluded.
        if rhc and mcap >= _f("MC_RHC_MAX_MCAP_USD_FLOOR", 50_000):
            print(f"[multichain] filtered: mcap_ceiling chain={chain} addr={p.get('addr')} mcap={mcap} liq={liq}", flush=True)
            return None
        # 28 Oct 2026 (Ali): asked to combine filters on robinhood_chain to push the >=50k
        # win rate higher. Within that >=50k slice (n=29), every mechanical confirmation is
        # universal (need=5 already forces pressure/buyers/velocity/volume/fresh on all of
        # them) so there's no variance left to filter on there -- but the 'big' launch lane
        # (separate code path, bypasses tier_of()) is a clean, consistent loser: ALL of
        # robinhood_chain's biglaunch trades ever recorded (n=2, both historically, not just
        # in this bucket) lost (0% win, -$15.60 combined). Excluding big lifts the >=50k slice
        # from 48.3% win/+$230.87 to 51.9% win/+$246.48 (n=27). n=2 for biglaunch itself is
        # small, but it's the chain's ENTIRE biglaunch history, not a cherry-picked slice, and
        # the lane is already structurally separate (its own tier/sizing), so this is a real
        # exclusion, not overfitting. No historical robinhood_chain trades exist above $100k
        # entry mcap, so a higher floor can't be tested further with this data.
        if rhc and big:
            print(f"[multichain] filtered: biglaunch_exclusion chain={chain} addr={p.get('addr')} mcap={mcap} liq={liq}", flush=True)
            return None
        # 26 Oct 2026: of tonight's catastrophic (<-75%) losses, 14 were real liquidity
        # drains (rug_liquidity/stop_loss, some within 40s of entry) that got through the
        # old $2500 floor -- too low for how fast a thin Base/BSC/Solana pool can empty.
        # Raised to $4000 AND applied to every src with a reported liq (not just "gt") --
        # stonkfun carries its own real liq field and was skipping this check entirely.
        # liq is None only when the source genuinely doesn't report it; that still passes
        # (fails open), same principle as the layer17 _free liquidity gate from earlier
        # tonight -- missing data never silently blocks a whole source, only a real thin
        # reading does.
        if liq is not None and liq < _f("MC_MIN_LIQ_USD", 4000):
            print(f"[multichain] filtered: liq_floor chain={chain} addr={p.get('addr')} mcap={mcap} liq={liq}", flush=True)
            return None
        # 11 Nov 2026 (Ali): compound's win rate had dropped from its genuine 61.3%-era
        # performance; investigation found the real cause was NOT the trim/exit logic
        # (ruled out: matched compound-vs-sprint pairs on the SAME coin closed at the
        # SAME final price regardless of differing stop levels -- the coin crashes through
        # both stops in a single price-check tick, so no stop-level tweak can catch it).
        # The real, chronologically-validated signal: entry_mcap / liquidity_usd ratio.
        # Checked on 254 real historical trades (Nov 6-9, base+robinhood_chain, compound
        # ~48% of sample), proper train/test split (train on older 60%, test only on
        # later unseen 40%): rejecting ratio>=1.7 on the TEST set alone (genuinely
        # out-of-sample) gave a kept bucket outperforming baseline win rate while the
        # rejected bucket was a real net loser (~-$166 to -$338 depending on exact
        # snapshot, 22-25% win rate vs kept's 43-44%). A tighter threshold (1.3x) looked
        # even better on the training slice alone but failed the same out-of-sample test
        # (would have thrown away real profit) -- 1.7x is the threshold that actually
        # survived validation, not the one that looked best on data it had already seen.
        # liq==0 or missing mcap/liq fails open (same principle as the floor check above):
        # missing data never silently blocks an entry, only a real thin-relative-to-mcap
        # reading does.
        # 12 Nov 2026 (Claude, Ali's liquidity-rug loss review): real-data finding -- of
        # compound/sprint/core1's 130 trades since the 1.7x ceiling went live (Nov 11),
        # the entries landing in the 1.4-1.7x band (still allowed through) were a genuine
        # net loser: 10 trades, 20% win rate, -$727.38 combined -- including all 6 of
        # compound's "liquidity $0"/"liquidity $1" rug-pull closes, which looked perfectly
        # healthy at entry (liq $22k-30k, well above the $4k floor) but all shared this
        # same elevated mcap/liq ratio right before the pool got drained live. Chronologically
        # validated the SAME way the original 1.7x threshold was (60/40 train/test split,
        # tested only on genuinely unseen data): tightening to 1.4x holds up out-of-sample
        # -- test-set cut bucket was -$537.58 at 15.4% win rate, test-set kept bucket's pnl
        # was HIGHER than the current 1.7x baseline, not lower. Cuts ~27% of these 3
        # modules' entry volume (35 of 130 trades in the full dataset), all from the
        # already-proven-worse 1.4-1.7x band -- the profitable 1.0-1.2x core of the signal
        # (82.5% win rate, +$4,957.98 in compound alone) is completely untouched.
        if liq is not None and liq > 0 and mcap is not None:
            if (mcap / liq) >= _f("MC_MAX_MCAP_LIQ_RATIO", 1.4):
                print(f"[multichain] filtered: mcap_liq_ratio chain={chain} addr={p.get('addr')} mcap={mcap} liq={liq} ratio={round(mcap/liq,3)}", flush=True)
                return None
        created = p.get("created") or self.first[k][0]
        age_min = max(0.0, (now - created) / 60.0)
        if age_min > _f("MC_MAX_AGE_MIN", 60):
            return None
        # 28 Oct 2026 (Ali): asked to find an additional confident signal for robinhood_chain
        # on top of the existing >=$50k mcap floor. Within that bucket (n=27, excluding
        # biglaunch), age_min shows a real, gradual (not cliff-shaped) effect:
        #   age>=1.5min: 53.8% win/+$247.76  age>=1.75min: 55.6%/+$238.29  age>=2.0min: 56.3%/+$238.40
        # vs the 1-2min bucket alone (45.5% win, only +$8.08 net). This is specific to the
        # >=$50k bucket -- across ALL robinhood_chain trades (any mcap), age shows the OPPOSITE
        # shape (1-2min is best, >5min is worst), so this is a real interaction, not a general
        # "wait longer" rule. age_min>=2.25 looked even better (100% win) but n=4 is too thin to
        # trust; 2.0 is the last point before the sample gets unreliably small.
        #
        # 28 Oct 2026 (Ali, later same day): RETIRED after the mcap floor dropped to $30k.
        # Re-tested age thresholds on the new, larger $30k+ bucket (n=48 coins) -- age no
        # longer helps: age>=0min (i.e. no floor) gives 45.8% win/+$220.82 on n=48 coins,
        # age>=2min gives 44.1% win/+$163.06 on a shrunk n=34, age>=3min gives 52.9% on a
        # thin n=17. The age effect found above was specific to the old $50k-only bucket and
        # did not generalize once the mcap floor was corrected -- gating on it now would only
        # throw away sample for no real gain. Left as a disabled env override
        # (MC_RHC_MIN_AGE_MIN defaults to 0 = no gate) rather than deleted, in case a future,
        # larger sample finds a real age interaction again.
        if rhc and age_min < _f("MC_RHC_MIN_AGE_MIN", 0.0):
            return None
        # 25 Dec 2026 (Ali-requested train/test re-validation): full real-chain history
        # (19 Nov-24 Dec, 325 robinhood_chain trades, chronological 60/40 split) shows a
        # genuine, out-of-sample-confirmed age-window effect, distinct from the 28 Oct
        # finding above (which used a much smaller n=48 sample and did not hold up):
        #   age 2-5min:   train n=56  53.6% win / +62.9% avg pct   test n=31  54.8% win / +29.4% avg pct
        #   age 5-15min:  train n=112 35.7% win / +27.9% avg pct   test n=81  22.2% win / +1.6%  avg pct (decaying)
        #   age 15min+:   train n=20  20.0% win / +4.4%  avg pct   test n=18  33.3% win / +4.9%  avg pct
        # The 2-5min band holds on BOTH halves (train and test agree); the 5-15min band is
        # consistently the weak one on both halves. Gated as an env override so it can be
        # tuned/disabled without a code change, same convention as MC_RHC_MIN_AGE_MIN above.
        # Default: reject the 5-15min band only (leaves <2min and 15min+ untouched, since
        # neither showed a clean enough out-of-sample edge in either direction to gate on).
        if rhc and not _f("MC_RHC_AGE_WINDOW_DISABLE", 0.0):
            _rhc_age_lo = _f("MC_RHC_AGE_WINDOW_REJECT_LO", 5.0)
            _rhc_age_hi = _f("MC_RHC_AGE_WINDOW_REJECT_HI", 15.0)
            if _rhc_age_lo <= age_min < _rhc_age_hi:
                return None
        conf = []
        b, s = p.get("buys5"), p.get("sells5")
        if b is not None and s is not None and b >= _f("MC_MIN_BUYS5", 12) and b >= 1.3 * max(s, 1):
            conf.append("pressure")
        if (p.get("buyers5") or 0) >= _f("MC_MIN_BUYERS5", 8):
            conf.append("buyers")
        c5 = p.get("chg5")
        if c5 is not None and _f("MC_MIN_CHG5", 15) <= c5 <= _f("MC_MAX_CHG5", 400):
            conf.append("velocity")
        if c5 is not None and c5 > _f("MC_MAX_CHG5", 400):
            return None                                   # already exploded: don't chase
        v5 = p.get("vol5")
        vol = v5 if v5 is not None else p.get("vol24")
        if vol and (vol >= _f("MC_MIN_VOL_USD", 3000) or (liq and vol >= 0.25 * liq)):
            conf.append("volume")
        if age_min <= 15:
            conf.append("fresh")
        t0, m0 = self.first[k]
        if now - t0 >= 40 and mcap >= 1.25 * m0:
            conf.append("growth")
        # 29 Oct 2026: smart_wallet is no longer added to conf here -- any hit_n>=1 coin already
        # returned early above (its own dev_list-routed quality-signal result), so this branch
        # was unreachable dead code. Removed rather than left in place to avoid implying
        # smart_wallet can still reach core1/core2/sprint/compound's conf-based tiering, which
        # it can't anymore by design.
        if p["src"] == "stonkfun" and (p.get("grad") or 0) >= 0.3:
            conf.append("graduating")
        if b is not None and s is not None and s > 1.5 * max(b, 1):
            return None                                   # being dumped
        # 30 Nov 2026 (Ali: "find out that fast-crash stop_loss pattern and give me a real
        # finding"): real close-log data (price_trace_tail field, first used this session)
        # showed 18 robinhood_chain closes that are instant rugs -- exactly ONE price check
        # after entry, already at 0.23x-0.70x, no decline to catch. Tested blocking all
        # age<5min entries first: FAILED -- that bucket has a BETTER win rate and pnl than
        # age>=5min overall (chronological 50/50, 60/40, 70/30 splits all agree), so a blanket
        # age floor would throw away real profit (matches the 28 Oct 2026 finding above that
        # age-only gating doesn't generalize on the $30k+ bucket -- re-confirmed, not
        # duplicated). The real, validated signal is the INTERACTION: age<5min AND a weak
        # confirmation count (<5) together, not age alone. Checked on 209 real matched
        # robinhood_chain closes (candidate_eval.jsonl joined to shadow_compound_sim.jsonl):
        # this combination is 14/209 trades (6.7% of volume), net -$687.24 as a group (21.4%
        # win rate) vs the +$16,113.69 the rest of the book makes. Direction held across
        # 50/50, 60/40 and 70/30 chronological splits. Narrow and surgical on purpose --
        # does not touch base or solana, does not touch robinhood_chain coins that are either
        # older than 5min OR have 5+ confirmations. Env override (default 0 = gate active, as
        # found) rather than hardcoded, same convention as MC_RHC_MIN_AGE_MIN above, in case a
        # larger sample later shows this needs retiring too.
        if rhc and age_min < _f("MC_RHC_YOUNG_WEAK_CONF_AGE_MIN", 5.0) and len(conf) < _f("MC_RHC_YOUNG_WEAK_CONF_FLOOR", 5.0) and not _f("MC_RHC_YOUNG_WEAK_CONF_DISABLE", 0.0):
            # 4 Dec 2026 (Ali, real incident): visibility-only addition -- logs every real
            # rejection this gate makes to its OWN dedicated file (never candidate_eval.jsonl,
            # see _RHC_GATE_REJECT_LOG comment above). Does not change the gate's decision in
            # any way -- the return None below is completely unchanged; this only records that
            # it happened, so the real current volume this gate cuts can finally be measured.
            # Same pytest guard as _log_candidate_eval uses, for the same reason (never let a
            # test run contaminate this real log).
            if not os.environ.get("PYTEST_CURRENT_TEST"):
                try:
                    os.makedirs(os.path.dirname(_RHC_GATE_REJECT_LOG), exist_ok=True)
                    with open(_RHC_GATE_REJECT_LOG, "a", encoding="utf-8") as _f_log:
                        _f_log.write(json.dumps({
                            "ts": time.time(), "chain": p.get("chain"), "addr": p.get("addr"),
                            "age_min": round(age_min, 2) if age_min is not None else None,
                            "n_confirmations": len(conf), "confirmations": list(conf),
                            "mcap": p.get("mcap"), "liq": p.get("liq"),
                        }) + "\n")
                except Exception:
                    pass
            return None
        need = int(_f("MC_MIN_CONF_STONK" if p["src"] == "stonkfun" else "MC_MIN_CONF", 2 if p["src"] == "stonkfun" else 3))
        if len(conf) < need or (momentum and len(conf) < 4) or (big and len(conf) < 5):
            return None
        # --- Per-chain quality gates (Oct 28 2026) ---
        # A blended (all-chain) "growth + conviction tier" gate was tried first and retired the
        # same day: once isolated per chain, the edge turned out to be almost entirely a
        # base-chain effect -- on solana and robinhood_chain specifically, growth showed NO
        # edge or a negative one (solana: 12.5% win WITH growth vs 12.6% WITHOUT, n=8/348;
        # robinhood_chain: 14.8% WITH vs 25.7% WITHOUT, n=27/136 -- actively worse). Replaced
        # with gates fitted to what each chain's own data actually shows:
        #
        # BASE: growth + volume together is a clean, strong, chain-specific signal (n=24
        # all-time): 91.7% win rate, +$493.02 net -- vs everything else on base (n=48): 8.3%
        # win rate, -$1,538.37 net. This is why base can be re-enabled (see DISABLED_CHAINS)
        # with this gate attached, rather than re-enabled blanket.
        if chain == "base" and not ("growth" in conf and "volume" in conf):
            return None
        # 29 Oct 2026 (Ali): "every other coin which does not even fulfill the criteria should be
        # thrown away ... why is it being shipped to any of the modules?" -- audited whether that
        # rule actually holds for every chain reaching this point. base and robinhood_chain do: a
        # non-passing coin on either chain returns None above and never reaches module/lane
        # assignment below (confirmed against live trade data: zero post-restart leaks on either
        # chain). solana does NOT -- this file has never had a chain-level quality gate for solana
        # at all, unlike the separate layers/layer17_early_entry.py pipeline (a different feed,
        # different trades, which DOES gate solana on mcap$5-20k+conf==3+no hot_meta). Every solana
        # coin landing in THIS file's generic len(conf)>=3 mechanical floor was sailing straight
        # into core1/core2/sprint/compound at full stake, filter or no filter. Checked the actual
        # damage: 972 solana multichain-origin trades, all-time, 12.1% win rate, net -$17,404.56 --
        # the single largest money-loser anywhere in the system, confirmed to be the real cause of
        # sprint/core1/core2/compound's chronic busts (14/5/3/20 busts respectively), not stake
        # sizing. No multichain-origin solana pattern has been found and proven profitable (the
        # repeat_grad lead found 28 Oct is on the SEPARATE layer17 pipeline, not this one, and is
        # itself not yet proven -- see GO_LIVE_CHECKLIST.md SQ0/ST0). Until one is found and
        # evidenced the same way base/robinhood were, solana gets the same treatment bsc already
        # has: blocked from the books entirely. The scanner keeps POLLING solana (so a future audit
        # still has data to mine a pattern from) but every solana coin is refused here, before lane
        # assignment, rather than silently trading unfiltered.
        if chain == "solana" and not _f("MC_SOLANA_ENABLED", 0.0):
            return None
        # 28 Oct 2026 (Ali): raw numeric snapshot at decision time, so future pattern audits
        # can test continuous values (actual buy/sell magnitude, actual $ volume, actual %
        # change) instead of only the boolean confirmation tags -- today's audit hit a wall
        # because these never survived onto the closed trade record. Carried through act()
        # into paper_ledger's tags dict below; harmless if unused.
        raw_snapshot = {"buys5": p.get("buys5"), "sells5": p.get("sells5"), "buyers5": p.get("buyers5"),
                        "vol5": p.get("vol5"), "vol24": p.get("vol24"), "chg5": p.get("chg5"), "chg1h": p.get("chg1h")}
        if big:
            _log_candidate_eval(p, now, age_min, conf + ["biglaunch"], ["core1"])
            return {"chain": p["chain"], "addr": p["addr"], "name": p["name"], "src": p["src"], "mcap": mcap,
                    "liq": liq, "age_min": round(age_min, 1), "confirmations": conf + ["biglaunch"],
                    "lanes": ["core1"], "lane": "core1", "potential": "biglaunch", "tier": "probe", "raw": raw_snapshot}
        if momentum:
            _log_candidate_eval(p, now, age_min, conf + ["momentum"], ["core1"])
            return {"chain": p["chain"], "addr": p["addr"], "name": p["name"], "src": p["src"], "mcap": mcap,
                    "liq": liq, "age_min": round(age_min, 1), "confirmations": conf + ["momentum"],
                    "lanes": ["core1"], "lane": "core1", "potential": "momentum",
                    "tier": "standard" if len(conf) >= 5 else "probe", "raw": raw_snapshot}
        # 8 Nov 2026 (Ali, backtest-confirmed): real closed-trade history showed sprint/core1/
        # core2 letting in entries at as few as 3 confirmations (core1) or 4 (sprint/core2), and
        # those low-confirmation entries were a real, measured drag -- backtesting a 5+
        # confirmation floor against the real 35-trade sprint/core1/core2 history recovered
        # +$60.27 on its own (net -$306.75 vs the real -$367.03), and +$239.51 combined with the
        # cross-book exposure cap in books.stake_usd() (net -$127.52). compound is untouched --
        # its own entry path below (the `if len(conf) >= 3 and "compound" not in lanes` line)
        # keeps its existing 3+ floor, since compound already has a separately-proven positive
        # edge and was not part of what this backtest fixed.
        EARLY_LANES_MIN_CONF = int(_f("EARLY_LANES_MIN_CONF", 5))
        lanes = ["core1"] if len(conf) >= EARLY_LANES_MIN_CONF else []
        if len(conf) >= max(4, EARLY_LANES_MIN_CONF) and age_min <= 15:
            lanes.append("core2")
            if age_min <= 10:
                lanes.append("sprint")
        if len(conf) >= 3 and "compound" not in lanes:
            lanes.append("compound")
        if not lanes:
            _log_candidate_eval(p, now, age_min, conf, [])
            return None
        _log_candidate_eval(p, now, age_min, conf, lanes)
        return {"chain": p["chain"], "addr": p["addr"], "name": p["name"], "src": p["src"], "mcap": mcap,
                "liq": liq, "age_min": round(age_min, 1), "confirmations": conf, "lanes": lanes, "lane": lanes[0],
                "potential": "100x+" if "core2" in lanes else "10x-50x", "tier": tier_of(conf), "raw": raw_snapshot}


    # 16 Dec 2026 (Ali, explicit request): per-trade REASONING LOG -- every candidate the
    # scanner looks at gets one line in logs/trade_reasons.jsonl recording which real signals
    # and thresholds drove the decision and why, win or lose, pass or fail. This wrapper changes
    # NOTHING about the actual entry decision: _evaluate_inner (the original evaluate() body,
    # renamed, byte-for-byte unchanged otherwise) still makes every call, and this method
    # returns its result completely unmodified. Logging-only, wrapped in try/except so a
    # failure here can never raise into or alter the real scan/buy/sell loop (same convention
    # _log_candidate_eval already uses above). The public method name stays "evaluate" so
    # every existing caller (run_loop, the test suite) is unaffected.
    def evaluate(self, p: dict, now: float) -> Optional[dict]:
        result = self._evaluate_inner(p, now)
        try:
            self._log_reasoning(p, now, result)
        except Exception:  # noqa: BLE001 -- logging must never break the real decision loop
            pass
        return result

    def _log_reasoning(self, p: dict, now: float, result: Optional[dict]) -> None:
        """Builds the plain-English reason + real signal/threshold snapshot for one candidate,
        using only values already computed or already available as env-configured thresholds --
        never re-derives or guesses a filter result, only reports what evaluate() already did."""
        chain = p.get("chain")
        addr = p.get("addr")
        symbol = p.get("name")
        mcap, liq = p.get("mcap"), p.get("liq")
        rhc = chain in ("robinhood", "robinhood_chain")
        k = (chain, addr)
        created = p.get("created") or (self.first.get(k, (now, None))[0])
        age_min = max(0.0, (now - created) / 60.0) if created else None
        signals = {
            "mcap": mcap, "liq": liq, "age_min": round(age_min, 2) if age_min is not None else None,
            "buys5": p.get("buys5"), "sells5": p.get("sells5"), "buyers5": p.get("buyers5"),
            "vol5": p.get("vol5"), "vol24": p.get("vol24"), "chg5": p.get("chg5"), "chg1h": p.get("chg1h"),
        }
        thresholds = {
            "min_mcap_usd": _f("MC_MIN_MCAP_USD", 3000), "max_mcap_usd": _f("MC_MAX_MCAP_USD", 60_000),
            "rhc_min_mcap_usd": _f("MC_RHC_MIN_MCAP_USD", 30_000) if rhc else None,
            "rhc_max_mcap_usd_floor": _f("MC_RHC_MAX_MCAP_USD_FLOOR", 50_000) if rhc else None,
            "min_liq_usd": _f("MC_MIN_LIQ_USD", 4000),
            "max_mcap_liq_ratio": _f("MC_MAX_MCAP_LIQ_RATIO", 1.4),
            "max_age_min": _f("MC_MAX_AGE_MIN", 60),
            "min_buys5": _f("MC_MIN_BUYS5", 12), "min_buyers5": _f("MC_MIN_BUYERS5", 8),
            "min_chg5": _f("MC_MIN_CHG5", 15), "max_chg5": _f("MC_MAX_CHG5", 400),
            "min_vol_usd": _f("MC_MIN_VOL_USD", 3000),
            "min_conf": _f("MC_MIN_CONF_STONK" if p.get("src") == "stonkfun" else "MC_MIN_CONF",
                           2 if p.get("src") == "stonkfun" else 3),
            "early_lanes_min_conf": _f("EARLY_LANES_MIN_CONF", 5),
        }
        if result is None:
            # evaluate() returned None -- a real filter rejected this candidate somewhere inside
            # _evaluate_inner. The exact filter name isn't visible from out here without
            # touching that function's internals (which this change must never do), so the
            # reason given is an honest, best-effort read of the SAME real signal values against
            # the SAME real thresholds just captured above -- not a guess at a number, a report
            # of the actual values that would have failed. Where none of the plain checks below
            # explain it, that is said plainly rather than invented.
            reason = None
            filters = {}
            if not mcap or mcap <= 0:
                reason = "no readable market cap at decision time"
            elif mcap < thresholds["min_mcap_usd"]:
                reason = f"mcap ${mcap:,.0f} below the ${thresholds['min_mcap_usd']:,.0f} floor"
            elif rhc and thresholds["rhc_min_mcap_usd"] and mcap < thresholds["rhc_min_mcap_usd"]:
                reason = f"robinhood_chain mcap ${mcap:,.0f} below the ${thresholds['rhc_min_mcap_usd']:,.0f} chain-specific floor"
            elif rhc and thresholds["rhc_max_mcap_usd_floor"] and mcap >= thresholds["rhc_max_mcap_usd_floor"]:
                reason = f"robinhood_chain mcap ${mcap:,.0f} at/above the ${thresholds['rhc_max_mcap_usd_floor']:,.0f} ceiling"
            elif liq is not None and liq < thresholds["min_liq_usd"]:
                reason = f"liquidity ${liq:,.0f} below the ${thresholds['min_liq_usd']:,.0f} floor"
            elif liq is not None and liq > 0 and mcap is not None and (mcap / liq) >= thresholds["max_mcap_liq_ratio"]:
                reason = f"mcap/liq ratio {round(mcap/liq, 2)} at/above the {thresholds['max_mcap_liq_ratio']} ceiling"
            elif age_min is not None and age_min > thresholds["max_age_min"]:
                reason = f"age {round(age_min,1)}min past the {thresholds['max_age_min']}min max"
            elif chain == "solana" and not _f("MC_SOLANA_ENABLED", 0.0):
                reason = "solana is blocked from the books (MC_SOLANA_ENABLED unset) -- data/pattern collection only"
            else:
                reason = "did not reach the required confirmation count or failed a chain-specific quality gate -- see logs/local_runner.log for the exact [multichain] filtered: line at this timestamp"
            filters = {
                "mcap_floor_ok": bool(mcap and mcap >= thresholds["min_mcap_usd"]),
                "liq_floor_ok": bool(liq is None or liq >= thresholds["min_liq_usd"]),
                "age_ok": bool(age_min is None or age_min <= thresholds["max_age_min"]),
            }
            reasoning_log.log_eval(chain, addr, symbol, "SKIP", reason, signals=signals,
                                    thresholds=thresholds, filters=filters, lanes=[], now=now)
        else:
            conf = result.get("confirmations") or []
            lanes = result.get("lanes") or []
            reason = (f"entered on {len(conf)} confirmation(s) [{', '.join(str(c) for c in conf)}] "
                      f"-> lane(s) {', '.join(str(l) for l in lanes) or result.get('lane', '?')}")
            filters = {
                "mcap_floor_ok": True, "liq_floor_ok": True, "age_ok": True,
                "confirmation_floor_ok": True,
            }
            reasoning_log.log_eval(chain, addr, symbol, "ENTER", reason, signals=signals,
                                    thresholds=thresholds, filters=filters, lanes=lanes, now=now)


def evm_safe(chain: str, addr: str) -> tuple:
    """GoPlus honeypot / tax gate. Unscanned is allowed for paper but tagged."""
    if chain not in ("bsc", "base"):
        return True, "n/a"
    try:
        from layers.layer0_scoring import fetch_goplus_security
        r = fetch_goplus_security(chain, addr)
        if not r.get("ok"):
            return True, "unscanned"
        d = r["data"]
        if str(d.get("is_honeypot")) == "1":
            return False, "honeypot"
        for k in ("sell_tax", "buy_tax"):
            v = _num(d.get(k))
            if v is not None and v > 0.15:
                return False, f"{k} {v:.0%}"
        return True, "scanned ok"
    except Exception:  # noqa: BLE001
        return True, "unscanned"


def tier_of(conf: list) -> str:
    """probe = 3 confirmations; standard = 4-5; conviction = every core signal incl. buyers AND pressure."""
    n = len(conf)
    if n >= 6 and "buyers" in conf and "pressure" in conf:
        return "conviction"
    return "standard" if n >= 4 else "probe"


def act(d: dict, now: Optional[float] = None) -> dict:
    """Paper entries in every lane book + dashboard feed row. Paper only on these chains."""
    from executor import books, paper_ledger
    now = now if now is not None else time.time()
    key = f"mc_seen:{d['chain']}:{d['addr']}"
    if state.cache_get(key, 24 * 3600):
        return {"skipped": "already acted"}
    ok, why = evm_safe(d["chain"], d["addr"])
    if not ok:
        state.cache_set(key, True)
        return {"skipped": f"unsafe: {why}"}
    # 9 Nov 2026 (Claude, dead-on-arrival pre-entry check -- Ali: "it should have never been
    # able to come into our trading when the price is not readable through DEX"): real incident
    # review found 8 historical "never priceable since entry" write-offs, -$1,090.59 total,
    # several hitting 2-3 books on the SAME dead coin minutes apart (one: core1 then core2 94s
    # later then compound 230s later, $40+$24.45+$287.75 lost on one unindexed pool). Root cause:
    # the entry signal's own mcap/liquidity numbers (GeckoTerminal, "src":"gt" on both real
    # incidents) were trusted without ever confirming the SAME pool is actually priceable on
    # DexScreener -- the real pricing/management-side source -- before committing a stake.
    # This is the PRIMARY defense: one real DexScreener lookup (with robinhood_chain's existing
    # GT fallback already applied inside fetch_dexscreener_batch -- same resilience the ongoing
    # management loop gets) for THIS coin, before ANY lane opens a position, not per-book and not
    # after the fact. Refuses entry for every lane at once if the pool genuinely can't be priced
    # right now -- cheap (one extra batch call per new coin, not per book) and only ever prevents
    # an entry; never touches exit/scoring logic for a coin that DOES price successfully.
    # DEAD_ON_ARRIVAL_PRECHECK_CHAINS scopes this to the chains the real incidents happened on
    # (robinhood_chain, base) -- solana is paper/pattern-only here and already blocked earlier in
    # this file; bsc is disabled by default already.
    if d["chain"] in DEAD_ON_ARRIVAL_PRECHECK_CHAINS:
        try:
            from layers.layer14_revival import fetch_dexscreener_batch
            _pairs = fetch_dexscreener_batch(d["chain"], [d["addr"]])
            _pair = _pairs.get(d["addr"]) or _pairs.get(d["addr"].lower())
            _priceable = bool(_pair and ((_pair.get("marketCap") or _pair.get("fdv"))))
        except Exception:
            # best-effort: a lookup failure (network hiccup, etc) must never itself become the
            # reason a genuinely good coin is refused -- fail OPEN, not closed, on infra errors.
            _priceable = True
        if not _priceable:
            state.cache_set(key, True)
            return {"skipped": "dead on arrival: pool not priceable on DexScreener pre-entry"}
    # 9 Nov 2026 (Claude): BACKSTOP for the rare case a coin still slips past the precheck above
    # (a brand-new pool that indexes moments later, say) -- if ANY book already wrote this exact
    # coin off as never-priceable-since-entry (paper_ledger.py sets this flag at that write-off),
    # refuse every other book too rather than let each one separately discover the same dead pool.
    if state.cache_get(f"dead_on_arrival:{d['chain']}:{d['addr']}", DEAD_ON_ARRIVAL_CACHE_TTL_SEC):
        state.cache_set(key, True)
        return {"skipped": "dead on arrival: another book already found this coin unpriceable"}
    # 11 Nov 2026 (Claude, Ali's "cut the 28 losses down" overnight review): real-data finding --
    # 65% of one overnight window's no-pop losses (-$237.10 of -$328.59) were the SAME coin
    # re-entered by a different module within 1-5 minutes of a prior module watching it fail to
    # pop (ZOLVA/WETH alone: 6 separate entries across all 4 modules, every re-entry under 5 min
    # after the previous close). This coin WAS priceable (the dead-on-arrival check above correctly
    # let it through) -- it just never moved after entry, which only becomes known once a module
    # actually trades it and watches it sit flat. Mirrors the dead-on-arrival backstop's pattern
    # exactly: paper_ledger.py tags a coin the moment ANY module closes it as no-pop, and every
    # other module refuses re-entry on that exact coin for NO_POP_REENTRY_BLOCK_MIN minutes
    # (default 15 -- comfortably longer than the 1-5 min real re-entry gaps found in the data).
    if d["chain"] in DEAD_ON_ARRIVAL_PRECHECK_CHAINS:
        _no_pop_block_min = float(os.environ.get("NO_POP_REENTRY_BLOCK_MIN", "15"))
        if state.cache_get(f"no_pop_recent:{d['chain']}:{d['addr']}", _no_pop_block_min * 60):
            state.cache_set(key, True)
            return {"skipped": "recently no-popped: another book already watched this coin fail to move"}
    state.cache_set(key, True)
    opened, refused = [], []
    for lane in d["lanes"]:
        tier = d.get("tier", "probe")
        # 7 Nov 2026 (Ali): pass chain through so robinhood_chain and base each get their own
        # position-count slot allowance in this lane, instead of competing for one shared count
        # (see books.can_open()'s own docstring for the full reasoning and capital-gating note).
        can, reason = books.can_open(lane, strong=tier in ("standard", "conviction") and len(d["confirmations"]) >= 5, chain=d["chain"])
        # 7 Nov 2026 (Ali): pass liq through so compound's stake can't land in its own cost
        # model's expensive thin-liquidity penalty bracket (see books.stake_usd()'s docstring
        # for the real incident -- a $90.34 compound stake lost 43.6% to pure slippage/impact
        # on a coin that never even moved). No-op for sprint/core1/core2, which size through
        # tier_stake_usd()'s own mcap-fraction cap already.
        # 8 Nov 2026 (Ali, fix #2 backtest-confirmed): pass chain/addr through so the cross-book
        # exposure cap in books.tier_stake_usd() can actually see which coin this is and cap
        # sprint/core1/core2's stake when another of those 3 books already has capital on the
        # same coin. No-op for compound (books.EXPOSURE_CAP_BOOKS deliberately excludes it).
        stake = books.tier_stake_usd(lane, tier, d.get("mcap"), liquidity_usd=d.get("liq"),
                                      chain=d["chain"], addr=d["addr"]) if can else 0.0
        # 7 Dec 2026 (Claude, Ali: "no visibility into why" -- real finding): can_open()'s own
        # `reason` ("ok") was being reused as the refusal message whenever can=True but stake
        # still came out 0.0 from tier_stake_usd() (book capacity/capital exhausted) or from the
        # bsc/sprint weighting below -- a real base/robinhood_chain capital-exhaustion refusal
        # was logging as "compound: ok", looking like an approval that silently did nothing.
        # This tracks the REAL reason the stake is zero, separately from can_open()'s reason,
        # and only overwrites `reason` for the final refused-list message if stake actually
        # ends up zero -- a successful stake is completely unaffected.
        if can and not stake:
            reason = (f"{lane}: entry approved but book capacity/capital is exhausted for this "
                      f"trade (tier_stake_usd returned $0 -- check compound/{d['chain']} free "
                      f"equity, committed exposure, and liquidity cap)")
        # 31 Oct 2026 (Ali): removed robinhood_chain from this Oct-13-evidence downweight.
        # That 0.6x was based on a 5-trade, 0-win sample from BEFORE the 28 Oct fix to
        # layer14_revival's dead-on-arrival handling (robinhood_chain's actual problem back
        # then -- a feed/revival bug, not a strategy flaw). Current real evidence (cited below,
        # 30 Oct comment) is 52.6% win / +$938.63 net on n=38, and a fresher 83.3% on n=6 --
        # this old block was silently halving that weighting underneath the newer one
        # (0.6 x 1.3 = 0.78x actual, not the 1.3x the newer comment describes), which Ali
        # asked to fix when moving robinhood_chain + base to full weight. bsc stays
        # downweighted here -- it's also in DISABLED_CHAINS by default, so this mostly guards
        # the case it's manually re-enabled without fresh evidence.
        if stake and d["chain"] == "bsc":
            mult = _f("MC_EVM_STAKE_MULT", 0.3)
            stake = round(stake * (mult or 0.3), 2)
            if stake < 5.0:
                stake = 0.0
                reason = f"{lane}: bsc downweight (MC_EVM_STAKE_MULT) shrank the stake below the $5 floor"
        # 30 Oct 2026 (Ali): per-chain sprint stake-weighting for the 72h/$20k flip attempt --
        # weight stakes toward chains with a REAL, currently-proven edge rather than treat every
        # qualifying chain equally. Checked live post-restart data before setting these (not a
        # guess): robinhood_chain 52.6% win/+$938.63 net (n=38) and separately 83.3%/+$432.99
        # (n=6) on a fresher slice -- genuinely strong, real money-like performance; base 50-100%
        # win on small samples (n=4-13), real and positive but thinner. Solana via THIS file
        # stays blocked entirely already (MC_SOLANA_ENABLED, see the gate above) -- this weighting
        # only ever applies to base/robinhood_chain/bsc, chains that already passed their own
        # quality gate. Only affects sprint (the book driving this specific 72h attempt); other
        # books keep their existing stake sizing unchanged.
        if stake and lane == "sprint":
            sprint_w = {"robinhood_chain": _f("SPRINT_WEIGHT_ROBINHOOD", 1.3), "robinhood": _f("SPRINT_WEIGHT_ROBINHOOD", 1.3),
                        "base": _f("SPRINT_WEIGHT_BASE", 1.0), "bsc": _f("SPRINT_WEIGHT_BSC", 0.3),
                        "solana": _f("SPRINT_WEIGHT_SOLANA", 0.3)}.get(d["chain"], 1.0)
            stake = round(stake * sprint_w, 2)
            if stake < 5.0:
                stake = 0.0
                reason = f"{lane}: per-chain sprint weighting ({d['chain']}) shrank the stake below the $5 floor"
        if not stake:
            # `reason` is either can_open()'s own "{lane}: ..." string (already prefixed) when
            # can=False, or the zero-stake message just set above (also already prefixed) when
            # can=True but stake came out 0 -- never double-prefix it here.
            refused.append(reason if reason.startswith(f"{lane}:") else f"{lane}: {reason}")
            continue
        # 14 Nov 2026 (Ali, explicit instruction -- "I do not want paper traces... there should
        # be no paper trading at any point [for base/robinhood_chain]... it should reflect real
        # balances, real wallet balances, real equity, real trades"): for a chain/lane
        # combination that can actually fire a real buy (robinhood_chain/base, and this lane is
        # live-armed), skip the paper shell entirely and record straight into
        # executor.position_state -- the same real store exit_rules.check_and_exit() already
        # reads for auto-sell, and the same store the compound_real mirror (below, now folded
        # into this path) used to bolt onto a paper record after the fact. Solana and any
        # base/robinhood_chain entry for a NOT-yet-live-armed lane (sprint/core1/core2 before
        # the cascade fires) are completely unaffected -- they fall through to the unchanged
        # paper path beneath this block, exactly as before. Entry/qualification/stake-sizing
        # logic above this line (can_open, tier_stake_usd, the bsc/sprint weight adjustments)
        # is NOT touched by this change -- `stake` from that logic is still used below as the
        # PAPER stake for non-real-eligible lanes; the real path sizes off real wallet balance,
        # exactly as the pre-existing real-buy block already did.
        _real_eligible = d["chain"] in ("robinhood_chain", "base") and books.is_live_armed(lane)
        if _real_eligible:
            from executor import config as _execcfg, swap_executor as _swap
            import executor.position_state as _position_state
            _real_ok = False
            _real_reason = None
            _real_tx = None
            _real_stake = 0.0
            _real_filled_tokens = None
            # 8 Dec 2026 (Claude): read-only per-call timing inside the real-execution path --
            # no logic changed, no call added/removed/reordered. Real finding tonight: a small
            # number of candidates inside multichain_sniper's own batch loop were taking
            # 100-144s each (vs ~1-2s for most), dragging whole cycles well over the 45s target,
            # even after GeckoTerminal call volume was cut in half (solana removed). Ruled out
            # GeckoTerminal gate() queueing and DexScreener DNS as the cause for these specific
            # slow candidates (both checked against real logs, neither lines up). This real-buy
            # path (wallet balance read, gas estimate, the swap call itself) is the one place
            # left in act() that makes a genuine blocking RPC/broker call per candidate, so
            # timing it here -- surfaced into the existing _slowest_candidate field the caller
            # already logs -- should show exactly which real call is responsible next time it
            # happens, instead of guessing further.
            _act_timing = {}
            _t_act_start = time.time()
            try:
                if _execcfg.EXECUTOR_CONFIG.execution_enabled and _execcfg.EXECUTOR_CONFIG.ready_for_chain(d["chain"]):
                    _buy_fn = (_swap.execute_buy_robinhood_chain if d["chain"] == "robinhood_chain"
                               else _swap.execute_buy_base)
                    # Same real-wallet-balance sizing as before this change (14 Nov 2026, Ali,
                    # explicit instruction, unchanged): the real buy's dollar amount comes from
                    # the REAL wallet balance on this chain, never from a paper stake.
                    _t_wallet_start = time.time()
                    _real_wallet_usd = _swap.get_real_wallet_usd(d["chain"])
                    _act_timing["wallet_balance_read"] = round(time.time() - _t_wallet_start, 2)
                    if _real_wallet_usd is None or _real_wallet_usd < 5.0:
                        _real_reason = (
                            f"refusing real buy: could not read a real {d['chain']} wallet balance "
                            f"(or it's below $5) -- never guessing or falling back to a paper stake "
                            f"for a real buy amount"
                        )
                    else:
                        # 15 Nov 2026 (Claude, real incident): size the stake off wallet balance
                        # MINUS the real gas this buy will actually be charged -- not the full
                        # wallet balance. Before this fix, 3 real Base buys today passed this
                        # pre-flight check (stake looked >= $5, wallet looked sufficient) but
                        # still failed on-chain with "insufficient funds for gas * price + value",
                        # because gas is drawn from the same native balance as the swap value and
                        # this check never held any of it back. A failed gas-reserve read is
                        # treated exactly like a failed wallet-balance read -- refuse the buy,
                        # never guess a gas cost of $0.
                        _t_gas_start = time.time()
                        _gas_reserve_usd = _swap.estimate_real_gas_reserve_usd(d["chain"])
                        _act_timing["gas_reserve_read"] = round(time.time() - _t_gas_start, 2)
                        if _gas_reserve_usd is None:
                            _real_reason = (
                                f"refusing real buy: could not read a live gas price on "
                                f"{d['chain']} to reserve real gas cost -- never guessing gas is free"
                            )
                        else:
                            _real_spendable_usd = _real_wallet_usd - _gas_reserve_usd
                            if _real_spendable_usd < 5.0:
                                _real_reason = (
                                    f"refusing real buy: real {d['chain']} wallet is ${_real_wallet_usd:.2f}, "
                                    f"but ${_gas_reserve_usd:.2f} is reserved for real gas, leaving only "
                                    f"${_real_spendable_usd:.2f} spendable -- below the $5 floor"
                                )
                            else:
                                _real_tier = _execcfg.bankroll_tier(_real_spendable_usd)
                                _real_stake = round(_real_spendable_usd * _real_tier["position_pct"], 2)
                                if _real_stake < 5.0:
                                    _real_reason = (
                                        f"refusing real buy: real {d['chain']} wallet is ${_real_wallet_usd:.2f} "
                                        f"(${_real_spendable_usd:.2f} after reserving ${_gas_reserve_usd:.2f} gas), "
                                        f"sized real stake of ${_real_stake:.2f} is below the $5 floor"
                                    )
                                    _real_stake = 0.0
                        if _real_stake >= 5.0:
                            _t_buy_start = time.time()
                            _result = _buy_fn(d["addr"], _real_stake)
                            _act_timing["buy_call"] = round(time.time() - _t_buy_start, 2)
                            # _result.elapsed_seconds is the swap's own internally-measured
                            # submit-to-confirm time (already captured, 27 Nov 2026) -- surfaced
                            # alongside this wrapper's wall-clock timing so a gap between the two
                            # (retry/backoff overhead outside the swap call itself) is visible too.
                            _act_timing["buy_call_internal_elapsed"] = getattr(_result, "elapsed_seconds", None)
                            _real_ok = bool(_result.ok)
                            _real_reason = _result.reason
                            _real_tx = _result.tx_signature
                            if _result.ok:
                                _real_filled_tokens = _result.filled_amount_tokens
                            # ADDED 27 Nov 2026 (Ali: "build execution-gap tracking in the real
                            # system too, not just the shadow sim"): additive-only, logs to its
                            # OWN new file (logs/execution_gap.jsonl), never touches or changes
                            # anything about how the real buy itself executes -- this runs after
                            # _result already exists, pure read-and-log. Captures what's already
                            # real and available here with zero new network calls: the signal-time
                            # mcap (d["mcap"], the "expected" reference this candidate was scored
                            # against), the real intended stake vs. what was actually filled
                            # (_real_stake vs. _result.filled_usd -- the real $ gap from gas/
                            # slippage/partial-fill), and the real submit-to-confirm wall-clock
                            # time (_result.elapsed_seconds) -- the real timing gap Ali specifically
                            # flagged on 15 Nov 2026 ("we might lose the edge" on slow execution).
                            # A true mcap-based price-impact % would need the token's live total
                            # supply to convert filled_usd/filled_amount_tokens into a comparable
                            # mcap, which is another network call this hot execution path should
                            # not take on just for logging -- so this logs the real, already-known
                            # dollar and timing gap instead of adding risk to get a slightly
                            # richer number.
                            try:
                                _exec_gap_rec = {
                                    "ts": time.time(), "chain": d["chain"], "addr": d["addr"],
                                    "lane": lane, "signal_mcap": d.get("mcap"),
                                    "intended_stake_usd": _real_stake,
                                    "ok": _real_ok,
                                    "filled_usd": _result.filled_usd if _real_ok else None,
                                    "filled_amount_tokens": _real_filled_tokens,
                                    "fill_gap_usd": (round(_real_stake - _result.filled_usd, 4)
                                                     if _real_ok and _result.filled_usd is not None else None),
                                    "elapsed_seconds": _result.elapsed_seconds,
                                    "tx_signature": _real_tx,
                                }
                                os.makedirs("logs", exist_ok=True)
                                with open(os.path.join("logs", "execution_gap.jsonl"), "a", encoding="utf-8") as _egf:
                                    _egf.write(json.dumps(_exec_gap_rec) + "\n")
                            except Exception:  # noqa: BLE001 -- logging must never affect a real trade
                                pass
                else:
                    _real_reason = "refusing real buy: EXECUTION_ENABLED is not true or no real key configured for this chain"
            except Exception as _live_exc:  # noqa: BLE001 -- a raised exception must never
                                             # leave this candidate unrecorded; record it as a
                                             # failed real attempt instead of crashing the loop.
                _real_reason = f"real buy hook raised: {_live_exc}"
            # Always record a real_position_state entry for this attempt -- win or refuse or
            # fail, so the real failure reason is visible (same honesty the old paper-mirrored
            # live_reason field gave), and so has_stage()-style re-fire protection applies here
            # too (record_stage_entry/mark_stage_buy_failed, same pair entrypoint.py's real path
            # already uses).
            try:
                _position_state.record_stage_entry(
                    d["chain"], d["addr"], f"{lane}_real", _real_stake, d.get("mcap"),
                    f"real {lane} buy attempt: {_real_reason or 'ok'}"
                )
                if _real_ok:
                    _position_state.record_fill(d["chain"], d["addr"], _real_filled_tokens, tx_signature=_real_tx)
                else:
                    _position_state.mark_stage_buy_failed(d["chain"], d["addr"], f"{lane}_real", reason=_real_reason or "unknown")
            except Exception as _pos_state_exc:  # noqa: BLE001 -- must never raise out of act()
                _real_reason = (_real_reason or "") + f" [WARNING: position_state record failed: {_pos_state_exc}]"
            _act_timing["real_block_total"] = round(time.time() - _t_act_start, 2)
            if _act_timing.get("real_block_total", 0) > 5.0:
                print(f"[multichain][act_timing] {d['chain']}:{d['addr']} real-path timing (>5s): {_act_timing}", flush=True)
            (opened if _real_ok else refused).append(lane if _real_ok else f"{lane}: {_real_reason}")
            continue
        pos = paper_ledger.open_paper(d["chain"], d["addr"], f"early_{lane}", f"early_{lane}", stake, d["mcap"],
                                      strategy="early", exit_profile=lane, liquidity_usd=d.get("liq"),
                                      tags={"origin": "multichain", "name": str(d["name"])[:24], "src": d["src"], "age_min": d["age_min"],
                                            "confirmations": d["confirmations"], "tier": d.get("tier", "probe"), "safety": why,
                                            "raw": d.get("raw")}, module=lane)
        (opened if pos else refused).append(lane if pos else f"{lane}: not opened")
    try:
        state.log_full_alert("early_" + d["lane"], d["chain"], d["name"], d["addr"],
                             f"Multichain early entry ({d['age_min']}m old, ${d['mcap']:,.0f})",
                             {"Chain": d["chain"], "Module": d["lane"], "Source": d["src"],
                              "Confirmations": ", ".join(d["confirmations"]), "Safety": why,
                              "Paper": ", ".join(opened) or "none", "Dev holding": ""})
    except Exception:  # noqa: BLE001
        pass
    return {"opened": opened, "refused": refused}


def _gt_get(slug: str):
    from layers.layer0_scoring import fetch_geckoterminal_new_pools
    r = fetch_geckoterminal_new_pools(slug)
    return r.get("json") if isinstance(r, dict) and r.get("ok") else None


def resolve_rhc() -> Optional[str]:
    forced = os.environ.get("MC_RHC_SLUG")
    for slug in ([forced] if forced else RHC_CANDIDATES):
        body = _gt_get(slug)
        if body and body.get("data") is not None:
            return slug
    return None


def run_loop(stop: Optional[threading.Event] = None):
    sc = Scanner()
    slugs = {c: s for c, s in GT_SLUGS.items() if c not in DISABLED_CHAINS}
    rhc = None
    cycle = 0
    try:
        from winners_tracker import Book, gt_multi_fetch
        book = Book()
    except Exception:  # noqa: BLE001
        book = None
    active = ", ".join(sorted(slugs)) or "none"
    print(f"[multichain] sniper loop started (active: {active}; disabled: {', '.join(sorted(DISABLED_CHAINS)) or 'none'})", flush=True)
    # 9 Dec 2026 (Ali, real incident): a cycle logged 7723s today (confirmed by Ali: the machine
    # was asleep). Read-only detector, no behavior change -- _prev_cycle_wall/_prev_cycle_mono
    # track the previous cycle's end on a wall clock and a monotonic clock. NOTE: on most Windows
    # configurations time.monotonic() keeps advancing during sleep/suspend (it rides a hardware
    # timer), so this does NOT reliably tell "machine was asleep" apart from "a real network/code
    # stall while awake" -- both clocks will usually show the same large gap either way. What it
    # DOES do reliably: flag any cycle-to-cycle gap far past the normal poll pace, with the exact
    # gap length, right at the point it happens -- so a mystery multi-hour cycle gets a clear,
    # timestamped note in the log instead of just an inflated cycle_seconds number to puzzle over.
    _prev_cycle_wall = None
    _prev_cycle_mono = None
    while not (stop and stop.is_set()):
        t0 = time.time()
        _t0_mono = time.monotonic()
        _sleep_gap_seconds = None
        if _prev_cycle_wall is not None:
            _wall_gap = t0 - _prev_cycle_wall
            _mono_gap = _t0_mono - _prev_cycle_mono
            _expected_gap = _f("MC_POLL_S", 45) + 30.0  # generous slack over the normal poll pace
            if _wall_gap > _expected_gap and _mono_gap > _expected_gap:
                # both clocks agree real time passed without the loop running -- likely sleep/
                # suspend (monotonic clock also stops advancing while the OS is suspended), but
                # could also be a genuine stuck call from the previous cycle; either way, flag it
                # plainly instead of letting it silently inflate the next cycle_seconds reading.
                _sleep_gap_seconds = round(_wall_gap, 1)
                print(f"[multichain][sleep_wake] gap of {_sleep_gap_seconds}s since last cycle ended "
                      f"(expected ~{_expected_gap:.0f}s) -- machine likely slept/suspended, or a prior "
                      f"call stalled; this is diagnostic only, no action taken", flush=True)
        _chain_fetch_times = {}  # 7 Dec 2026 (Claude): initialized here, outside the try block,
                                  # so the cycle-timing log below always has a value even if an
                                  # exception happens before/during the per-chain fetch loop --
                                  # never raises, never blocks the cycle, just an empty dict.
        if _sleep_gap_seconds is not None:
            _chain_fetch_times["_sleep_wake_gap_seconds"] = _sleep_gap_seconds
        try:
            if rhc is None and cycle % 15 == 0 and "robinhood_chain" not in DISABLED_CHAINS:
                rhc = resolve_rhc()
                if rhc:
                    slugs["robinhood_chain"] = rhc
                    print(f"[multichain] Robinhood chain slug: {rhc}", flush=True)
                else:
                    print("[multichain] Robinhood chain not found on GeckoTerminal; set MC_RHC_SLUG", flush=True)
            batches = []
            # 7 Dec 2026 (Claude, Ali: "no visibility into speed... smooth enough, quick enough"
            # -- real finding: this per-chain scan loop is fully SEQUENTIAL (one chain's
            # GeckoTerminal call, including any retry/DNS-fallback delay, finishes before the
            # next chain's call even starts), and the loop's own cycle-pacing sleep at the
            # bottom of run_loop() silently absorbs any slow chain into a shorter next-cycle
            # sleep with zero logged visibility into which chain was slow or by how much. This
            # adds real, per-chain timing + a per-cycle total, written to its own log -- READ
            # ONLY, changes no scan/scoring/entry decision, so it can never affect which
            # candidates are found or how act() behaves; it only makes an already-real latency
            # source (one chain delaying the next within the same cycle) visible for the first
            # time instead of silently invisible.
            # 8 Dec 2026 (Claude, Ali: "real cycle time still over target, every chain's
            # delay stacked sequentially on the next" -- real finding: even after tonight's
            # evm_wallets/cap/max_wait fixes, THIS loop was still the single sequential
            # bottleneck for cycles where evm_wallets was skipped: each chain's _gt_get() call
            # (including any gate()-wait for the shared GeckoTerminal budget) had to fully
            # finish, THEN a hardcoded 2.5s sleep ran, before the next chain's call even
            # started -- so 3 chains each hitting a saturated moment could stack to 100s+ in
            # one cycle just from this loop. api_budget.gate() is lock-protected and already
            # built for real concurrent-caller contention (confirmed tonight via direct
            # testing), so each chain's fetch is run on its own thread instead: every chain's
            # gate()-wait now overlaps the others instead of stacking, and the fixed 2.5s
            # per-chain sleep (which only ever existed to space out what used to be sequential
            # calls) is removed since concurrent calls no longer need it. Nothing about WHICH
            # candidates are found or how they are scored/acted on changes -- parse_pools() is
            # a pure function with no shared state, so running it per-thread is safe; this only
            # changes how long the real system takes to finish gathering them.
            _chain_bodies = {}
            def _fetch_one_chain(chain, slug):
                _t_chain_start = time.time()
                body = _gt_get(slug)
                _chain_fetch_times[chain] = round(time.time() - _t_chain_start, 2)
                _chain_bodies[chain] = body
                # 8 Dec 2026 (Claude): share this real, already-paid-for fetch with
                # layer16_catalyst_radar.py (see gt_shared_cache.py's own docstring for the
                # real finding behind this) -- adds zero new GeckoTerminal calls here, just
                # publishes what this call already returned, so the radar's own periodic
                # cycle can reuse it instead of re-fetching the same chain itself.
                try:
                    import gt_shared_cache
                    gt_shared_cache.put(chain, body)
                except Exception:  # noqa: BLE001
                    pass
            _chain_threads = [threading.Thread(target=_fetch_one_chain, args=(c, s), daemon=True)
                              for c, s in slugs.items()]
            for th in _chain_threads:
                th.start()
            for th in _chain_threads:
                th.join()
            for chain in slugs:
                batches += parse_pools(_chain_bodies.get(chain), chain)
            _t_stonk_start = time.time()
            try:
                from layers.layer0c_stonkfun_scoring import fetch_new_stonkfun_tokens
                r = fetch_new_stonkfun_tokens(50)
                batches += parse_stonk((r.get("raw") or {}).get("json"))
            except Exception:  # noqa: BLE001
                pass
            # 7 Dec 2026 (Claude, Ali: "do the thing which you have just identified" -- real
            # finding from the first cycle-timing data: total cycle time was 198-335s against a
            # 45s target, but the per-chain GeckoTerminal fetches only accounted for ~50-80s of
            # that. This adds timing for the remaining real candidates for where the rest of the
            # time goes: the stonkfun fetch, evm_wallets.cycle() (on-chain wallet/trade lookups),
            # and the per-candidate act()/evaluate() loop (with the single slowest candidate
            # named, since one bad quote/RPC call can dominate an otherwise-fast loop) -- all
            # read-only timing added to the same cycle log, no scan/scoring/entry logic changed.
            _chain_fetch_times["_stonkfun_fetch"] = round(time.time() - _t_stonk_start, 2)
            now = time.time()
            _t_evm_start = time.time()
            # 7 Dec 2026 (Ali + Claude): the cycle-timing instrumentation above and in
            # evm_wallets.cycle() itself (both added tonight) found this call alone costs ~113s
            # of a ~300s cycle (36%), on the same rate-limited GeckoTerminal endpoint already
            # showing 429s elsewhere. Real evidence check before touching this: the smart_wallet
            # signal it powers has 8 all-time real trades (robinhood_chain only), 37.5% win,
            # -$124.24 net -- thin, not yet profitable, but Ali's own earlier instruction was to
            # keep it running so evidence keeps accumulating, not to remove it. Ali's decision
            # tonight, given the now-measured real cost: throttle it to run every 4th cycle
            # instead of every cycle (still runs on cycle 0, right after every restart, so it's
            # never silently dark) -- same feature, same evidence-gathering, ~4x less GeckoTerminal
            # load. Every skipped cycle still writes an explicit "_evm_wallets_skipped": true
            # marker below so this never looks like silent data loss in the timing log.
            # 8 Dec 2026 (Ali + Claude): DISABLED. Real post-deploy data today (25 post-restart
            # cycles, after the gt_shared_cache fix that removed the paper-radar's competing
            # GeckoTerminal calls) found evm_wallets.cycle() -- even already throttled to 1-in-4
            # cycles on 7 Dec -- was still the dominant real cycle-time cost: in the 7 of 28
            # cycles it ran, it consumed 14%-87% of that cycle's total time (e.g. 60.7s of 70.02s,
            # 105.45s of 180.88s), and those cycles were consistently among the slowest in the
            # whole sample. Its own real track record as of 8 Dec: 8 all-time real trades
            # (robinhood_chain only), 37.5% win rate, -$124.24 net -- not yet profitable, and now
            # confirmed to be the main thing slowing down the rest of real discovery on the same
            # shared GeckoTerminal budget. Ali's decision: turn it off entirely rather than throttle
            # further, since it is net-negative in its own right. Left as a commented block, not
            # deleted, so it can be re-enabled (or revisited once signal evidence is reassessed)
            # without rebuilding it from scratch. Every cycle now takes the same "skipped" path
            # the old 3-in-4 throttle already used, so no cycle-log field changes shape.
            if False:
                try:
                    import evm_wallets
                    from utils.http import get_json
                    from config import CONFIG
                    _b = CONFIG.geckoterminal_base_url
                    _evm_stats = evm_wallets.cycle(state, {c: s for c, s in slugs.items() if c != "solana"}, batches,
                                      lambda sl, pool: (lambda r: r.get("json") if r.get("ok") else None)(get_json(f"{_b}/networks/{sl}/pools/{pool}/trades")),
                                      lambda sl: (lambda r: r.get("json") if r.get("ok") else None)(get_json(f"{_b}/networks/{sl}/trending_pools")), now)
                    # 7 Dec 2026 (Claude): surface evm_wallets.cycle()'s own per-call timing (added
                    # there today) in this same cycle log, so the 133.5s lump-sum figure found live
                    # tonight breaks down into which specific GeckoTerminal call was slow -- read-only.
                    if isinstance(_evm_stats, dict) and _evm_stats.get("call_seconds"):
                        _chain_fetch_times["_evm_wallets_calls"] = _evm_stats["call_seconds"]
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
            else:
                _chain_fetch_times["_evm_wallets_skipped"] = True
            _chain_fetch_times["_evm_wallets_cycle"] = round(time.time() - _t_evm_start, 2)
            _t_batches_start = time.time()
            _slowest_candidate = {"addr": None, "chain": None, "seconds": 0.0}
            for p in batches:
                _t_p_start = time.time()
                if book is not None:
                    book.record(p, now)
                d = sc.evaluate(p, now)
                if d:
                    res = act(d, now)
                    if book is not None and res.get("opened"):
                        book.mark_entered(d["chain"], d["addr"])
                    try:
                        print("[multichain] ENTRY", d["chain"], str(d["name"]).encode("ascii", "replace").decode(),
                              d["addr"], f"mcap=${d['mcap']:,.0f} age={d['age_min']}m", d["confirmations"], res, flush=True)
                    except Exception:  # noqa: BLE001
                        pass
                _p_elapsed = time.time() - _t_p_start
                if _p_elapsed > _slowest_candidate["seconds"]:
                    _slowest_candidate = {"addr": p.get("addr"), "chain": p.get("chain"), "seconds": round(_p_elapsed, 2)}
            _chain_fetch_times["_batches_loop_total"] = round(time.time() - _t_batches_start, 2)
            _chain_fetch_times["_batches_count"] = len(batches)
            _chain_fetch_times["_slowest_candidate"] = _slowest_candidate
            if book is not None:
                if cycle % 3 == 2:
                    book.revisit(gt_multi_fetch, slugs, now, max_batches=1)     # 1 API call per 3 cycles
                book.prune(now)
                book.save()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        # 7 Dec 2026 (Claude, same real finding as above): logs the real total cycle duration
        # and each chain's own fetch time, every cycle, to its own dedicated file -- never
        # candidate_eval.jsonl or any file a live decision reads, so this can never alter
        # scan/scoring/entry behavior, only make it visible. target_s is MC_POLL_S (default 45,
        # the loop's own pacing target) so a slow cycle (e.g. robinhood_chain's GeckoTerminal
        # call stalling/retrying/DNS-falling-back) is immediately visible as cycle_seconds
        # exceeding target_s, with the per-chain breakdown showing exactly which chain caused it.
        try:
            _cycle_elapsed = round(time.time() - t0, 2)
            os.makedirs("logs", exist_ok=True)
            with open(os.path.join("logs", "scan_cycle_timing.jsonl"), "a", encoding="utf-8") as _ctf:
                _ctf.write(json.dumps({
                    "ts": time.time(), "cycle": cycle,
                    "cycle_seconds": _cycle_elapsed,
                    "target_seconds": _f("MC_POLL_S", 45),
                    "chain_fetch_seconds": _chain_fetch_times,
                }) + "\n")
        except Exception:  # noqa: BLE001 -- logging must never affect the real scan loop
            pass
        _prev_cycle_wall = time.time()
        _prev_cycle_mono = time.monotonic()
        cycle += 1
        time.sleep(max(2.0, _f("MC_POLL_S", 45) - (time.time() - t0)))


if __name__ == "__main__":
    run_loop()
