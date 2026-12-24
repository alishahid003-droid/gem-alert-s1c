"""Early watcher -- the sniper (Ali, Oct 12 2026). Runs on your PC as its own
process (local_runner supervises it). Listens to EVERY new pump.fun launch in
real time (free PumpPortal stream) and decides within seconds, per coin, whether
a book should take a paper entry (layers/layer17_early_entry.py).

Memory-only while it listens (no state writes per event); state is written only
on an entry, a heartbeat (every 30 s) and the stats snapshot the dashboard reads.
PAPER only. Real money stays off.

Usage: python worker_early_watch.py
"""
import asyncio
import entry_gate
import json
import os
import time
import traceback

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import state  # noqa: E402
from early_stream import EarlyStream  # noqa: E402
from layers import modules  # noqa: E402
from layers.layer17_early_entry import EarlyTracker  # noqa: E402

WSOL = "So11111111111111111111111111111111111111112"
_cache = {}


def _cached(key: str, ttl: float, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    try:
        val = fn()
    except Exception:  # noqa: BLE001
        val = hit[1] if hit else None
    _cache[key] = (time.time(), val)
    return val


def sol_usd() -> float:
    """SOL price in USD, cached 5 min; falls back to SOL_USD env (default 150)."""
    def fetch():
        from utils.http import get_json
        j = get_json(f"https://api.dexscreener.com/latest/dex/tokens/{WSOL}")
        pairs = (j or {}).get("pairs") or []
        best = max(pairs, key=lambda p: float(((p.get("liquidity") or {}).get("usd")) or 0), default=None)
        return float(best["priceUsd"]) if best and best.get("priceUsd") else None
    v = _cached("sol", 300, fetch)
    try:
        return float(v) if v else float(os.environ.get("SOL_USD", "150"))
    except ValueError:
        return 150.0


def _score_text(decision) -> str:
    try:
        from layers import fast_lane
        t = fast_lane.score_text(decision)
        return t + (" -> live-eligible if Sprint" if fast_lane.live_ok(decision) else " -> paper only (needs 5 for live)")
    except Exception:  # noqa: BLE001
        return "n/a"


def load_dev_list() -> set:
    """Screenshot dev list: 0/69 graduated, 3.9% vs 5.9% base win rate -> OFF by default (EARLY_DEV_LIST_ON=1 re-enables).
    dev_history.py still backfills these wallets' real history, so a genuinely good one re-enters via the good-dev list."""
    out = set()
    if os.environ.get("EARLY_DEV_LIST_ON") != "1":
        return out
    path = os.environ.get("EARLY_DEV_LIST_FILE", "pumpfun_top_devs_oct2026.json")
    try:
        with open(path, encoding="utf-8") as f:
            for w in (json.load(f).get("wallets") or []):
                if w.get("address"):
                    out.add(w["address"])
    except Exception:  # noqa: BLE001
        pass
    return out


def _wallet_edge_confident() -> set:
    """26 Oct 2026: the ONE signal that has passed genuine held-out validation so far
    (wallet_edge_validate.py: +16pt lift, 54% vs 38% base, on coins the wallet list never
    trained on) -- grad_runners/smart_wallets.csv, built by wallet_edge_builder.py. Was
    alert-only via layer19 until now; folding it into the live "smart_wallet" confirmation
    so the one tested edge actually reaches entry decisions instead of just being logged."""
    import csv
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "grad_runners", "smart_wallets.csv")
    out = set()
    try:
        with open(path, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                w = (row.get("wallet") or "").strip()
                if w:
                    out.add(w)
    except Exception:  # noqa: BLE001
        pass
    return out


def smart_wallets() -> set:
    def fetch():
        from layers.layer2b_pumpfun_smart_money import get_smart_money_roster
        return get_smart_money_roster()
    def fetch2():
        import bot_wallets
        return (set(fetch() or set()) | set(state.get_value("smart_wallets_v1") or []) | set(state.get_value("st_leaderboard_v1") or []) | set(state.get_value("st_early_wallets_v1") or []) | _cached("wallet_edge", 300, _wallet_edge_confident)) - bot_wallets.load()
    return _cached("smart", 30, fetch2) or set()


def hot_terms() -> set:
    def fetch():
        rec = state.get_value("radar_hot_terms")
        out = set()
        if isinstance(rec, dict) and time.time() - float(rec.get("ts") or 0) < 6 * 3600:
            out |= {str(t).lower() for t in (rec.get("terms") or [])}
        book = state.get_value("trend_terms_v1")          # written by trend_feeds.py (separate key: the old Radar can't overwrite it)
        if isinstance(book, dict):
            cut = time.time() - 6 * 3600
            out |= {str(t).lower() for t, v in book.items() if isinstance(v, dict) and float(v.get("last") or 0) >= cut}
        return out
    return _cached("hot", 60, fetch) or set()


def claim_trend_term(term: str, mint: str) -> bool:
    """True only for the first coin that ever matched this trending phrase (state key trend_first_v1)."""
    rec = state.get_value("trend_first_v1")
    rec = rec if isinstance(rec, dict) else {}
    if term in rec:
        return rec[term] == mint
    rec[term] = mint
    state.set_value("trend_first_v1", rec)
    return True


def good_devs_set() -> set:
    return _cached("gooddevs", 60, lambda: set(state.get_value("good_devs_v1") or [])) or set()


def _copy_book() -> dict:
    return _cached("copybook", 15, lambda: state.get_value("copy_buys_v1") or {}) or {}


def make_tracker() -> EarlyTracker:
    t = _make_tracker()
    t.claim_fn = claim_trend_term
    t.good_dev_fn = lambda c: c in good_devs_set()
    t.hot_words_fn = lambda: _cached("hotwords", 120, lambda: tuple(state.get_value("hot_words_v1") or ())) or ()
    t.copy_fn = lambda m: _copy_book().get(m)
    return t


def _make_tracker() -> EarlyTracker:
    return EarlyTracker(dev_list=load_dev_list(), smart_fn=smart_wallets,
                        trusted_fn=state.is_deployer_trusted, blacklist_fn=state.is_deployer_blacklisted,
                        hot_terms_fn=hot_terms)


# every sniper entry uses the early exit engine (paper_ledger._manage_early); the profile is the lane name
_PROFILE = {k: ("early", k) for k in ("core1", "core2", "sprint", "compound", "dev_list", "leaderboard", "fast_sprint", "fast_core", "fast_moon")}
# 1 Nov 2026 (Ali): isolated Solana paper-tracking lanes -- same EARLY_RULES exit profile as their
# non-solana counterpart (so the exit engine's rung/trail logic still applies realistically), but a
# separate book id so equity/win-rate never mixes with sprint/compound/core1/core2's real numbers.
_SOLANA_LANE_MAP = {"sprint": "solana_sprint", "compound": "solana_compound",
                     "core1": "solana_core1", "core2": "solana_core2"}
for _sol_lane, _sol_book in _SOLANA_LANE_MAP.items():
    _PROFILE[_sol_book] = ("early", _sol_lane)  # reuse the real lane's EARLY_RULES profile for exits
_RECORDER = None
LIVE_KEY = "live_open_v1"


def remember_live(pos: dict):
    """Durable copy of every LIVE position (real money) so a lost ledger write can never leave a real coin unmanaged."""
    from executor import paper_ledger
    with paper_ledger._OPEN_LOCK:
        rec = state.get_value(LIVE_KEY)
        rec = rec if isinstance(rec, dict) else {}
        rec[pos["id"]] = pos
        state.set_value(LIVE_KEY, rec)


def reinsert_lost_live() -> int:
    """Guard (every ~10 s): any remembered live position that is neither open nor closed in the ledger is put back so its
    stop-loss / take-profit keeps working. Returns how many were restored."""
    from executor import paper_ledger
    n = 0
    with paper_ledger._OPEN_LOCK:
        rec = state.get_value(LIVE_KEY)
        if not isinstance(rec, dict) or not rec:
            return 0
        closed_ids = {p.get("id") for p in paper_ledger._closed_raw()[-400:]}
        openb = paper_ledger._open()
        changed = False
        for pid, pos in list(rec.items()):
            if pid in closed_ids:
                rec.pop(pid)
                changed = True
            elif pid not in openb:
                openb[pid] = pos
                paper_ledger.state.set_value(paper_ledger.OPEN_KEY, openb)
                n += 1
        if changed:
            state.set_value(LIVE_KEY, rec)
    return n


def act(decision: dict, send=None, now=None) -> dict:
    """Paper entries (one per book in decision['lanes']) + one Telegram alert + feed row."""
    from executor import books, paper_ledger
    now = now if now is not None else time.time()
    mint = decision["mint"]
    fast = bool(decision.get("uses_free")) and os.environ.get("FAST_LANE", "on").strip().lower() != "off"
    if fast:                                      # one coin -> exactly one lane (layers/fast_lane.py)
        from layers import fast_lane
        _routes = fast_lane.route(decision)
        if not _routes:
            return {"skipped": "outside fast windows"}
        _rmap = {r["profile"]: r for r in _routes}
        decision = dict(decision, lanes=[r["profile"] for r in _routes], lane=_routes[0]["profile"])
    if state.cache_get(f"early_seen:{mint}", 24 * 3600):
        return {"skipped": "already acted"}
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    d = state.get_value("early_day")
    d = d if isinstance(d, dict) and d.get("day") == day else {"day": day, "n": 0}
    if d["n"] >= int(float(os.environ.get("FAST_MAX_PER_DAY", "1500") if fast else os.environ.get("EARLY_MAX_ENTRIES_PER_DAY", "60"))):
        return {"skipped": "daily cap"}
    state.cache_set(f"early_seen:{mint}", True)
    usd_price = sol_usd()
    mcap_usd = decision["entry_mcap_sol"] * usd_price
    opened, refused = [], []
    if _RECORDER:
        _RECORDER.on_decision(decision, now)
    live_done = []
    # decisions that lean on the free DexScreener confirmations stay PAPER until Ali sets EARLY_FREE_CONFIRM=live
    free_paper_only = bool(decision.get("uses_free")) and os.environ.get("EARLY_FREE_CONFIRM", "paper").strip().lower() != "live"
    for lane in decision.get("lanes") or [decision["lane"]]:
        # 1 Nov 2026 (Ali): route Solana entries into their own isolated solana_* book (see
        # executor/books.py BOOKS and _SOLANA_LANE_MAP above) so pattern-tracking data never
        # mixes into sprint/compound/core1/core2's live win-rate while those are being finalized
        # on robinhood_chain+base. Only affects stake sizing / ledger module -- scoring/entry
        # decision logic upstream is untouched. IMPORTANT: _rmap (built from fast_lane.route())
        # is keyed by the ORIGINAL lane name, so fast-lane stake lookup below must use
        # _orig_lane, never the remapped `lane` -- using `lane` there raised a real KeyError
        # (caught by tests/test_early_entry.py's fast-lane tests, not a pre-existing failure).
        _orig_lane = lane
        if lane in _SOLANA_LANE_MAP:          # worker_early_watch.py is Solana-only end to end
            lane = _SOLANA_LANE_MAP[lane]
        conf = decision.get("confirmations") or []
        strong = [c for c in conf if c not in ("dev_list", "repeat_grad")]     # dev_list lane: 0/69 graduated (Oct 13)
        tier = "conviction" if len(strong) >= 4 else "standard" if len(strong) >= 2 else "probe"
        if fast:
            ok, why = fast_lane.paper_gate()
            stake = _rmap[_orig_lane]["stake"] if ok else 0.0
        else:
            ok, why = books.can_open(lane, strong=len(strong) >= 4)
            # 2 Nov 2026: pass this call's own `now` through -- tier_stake_usd() is pace-sensitive
            # (elapsed time since the book started), and leaving this unset made it size the stake
            # off REAL wall-clock time even when `act()` itself was called with an explicit `now`
            # (e.g. every test in tests/test_early_entry.py passes now=T0). Harmless in production
            # (real now ~= real time anyway) but made any test asserting the exact stake value
            # non-deterministic. Combined with a second latent bug this exposed (effective_max_share()
            # inside stake_usd()/tier_stake_usd() was ALSO silently defaulting to real time, now
            # fixed directly in executor/books.py), the same function with identical args could
            # give different answers call to call purely from this mismatch.
            stake = books.tier_stake_usd(lane, tier, mcap_usd, now=now) if ok else 0.0
        # 30 Oct 2026 (Ali): REMOVED the blanket repeat_grad sprint downweight added earlier
        # today. Superseded by a sharper, evidenced fix applied upstream in
        # layers/layer17_early_entry.py: repeat_grad coins that ALSO carry hot_meta are now
        # hard-blocked before a decision is ever produced (full audit: 6/9 coins, 0 wins, 0%),
        # so they never reach this function at all. The remaining repeat_grad coins (no
        # hot_meta: 3/9 coins, 1 win, 33.3%) are exactly the slice worth keeping at full
        # strength -- a blanket 0.3x downweight here would now only ever hit that good slice,
        # double-penalizing the one part of repeat_grad with real evidence of working.
        if ok and not stake and not free_paper_only:          # NIGHT TUNE 14 Oct: paper book stake can round to 0; a live lane still gets its capped live stake
            try:
                from executor import pumpportal_exec as _px
                if _px.lane_live(lane):
                    stake = float(os.environ.get('LIVE_MAX_STAKE_USD', '0') or 0)
            except Exception:  # noqa: BLE001
                pass
        if not stake:
            refused.append(f"{lane}: {why}")
            continue
        strategy, profile = _PROFILE.get(lane, ("early", lane))
        is_live = False
        try:
            from executor import pumpportal_exec
            live_name = fast_lane.live_lane(lane, decision) if fast else lane
            l_ok, l_why, l_stake = pumpportal_exec.allowed(live_name, stake)
            if free_paper_only:
                pass                      # free-data confirmation not proven yet: paper only
            elif l_ok and l_stake > 0:
                res = pumpportal_exec.buy(mint, l_stake, usd_price)
                if res.get("ok"):
                    is_live, stake = True, l_stake
                    live_done.append(lane)
                else:
                    refused.append(f"{lane}: live buy failed ({str(res.get('resp'))[:80]})")
            elif pumpportal_exec.lane_live(live_name):
                refused.append(f"{lane}: live blocked ({l_why})")
        except Exception as e:  # noqa: BLE001
            refused.append(f"{lane}: live error {type(e).__name__}")
        _ledger_module = _SOLANA_LANE_MAP.get(_rmap[_orig_lane]["book"], _rmap[_orig_lane]["book"]) if fast else lane
        # 25 Dec 2026 (Ali, explicit request): pass liquidity_usd/volume_usd through so they reach
        # logs/trade_reasons.jsonl via reasoning_log.log_open() -- both values already exist on
        # `decision` (liq_usd added in layers/layer17_early_entry.py's evaluate() just now; fv
        # already existed there, just wasn't threaded this far) but were never forwarded past this
        # point. Logging-only: open_paper()'s own entry/exit/sizing logic is unaffected either way.
        pos = paper_ledger.open_paper(
            "solana", mint, f"early_{lane}", f"early_{lane}", stake, mcap_usd, strategy=strategy, exit_profile=profile,
            live=is_live, liquidity_usd=decision.get("liq_usd"), volume_usd=decision.get("fv"),
            tags={"origin": "early", "age_s": decision["age_s"], "confirmations": decision["confirmations"],
                  "mcap_sol": decision["entry_mcap_sol"], **({"fast": "1"} if fast else {})}, module=_ledger_module)
        if pos and is_live:
            remember_live(pos)
        if is_live and not pos:                       # real coins bought but no managed position: never leave them unmanaged
            refused.append(f"{lane}: LIVE BUY WITHOUT POSITION -> selling back")
            try:
                pumpportal_exec.sell(mint, 100)
            except Exception:  # noqa: BLE001
                pass
        (opened if pos else refused).append(lane if pos else f"{lane}: not opened")
    d["n"] += 1
    state.set_value("early_day", d)
    primary = decision["lane"]
    label = modules.label(primary)
    text = (f"[{label} · {decision['potential']}] ⚡ *EARLY ENTRY* {decision['symbol'] or mint[:8]}\n`{mint}`\n"
            f"age {decision['age_s']:.0f}s · mcap {decision['entry_mcap_sol']:.1f} SOL (~${mcap_usd:,.0f}) · "
            f"{decision['buyers']} buyers · {decision['buys']} buys/{decision['sells']} sells\n"
            f"Confirmations: {', '.join(decision['confirmations']) or 'none'}\n"
            f"Score: {_score_text(decision)}\n"
            f"Paper entries: {', '.join(opened) or 'none'}" + (f" | LIVE buys: {', '.join(live_done)}" if live_done else "")
            + (f" (refused: {'; '.join(refused)})" if refused else ""))
    try:
        from links import render_links_line
        ln = render_links_line("solana", mint)
        if ln:
            text += "\n" + ln
    except Exception:  # noqa: BLE001
        pass
    try:
        (send or __import__("telegram_alert").send_telegram_message)(text)
    except Exception:  # noqa: BLE001
        pass
    try:
        state.log_full_alert("early_" + primary, "solana", decision["symbol"] or mint[:8], mint,
                             f"Early entry ({decision['age_s']:.0f}s old, {decision['entry_mcap_sol']:.0f} SOL)",
                             {"Chain": "solana", "Module": primary, "Confirmations": ", ".join(decision["confirmations"]), "Score": _score_text(decision),
                              "Paper": ", ".join(opened) or "none", "Dev holding": ""})
    except Exception:  # noqa: BLE001
        pass
    return {"opened": opened, "refused": refused}


async def main_async():
    tracker = make_tracker()
    loop = asyncio.get_running_loop()
    counters = {"events": 0, "entries": 0}
    global _RECORDER
    from early_recorder import Recorder
    _RECORDER = recorder = Recorder()
    try:                                  # version stamp: which code + settings produced the data that follows
        import hashlib
        h = hashlib.sha1()
        for f in ("worker_early_watch.py", "layers/layer17_early_entry.py", "layers/fast_lane.py", "executor/paper_ledger.py",
                  "executor/pumpportal_exec.py", "trend_feeds.py", "early_recorder.py"):
            try:
                h.update(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f), "rb").read())
            except OSError:
                pass
        env = {k: v for k, v in sorted(os.environ.items()) if k.startswith(("EARLY_", "FAST_", "LIVE_", "TREND_")) or k in ("EXECUTION_ENABLED",)}
        recorder.on_run({"code": h.hexdigest()[:10], "env": hashlib.sha1(repr(env).encode()).hexdigest()[:8],
                         "live": os.path.exists("KILL_SWITCH") is False and os.environ.get("EXECUTION_ENABLED", "") == "true"})
    except Exception:  # noqa: BLE001
        pass
    from early_creators import Creators
    creators = Creators()
    tracker.creator_fn = creators.repeat_grad
    tracker.launches_fn = lambda c: creators.snapshot(c).get("creator_launches", 0)

    def on_event(e):
        counters["events"] += 1
        kind = (e.get("txType") or "").lower()
        if kind == "create":
            who = e.get("traderPublicKey")
            if who and e.get("mint"):
                creators.on_create(who, e["mint"])
            tracked = tracker.on_create(e)
            try:
                if who and (who in good_devs_set() or who in tracker.dev_list):
                    import dev_alerts
                    loop.run_in_executor(None, lambda w=who, m=e["mint"], sy=e.get("symbol", ""), n=e.get("name", ""):
                                         dev_alerts.maybe_alert(state, w, m, sy, n, "good_dev" if w in good_devs_set() else "dev_list"))
            except Exception:  # noqa: BLE001
                pass
            recorder.on_create(e, tracked, (who in tracker.dev_list),
                               extra={**creators.snapshot(who or ""), "repeat_grad": creators.repeat_grad(who or "")})
            if not tracked:
                return None
            tracker.feed_off = stream.trades_blocked
            dec = tracker.evaluate(e["mint"])        # dev-list launches enter at creation, no trade feed needed
            if dec:
                counters["entries"] += 1
                loop.run_in_executor(None, act, dec)
            if stream.trade_url and not (who in tracker.dev_list or creators.repeat_grad(who or "") or who in good_devs_set()
                                         or any(m in tracker.confirmations(tracker.recs[e["mint"]], time.time()) for m in ("famous_name", "narrative_first", "good_dev"))):
                return None          # metered trade feed: watch only the lanes with a proven signal (repeat graduate / dev list)
            return [e["mint"]]
        if kind == "migrate" or (e.get("pool") and kind not in ("buy", "sell", "create")):
            counters["grads"] = counters.get("grads", 0) + 1
            if e.get("mint"):
                creators.on_graduate(e["mint"])
                recorder.on_grad(e["mint"])
            return None
        if kind in ("buy", "sell"):
            dec = tracker.on_trade(e)
            if dec:
                counters["entries"] += 1
                loop.run_in_executor(None, act, dec)
        return None

    stream = EarlyStream(on_event)

    async def housekeeping():
        while True:
            await asyncio.sleep(30)
            try:
                for r in [r for r in tracker.recs.values() if time.time() - r.created > 1800]:
                    recorder.on_final(r)
                creators.save()
                gone = tracker.sweep()
                if gone:
                    await stream.unsubscribe_trades(gone)
                snap = dict(tracker.stats, tracked_now=len(tracker.recs), events=counters["events"],
                            entries=counters["entries"], reconnects=stream.reconnects, error=stream.last_error, trades_blocked=stream.trades_blocked, trade_msgs=stream.trade_msgs, spend_est_sol=stream.spend_est_sol, budget_exhausted=stream.budget_exhausted, grads=counters.get("grads", 0), creators_known=len(creators.t),
                            last_event_ago=round(time.time() - stream.last_event_ts, 1) if stream.last_event_ts else None,
                            ts=time.time())
                state.set_value("early_stats", snap)
                note = (f"events={snap['events']} tracked={snap['tracked_now']} entries={snap['entries']} "
                        f"reconnects={snap['reconnects']}" + (f" err={snap['error']}" if snap["error"] else "")
                        + (" TRADE-FEED-OFF(need PUMPPORTAL_API_KEY)" if stream.trades_blocked else "")
                        + (f" trade_msgs={stream.trade_msgs} est_spend={stream.spend_est_sol}SOL" if stream.trade_url else "")
                        + (" BUDGET-REACHED" if stream.budget_exhausted else "")
                        + f" free_polls={counters.get('free_polls', 0)} free_entries={counters.get('free_entries', 0)}"
                        + f" insane={tracker.stats.get('insane_price', 0)}")
                state.record_runner_heartbeat("early-watch", "local-pc", note)
                print(f"[early-watch] {note}", flush=True)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    async def manager():
        """Sniper position manager: re-prices open early positions every few seconds (stream price when the
        coin is tracked and recently traded, DexScreener otherwise) and applies the early exit engine."""
        from executor import paper_ledger
        from layers.layer0_scoring import fetch_dexscreener_snapshot
        while True:
            await asyncio.sleep(float(os.environ.get("EARLY_MANAGE_SECONDS", "6")))
            try:
                if not any(str(p.get("source", "")).startswith("early_") for p in paper_ledger._open().values()):
                    continue
                px = sol_usd()

                def snap(chain, token):
                    r = tracker.recs.get(token)
                    if r and r.mcap_sol and time.time() - r.last_ts < 20:
                        return {"mcap_usd": r.mcap_sol * px, "liquidity_usd": None}
                    return fetch_dexscreener_snapshot(chain, token)
                await loop.run_in_executor(None, lambda: paper_ledger.manage(snap, source_prefix="early_"))
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    async def sampler():
        from layers.layer14_revival import fetch_dexscreener_batch
        while True:
            await asyncio.sleep(30)
            try:
                n = await loop.run_in_executor(None, lambda: recorder.sample(fetch_dexscreener_batch))
                counters["outcomes"] = counters.get("outcomes", 0) + n
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    async def free_confirmer():
        """Free confirmations (14 Oct): the paid trade feed only watches dev coins, so every other coin had zero buy data
        and sprint/core could never fire. Every few seconds, ask DexScreener (free, batched) for the 5-minute buy/sell
        counts and volume of young tracked coins and feed them to the tracker. Entries made this way are PAPER only."""
        from layers.layer14_revival import fetch_dexscreener_batch
        if os.environ.get("EARLY_FREE_CONFIRM", "paper").strip().lower() == "off":
            return
        poll = float(os.environ.get("EARLY_FREE_POLL_S", "12"))
        amin = float(os.environ.get("EARLY_FREE_MIN_AGE_S", "15"))
        amax = float(os.environ.get("EARLY_FREE_MAX_AGE_S", "600"))
        cap = int(float(os.environ.get("EARLY_FREE_MAX_PER_CYCLE", "150")))
        while True:
            await asyncio.sleep(poll)
            try:
                now = time.time()
                cands = sorted((r for r in tracker.recs.values() if not r.decided and amin <= now - r.created <= amax),
                               key=lambda r: r.created, reverse=True)[:cap]
                if not cands:
                    continue
                pairs = await loop.run_in_executor(None, lambda: fetch_dexscreener_batch("solana", [r.mint for r in cands]))
                px = sol_usd()
                counters["free_polls"] = counters.get("free_polls", 0) + 1
                for r in cands:
                    pair = pairs.get(r.mint)
                    if not pair:
                        continue
                    m5 = (pair.get("txns") or {}).get("m5") or {}
                    vol = float(((pair.get("volume") or {}).get("m5")) or 0)
                    mc_raw = float(pair.get("marketCap") or pair.get("fdv") or 0)
                    mc_usd = entry_gate.sane_mcap(mc_raw, getattr(r, "mcap_sol", None), px)
                    if mc_raw and not mc_usd:
                        counters["gate_rejects"] = counters.get("gate_rejects", 0) + 1
                        print(f"[gate] ignored DexScreener mcap ${mc_raw:,.0f} for {r.mint[:8]} (stream says {getattr(r, 'mcap_sol', None)} SOL)", flush=True)
                    if _RECORDER and now - r.created <= float(os.environ.get("EARLY_SNAP_MAX_AGE_S", "300")):
                        _RECORDER.on_snap(r.mint, now - r.created, int(m5.get("buys") or 0), int(m5.get("sells") or 0), vol, mc_usd, now)
                    liq_usd = float(((pair.get("liquidity") or {}).get("usd")) or 0) or None
                    dec = tracker.on_free(r.mint, int(m5.get("buys") or 0), int(m5.get("sells") or 0), vol,
                                          (mc_usd / px) if (mc_usd and px) else None, liquidity_usd=liq_usd)
                    if dec:
                        counters["entries"] += 1
                        counters["free_entries"] = counters.get("free_entries", 0) + 1
                        loop.run_in_executor(None, act, dec)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    async def trend_refresher():
        """Every 2 min: pull the free trend feeds (Google Trends, Reddit, Wikipedia) into the hot-terms list."""
        import trend_feeds
        while True:
            try:
                n, notes = await loop.run_in_executor(None, trend_feeds.refresh, state)
                counters["trend_terms"] = n
                if notes:
                    print(f"[trends] {n} terms; issues: {', '.join(notes[:4])}", flush=True)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            await asyncio.sleep(int(os.environ.get("TREND_REFRESH_S", "120")))

    async def dev_wallet_refresher():
        """Every 20 min: rebuild the good-dev and smart-wallet lists from our own logs (dev_rank.py)."""
        import dev_rank
        while True:
            try:
                nd, nw = await loop.run_in_executor(None, dev_rank.refresh, state)
                counters["good_devs"], counters["smart_wallets"] = nd, nw
                print(f"[dev_rank] good devs {nd}, smart wallets {nw}", flush=True)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            await asyncio.sleep(int(os.environ.get("DEV_RANK_REFRESH_S", "1200")))

    async def leaderboard_refresher():
        """Hourly check; calls Solana Tracker's free PnL leaderboard at most once a day (needs SOLANATRACKER_API_KEY in .env)."""
        import solana_tracker
        while True:
            try:
                msg = await loop.run_in_executor(None, solana_tracker.refresh, state)
                if msg != "fresh":
                    print(f"[leaderboard] {msg}", flush=True)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            await asyncio.sleep(3600)

    async def st_first_buyers_task():
        """Every 15 min: 3 first-buyer lookups for our newest winners (Solana Tracker free credits, day cap 45)."""
        import solana_tracker, st_enrich, dev_rank
        await asyncio.sleep(180)
        while True:
            try:
                if solana_tracker.api_key():
                    mints = await loop.run_in_executor(None, dev_rank.winner_mints)
                    msg = await loop.run_in_executor(None, lambda: st_enrich.run(state, mints, max_calls=3))
                    print(f"[st_first_buyers] {msg}", flush=True)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            await asyncio.sleep(900)

    async def dev_history_backfiller():
        """Every 90 s: backfill the launch history of 2 repeat/listed devs (Helius parsed history, free DexScreener verdicts)."""
        import dev_history, dev_rank
        from executor.rpc_pool import rpc_call
        rpc = lambda m, p: rpc_call("solana", m, p, timeout=10)
        await asyncio.sleep(120)
        while True:
            try:
                devs, _ = await loop.run_in_executor(None, dev_rank.scan)
                extra = [w["address"] for w in json.load(open("pumpfun_top_devs_oct2026.json", encoding="utf-8")).get("wallets", [])] \
                    if os.path.exists("pumpfun_top_devs_oct2026.json") else []
                for d in dev_history.queue(state, devs, extra, n=3):
                    rec = await loop.run_in_executor(None, lambda d=d: dev_history.backfill_one(state, d, rpc=rpc))
                    print(f"[dev_history] {d[:6]}.. -> {rec if rec else 'no data (helius/rpc failed)'}", flush=True)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            await asyncio.sleep(int(os.environ.get("DEV_HIST_S", "60")))

    async def copy_refresher():
        """Every 45 s: pull KOL / Fomo copy-trading buys into copy_buys_v1 and re-check the coins they touched."""
        import copy_signals
        while True:
            try:
                n, notes = await loop.run_in_executor(None, copy_signals.refresh, state)
                counters["copy_mints"] = n
                book = state.get_value("copy_buys_v1") or {}
                for m in list(book):
                    if m in tracker.recs:
                        dec = tracker.evaluate(m)
                        if dec:
                            counters["entries"] += 1
                            loop.run_in_executor(None, act, dec)
                    else:
                        counters["copy_untracked"] = counters.get("copy_untracked", 0) + 1
                if notes:
                    print(f"[copy] {n} coins with copy buys; {', '.join(notes[:3])}", flush=True)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            await asyncio.sleep(int(os.environ.get("COPY_REFRESH_S", "45")))

    async def wallet_watcher():
        """Every 60 s: poll a slice of followed-trader wallets straight from the Solana RPC (no MadeOnSol / Fomo credits)."""
        import wallet_watch
        while True:
            try:
                n, notes = await loop.run_in_executor(None, wallet_watch.poll_cycle, state)
                counters["wallet_buys"] = counters.get("wallet_buys", 0) + n
                if n or (notes and notes[0] != "no wallets harvested yet"):
                    print(f"[wallet_watch] {n} new buys; {', '.join(notes[:2])}", flush=True)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            await asyncio.sleep(int(os.environ.get("WALLET_WATCH_S", "60")))

    async def live_guard():
        while True:
            await asyncio.sleep(8)
            try:
                n = await loop.run_in_executor(None, reinsert_lost_live)
                if n:
                    counters["live_reinserted"] = counters.get("live_reinserted", 0) + n
                    print(f"[early-watch] RESTORED {n} lost live position(s)", flush=True)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    health = {"alerted": 0.0}

    async def watchdog():
        """Telegram warning when the launch feed goes quiet or the trade feed is blocked."""
        while True:
            await asyncio.sleep(60)
            try:
                quiet = stream.last_event_ts and time.time() - stream.last_event_ts > 120
                if (quiet or stream.trades_blocked) and time.time() - health["alerted"] > 1800:
                    health["alerted"] = time.time()
                    msg = ("⚠️ early-watch: launch feed quiet for >2 min" if quiet else
                           "⚠️ early-watch: trade feed OFF (set PUMPPORTAL_API_KEY) -- only dev-list launches can enter")
                    await loop.run_in_executor(None, __import__("telegram_alert").send_telegram_message, msg)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    tasks = [asyncio.create_task(manager()), asyncio.create_task(sampler()), asyncio.create_task(watchdog()),
             asyncio.create_task(free_confirmer()), asyncio.create_task(live_guard()), asyncio.create_task(trend_refresher()), asyncio.create_task(dev_wallet_refresher()), asyncio.create_task(copy_refresher()), asyncio.create_task(wallet_watcher()), asyncio.create_task(dev_history_backfiller()), asyncio.create_task(leaderboard_refresher()), asyncio.create_task(st_first_buyers_task())]
    hk = asyncio.create_task(housekeeping())
    try:
        await stream.run_forever()
    finally:
        hk.cancel()
        for t in tasks:
            t.cancel()


def main():
    print("[early-watch] started (PumpPortal stream, paper entries only)", flush=True)
    while True:
        try:
            asyncio.run(main_async())
        except KeyboardInterrupt:
            return
        except Exception:  # the watcher must never die
            traceback.print_exc()
            time.sleep(5)


if __name__ == "__main__":
    main()
