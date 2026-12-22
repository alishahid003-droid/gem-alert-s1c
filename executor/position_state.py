"""
Position tracking across Stage 1 / Stage 2 -- reuses state.py's existing
get_value/set_value backend (Upstash when configured, local JSON otherwise),
same pattern as every other layer's cross-cycle state.

A "position" here is keyed by (chain, token_address) and records which
stage(s) have fired on it, so:
  - Stage 2 doesn't need Stage 1 to have fired first (per Ali's direction --
    they're independent triggers), but if Stage 1 DID fire, Stage 2 knows to
    stack onto the existing position rather than treating it as fresh.
  - Neither stage fires twice on the same token.
  - The double-confirmed tier (both stages fired) is just "check both flags
    are set" -- no separate bookkeeping needed.
"""
import time
from typing import Optional

import state
import reasoning_log


def _key(chain: str, token: str) -> str:
    return f"exec_position:{chain}:{token.lower()}"


def get_position(chain: str, token: str) -> Optional[dict]:
    return state.get_value(_key(chain, token))


def record_stage_entry(chain: str, token: str, stage: str, usd_amount: float,
                        entry_mcap: Optional[float], reason: str, signal: Optional[str] = None):
    """stage: 'stage1' or 'stage2'. Adds to the position, doesn't overwrite
    the other stage's entry if one already exists.

    signal (added 15 Nov 2026, Ali, explicit instruction -- real win-rate gate to replace
    paper_ledger.signal_allowed()): the signal classification this entry fired under (e.g.
    "deployer_trusted", "score_band_B", "fomo_convergence") -- a distinct, queryable field so
    real_signal_allowed() below can filter real closed positions by signal type, the same way
    paper_ledger.signal_allowed() already filters paper rows by r.get("signal"). Optional and
    defaults to None so every pre-existing caller that doesn't pass it keeps working unchanged."""
    pos = get_position(chain, token)
    if not pos or pos.get("never_bought"):
        pos = {"chain": chain, "token": token, "stages": {}, "total_usd": 0.0,
               "opened_ts": time.time(), "status": "open"}
    pos["stages"][stage] = {
        "usd_amount": usd_amount, "entry_mcap": entry_mcap,
        "reason": reason, "ts": time.time(), "signal": signal,
    }
    pos["total_usd"] = sum(s["usd_amount"] for s in pos["stages"].values())
    pos["double_confirmed"] = "stage1" in pos["stages"] and "stage2" in pos["stages"]
    state.set_value(_key(chain, token), pos)
    return pos


def has_stage(chain: str, token: str, stage: str) -> bool:
    pos = get_position(chain, token)
    if pos and pos.get("never_bought"):
        return False   # a cleared never-bought record doesn't block a real buy later
    return bool(pos and stage in pos.get("stages", {}))


def record_pool_key(chain: str, token: str, pool_key: dict, pool_id: Optional[str] = None,
                     block: Optional[int] = None) -> None:
    """2 Dec 2026 (Claude, real incident -- Ali, real $2 execution-timing test hung
    10+ minutes inside find_v4_pool()'s backward block scan on robinhood_chain):
    a v4 PoolKey (currency0, currency1, fee, tickSpacing, hooks) is IMMUTABLE once
    a pool is created -- it never changes for the life of that token. Every sell
    was re-discovering it from scratch via the same slow backward eth_getLogs scan
    the buy just used seconds earlier, paying that cost (which can run to several
    real minutes if the token's pool isn't in the very first chunk) a SECOND time
    on every single exit, for information already known and unchanging since the
    buy. This is the single most important gap closed by this fix: a position
    whose pool briefly isn't found fast enough, or whose exit attempt lands when
    the RPC is slow, could not be sold at all that cycle (execute_sell returns
    ExecutionResult(False, ...) outright on a find_v4_pool miss, no retry) --
    exactly the failure mode that can leave a real position stuck through a rug.
    Called once, right after a successful buy, from execute_buy_robinhood_chain.
    No-ops silently if the position doesn't exist yet (defensive only -- the real
    caller always calls this after record_stage_entry/record_fill on the same
    position)."""
    pos = get_position(chain, token)
    if not pos:
        return
    pos["pool_key"] = pool_key
    if pool_id is not None:
        pos["pool_id"] = pool_id
    if block is not None:
        pos["pool_found_at_block"] = block
    state.set_value(_key(chain, token), pos)


def get_cached_pool_key(chain: str, token: str) -> Optional[dict]:
    """Returns the pool_key cached by record_pool_key(), or None if this
    position has none (e.g. opened before this fix existed, or the pool_key
    was never successfully recorded) -- callers MUST fall back to a fresh
    find_v4_pool() call in that case, never guess or skip the sell."""
    pos = get_position(chain, token)
    return (pos or {}).get("pool_key")


def record_fill(chain: str, token: str, amount_tokens: Optional[float], tx_signature: Optional[str] = None):
    """Adds a REAL, on-chain-confirmed token quantity to the position's
    running total -- called once per successful buy, with
    ExecutionResult.filled_amount_tokens (never the requested USD size).
    Without this, moonbag.check_and_trim() reads amount_tokens=0 off every
    position and every trim silently sells nothing. A None or non-positive
    amount is deliberately ignored (never treated as "add 0") rather than
    zeroing out an existing total -- a fill-parsing failure on one call
    shouldn't erase a real quantity recorded by an earlier one (e.g. Stage 1
    filled fine, Stage 2's fill-amount parse failed for an unrelated reason).

    Real gap this closes (Sept 28 2026): a buy whose on-chain tx SUCCEEDED
    but whose fill-amount parsing failed (or a "sent but could not confirm"
    result that still carries a tx_signature) used to look IDENTICAL to a
    position that was opened but never bought into at all -- amount_tokens
    stays unset either way, so moonbag/defensive_sell can't tell "we have
    no idea how many tokens we hold" apart from "we hold none." Now that
    case is tagged fill_status="unconfirmed_amount" with the tx_signature
    recorded, so it's visible for manual reconciliation instead of silently
    indistinguishable from an unopened position."""
    if amount_tokens is None or amount_tokens <= 0:
        pos = get_position(chain, token)
        if pos and tx_signature:
            pos["fill_status"] = "unconfirmed_amount"
            pos.setdefault("unconfirmed_fills", []).append({"tx_signature": tx_signature, "ts": time.time()})
            state.set_value(_key(chain, token), pos)
        return
    pos = get_position(chain, token)
    if not pos:
        return
    pos["amount_tokens"] = pos.get("amount_tokens", 0.0) + amount_tokens
    pos["fill_status"] = "confirmed"
    state.set_value(_key(chain, token), pos)
    # 22 Dec 2026 (Ali, explicit: real base/robinhood_chain execution needs the same per-trade
    # REASONING LOG coverage paper_ledger.py already has -- found live that real trades here
    # were completely invisible in logs/trade_reasons.jsonl, only solana/paper showed up, because
    # live-armed base/robinhood_chain entries go through THIS file (position_state.py), never
    # paper_ledger.py, per Ali's 14 Nov 2026 explicit "no paper traces for those chains"
    # instruction. record_fill() with a confirmed amount is the genuine, on-chain-confirmed OPEN
    # moment (record_stage_entry() fires earlier, before the buy is even attempted, so it is not
    # the right point to log an open). Logged once per (chain, token) real position -- guarded by
    # _reasoning_logged so a position with 2 stages (stage1 then stage2) doesn't double-log.
    # Logging only, same try/except-wrapped, pytest-guarded convention reasoning_log.py itself
    # already uses -- a failure here can never affect the real fill it just recorded.
    try:
        if not pos.get("_reasoning_logged_open"):
            stages = pos.get("stages") or {}
            any_stage = next(iter(stages.values()), {}) if stages else {}
            reasoning_log.log_open(
                f"real:{chain}:{token}", chain, token, "real_position_state",
                None, pos.get("total_usd"), any_stage.get("entry_mcap"),
                any_stage.get("signal"), None,
                f"real fill confirmed via position_state, stages={list(stages.keys())}, "
                f"signal={any_stage.get('signal')!r}, reason={any_stage.get('reason')!r}",
            )
            pos["_reasoning_logged_open"] = True
            state.set_value(_key(chain, token), pos)
    except Exception:  # noqa: BLE001 -- logging must never affect a real fill
        pass


def mark_stage_buy_failed(chain: str, token: str, stage: str, reason: str = ""):
    """Called when the real buy for a stage that just fired failed outright
    (ExecutionResult.ok is False). Deliberately does NOT remove the stage
    entry or clear has_stage() -- triggers.evaluate_stage1/2 use has_stage()
    to guarantee a stage only ever fires ONCE per token
    (test_stage1_already_fired_blocks_second_entrypoint_call encodes this on
    purpose: retrying a persistently-failing token every single poll cycle
    forever would be its own bug, hammering the same dead RPC/liquidity
    problem repeatedly). A failed buy is still a real, final outcome for
    that stage -- it just isn't a MONEY outcome.

    Real bug this closes instead (Sept 28 2026): record_stage_entry runs
    BEFORE the buy is attempted (the trade decision, including committing
    usd_amount to total_usd, is locked in ahead of the network call) -- so a
    buy that fails outright used to leave that usd_amount permanently
    counted in stage_committed_usd() forever, with zero tokens ever
    received, silently shrinking the real trading budget on every failed
    buy with no recovery path. Tagging the stage entry buy_status='failed'
    lets stage_committed_usd() exclude it from committed budget (see that
    function) while has_stage() still reports the stage as fired."""
    pos = get_position(chain, token)
    if not pos or stage not in pos.get("stages", {}):
        return None
    pos["stages"][stage]["buy_status"] = "failed"
    pos["stages"][stage]["fail_reason"] = reason
    # Recompute total_usd (real cost basis) the same way stage_committed_usd
    # now does -- a failed stage never actually spent its usd_amount, so it
    # shouldn't inflate the basis used for close_position's pnl_usd either.
    pos["total_usd"] = sum(
        s["usd_amount"] for s in pos["stages"].values() if s.get("buy_status") != "failed"
    )
    state.set_value(_key(chain, token), pos)
    return pos


def close_position(chain: str, token: str, reason: str, exit_usd: Optional[float] = None):
    pos = get_position(chain, token)
    if not pos:
        return None
    pos["status"] = "closed"
    pos["close_reason"] = reason
    pos["closed_ts"] = time.time()
    if exit_usd is not None:
        pos["exit_usd"] = exit_usd
        # FIXED Sept 30 2026: earlier partial sells (moonbag trims, the
        # breakeven lock) already returned money -- a position trimmed at 3x
        # and then stopped out was recorded as a LOSS because only the final
        # sale was compared to the whole cost. Real P&L = every sale's
        # proceeds minus the whole cost.
        trim_proceeds = sum((t.get("exit_usd") or 0.0) for t in (pos.get("moonbag_trims") or {}).values())
        pos["pnl_usd"] = exit_usd + trim_proceeds - pos["total_usd"]
    state.set_value(_key(chain, token), pos)
    _record_deployer_outcome_for_close(chain, token, pos, reason)
    # 22 Dec 2026 (Ali, explicit: real reasoning-log coverage for position_state.py too):
    # logging-only, try/except-wrapped, same convention as every other reasoning_log.py call --
    # never lets a logging failure affect the real close that already happened above.
    try:
        reasoning_log.log_close(
            f"real:{chain}:{token}", chain, token, "real_position_state",
            "close", reason, pos.get("pnl_usd"),
            round(100.0 * pos["pnl_usd"] / pos["total_usd"], 2)
            if pos.get("pnl_usd") is not None and pos.get("total_usd") else None,
            pos.get("opened_ts"),
        )
    except Exception:  # noqa: BLE001
        pass
    return pos


def _record_deployer_outcome_for_close(chain: str, token: str, pos: dict, reason: str):
    """Ties this position's real, priced outcome to the token's deployer
    wallet so state.py's deployer track record builds up from our own
    trade history (Sept 30 2026, Ali: "build that and also do that vice
    versa... blacklist this developer and avoid coins launched from him").

    Solana only -- layer0_scoring.fetch_solana_token_deployer is
    Solana-RPC-specific, same restriction as every other deployer-wallet
    lookup in this codebase. Best-effort and deliberately swallows any
    lookup failure: a deployer-reputation write is a nice-to-have on top of
    a real close_position() call, and must never be the thing that breaks
    one. Skipped entirely on an unpriced close (pnl_usd is None) -- no real
    outcome to attribute to the deployer either way."""
    if chain != "solana":
        return
    pnl_usd = pos.get("pnl_usd")
    if pnl_usd is None:
        return
    outcome = "rug" if reason.startswith("defensive_sell") else ("win" if pnl_usd > 0 else "loss")
    try:
        from layers.layer0_scoring import fetch_solana_token_deployer
        deployer_wallet = fetch_solana_token_deployer(token)
    except Exception as e:
        print(f"[position_state] deployer lookup skipped for {token[:8]}: {e}")
        return
    if not deployer_wallet:
        return
    pos["deployer_wallet"] = deployer_wallet
    state.set_value(_key(chain, token), pos)
    state.record_deployer_outcome(deployer_wallet, token, chain, outcome, pnl_usd)
    print(f"[position_state] deployer {deployer_wallet[:8]} outcome={outcome} "
          f"pnl=${pnl_usd:.2f} for {token[:8]}")


def list_open_positions() -> list:
    """NOTE: state.py has no native "list keys by prefix" op (Upstash's REST
    API doesn't cheaply support SCAN over a single GET/SET pattern) -- so
    this relies on a separate index list maintained alongside individual
    position records, updated by record_stage_entry/close_position below.

    Fetches every indexed position in ONE pipelined state.get_values() call
    rather than one state.get_value() per key (Ali, Sept 30 2026 -- this
    was the root cause of the dashboard's /api/data hanging for minutes:
    with dozens of positions accumulated from weeks of testing, the old
    per-key loop meant dozens of sequential HTTP round trips, each subject
    to utils/http.py's own retry/backoff stack)."""
    index = state.get_value("exec_position_index") or []
    records = state.get_values(index)
    return [pos for pos in records.values() if pos and pos.get("status") == "open"]


def list_closed_positions(limit: int = 100) -> list:
    """Mirrors list_open_positions() but for status == 'closed' -- feeds
    the dashboard's Closed Positions table (Tasks Left #3/#5, Sept 25
    2026). Newest-closed first. Same pipelined-batch-fetch fix as
    list_open_positions() above."""
    index = state.get_value("exec_position_index") or []
    records = state.get_values(index)
    closed = [pos for pos in records.values()
              if pos and pos.get("status") == "closed" and not pos.get("never_bought")]
    closed.sort(key=lambda p: p.get("closed_ts", 0), reverse=True)
    return closed[:limit]


def realized_pnl_summary() -> dict:
    """Sum of pnl_usd across every closed position that has one (a
    position closed without a priceable exit_usd -- e.g. a sell whose
    filled_usd genuinely couldn't be computed -- is excluded from the
    total rather than counted as 0, so the number stays honest)."""
    closed = list_closed_positions(limit=100000)
    priced = [p for p in closed if p.get("pnl_usd") is not None]
    total = sum(p["pnl_usd"] for p in priced)
    wins = sum(1 for p in priced if p["pnl_usd"] > 0)
    return {
        "closed_count": len(closed), "priced_count": len(priced),
        "total_realized_pnl_usd": total, "wins": wins,
        "losses": len(priced) - wins,
    }


def module_realized_pnl_real(module_id: str, chain: str = None) -> float:
    """15 Nov 2026 (Ali, "fix everything... cascade... every single thing which is needed"):
    REAL realized P&L for a module's real-money entries (f"{module_id}_real" stage, matching
    the convention multichain_sniper.py and entrypoint.py both use), read directly from
    position_state's CLOSED positions -- the real-money counterpart to books._rows()'s paper
    pnl_usd sum, used by realized_pnl() for the paper-only books.

    Without this, compound's profit-banking ladder (COMPOUND_STAGES: $1k/$5k/$10k/$20k) and the
    $500 real-dollar cascade trigger that funds sprint/core1/core2 with real $100 each were both
    being computed off paper P&L that has no connection to the real wallet -- the same root
    disease already fixed once for compound's capital/position-count gates (14-15 Nov 2026
    incidents) and its real-buy sizing (13 Nov 2026), just not yet fixed in the BANKING math.

    A position with no priced pnl_usd (e.g. a close that couldn't compute exit_usd) is excluded
    from the sum rather than counted as 0, matching realized_pnl_summary()'s existing rule."""
    stage_name = f"{module_id}_real"
    total = 0.0
    for pos in list_closed_positions(limit=100000):
        if chain is not None and pos.get("chain") != chain:
            continue
        entry = pos.get("stages", {}).get(stage_name)
        if not entry or entry.get("buy_status") == "failed":
            continue
        if pos.get("pnl_usd") is None:
            continue
        total += pos["pnl_usd"]
    return round(total, 2)


def _signal_of(pos: dict) -> Optional[str]:
    """The signal classification a closed position fired under -- looks across every stage
    this position ever recorded (stage1, stage2, ...) and returns the first one with a
    signal tag, since a position only ever has one real signal story even if both stages
    fired. Positions recorded before the `signal` field existed (15 Nov 2026) have none --
    those are correctly excluded from real_signal_allowed()'s sample, not miscounted as a
    signal-less entry, since this function is only ever called with a specific signal filter."""
    for s in (pos.get("stages") or {}).values():
        if s.get("signal"):
            return s["signal"]
    return None


def real_signal_allowed(signal: Optional[str], chain: Optional[str] = None,
                         min_trades: Optional[int] = None, min_win_rate: Optional[float] = None) -> tuple:
    """15 Nov 2026 (Ali, explicit instruction -- real win-rate gate to replace
    paper_ledger.signal_allowed()): mirrors that function's exact logic (too little real data ->
    allowed; enough data with a losing win rate or non-positive expectancy -> refused) but reads
    REAL, priced, closed positions from this module instead of paper_ledger's simulated rows.
    This exists because signal_allowed() was a genuine safety gate, not cosmetic bookkeeping --
    it kept a signal type's real buys paper-only until its OWN track record proved it, and simply
    deleting it (rather than replacing it with a real-data equivalent) would silently remove that
    protection the moment paper trading stops for a chain. chain=None checks the signal across
    every chain combined (matches signal_allowed()'s own chain-blind behavior); pass chain= to
    scope the verdict to one chain's real track record specifically, which is the more honest
    read once a signal's real behavior can differ meaningfully by chain.

    Defaults (MIN_TRADES_FOR_VERDICT/MIN_SIGNAL_WIN_RATE) are read fresh from the same env vars
    paper_ledger.min_trades_for_verdict()/min_signal_win_rate() use, so one knob tunes both the
    paper and real versions of this gate identically unless a caller overrides it here."""
    import os
    if not signal:
        return True, "no signal"
    if min_trades is None:
        try:
            min_trades = int(os.environ.get("MIN_TRADES_FOR_VERDICT", "20"))
        except ValueError:
            min_trades = 20
    if min_win_rate is None:
        try:
            min_win_rate = float(os.environ.get("MIN_SIGNAL_WIN_RATE", "0.5"))
        except ValueError:
            min_win_rate = 0.5
    closed = list_closed_positions(limit=100000)
    rows = [p for p in closed if p.get("pnl_usd") is not None and _signal_of(p) == signal
            and (chain is None or p.get("chain") == chain)]
    n = len(rows)
    if n < min_trades:
        return True, f"{signal}: {n} real trades so far (verdict at {min_trades})"
    wins = sum(1 for p in rows if p["pnl_usd"] > 0)
    win_rate = wins / n
    # pnl_pct per row: pnl_usd / the real cost basis (total_usd) -- real records don't store a
    # pct directly the way paper rows do, so it's derived here the same way exit_rules/moonbag
    # already express real returns as a fraction of cost.
    pct_rows = [p["pnl_usd"] / p["total_usd"] * 100 for p in rows if p.get("total_usd")]
    expectancy_pct = sum(pct_rows) / len(pct_rows) if pct_rows else 0.0
    if win_rate < min_win_rate or expectancy_pct <= 0:
        return False, (f"{signal} real record {wins}/{n} wins ({win_rate * 100:.0f}%, "
                       f"expectancy {expectancy_pct:+.1f}%) below the {min_win_rate * 100:.0f}% bar")
    return True, f"{signal} real win rate {win_rate * 100:.0f}% over {n}"


def _index_add(chain: str, token: str):
    index = state.get_value("exec_position_index") or []
    key = _key(chain, token)
    if key not in index:
        index.append(key)
        state.set_value("exec_position_index", index)


# wrap record_stage_entry to keep the index updated -- done as a thin
# override rather than editing the function above, so the index-maintenance
# concern stays visibly separate from the position-record logic itself.
_record_stage_entry_inner = record_stage_entry


def record_stage_entry(chain: str, token: str, stage: str, usd_amount: float,
                        entry_mcap: Optional[float], reason: str, signal: Optional[str] = None):
    pos = _record_stage_entry_inner(chain, token, stage, usd_amount, entry_mcap, reason, signal=signal)
    _index_add(chain, token)
    return pos


def record_moonbag_trim(chain: str, token: str, tier_multiple: float,
                         pct_of_original: float, exit_usd: Optional[float]):
    """Records that a moonbag trim tier fired and sold pct_of_original of
    the ORIGINAL position (not of whatever remains) -- so tiers are additive
    and independent of each other, and re-checking after a restart still
    knows exactly which rungs already fired. Position stays 'open' after a
    trim; only defensive_sell's rug detection or an eventual full manual
    close actually closes it -- the un-trimmed remainder (the moonbag
    itself) is meant to keep riding."""
    pos = get_position(chain, token)
    if not pos:
        return None
    trims = pos.get("moonbag_trims", {})
    trims[str(tier_multiple)] = {
        "pct_of_original": pct_of_original, "exit_usd": exit_usd, "ts": time.time(),
    }
    pos["moonbag_trims"] = trims
    state.set_value(_key(chain, token), pos)
    return pos


def set_trim_ladder(chain: str, token: str, ladder_name: str, score: int, rungs: Optional[list] = None):
    """Called once, right after a Stage 1/Stage 2 fire, to lock in which
    moonbag trim ladder this position uses for its whole life. Locked at
    entry rather than recomputed on every poll so a position doesn't flip
    ladders mid-flight as signals wobble -- the conviction call is made
    once, with the best information available at entry time.

    rungs (added Sept 28 2026): an optional pre-computed (multiple, pct)
    ladder specific to THIS position -- used for the real hard-dollar-target
    ladder (moonbag.compute_hard_target_ladder), where the right multiples
    depend on this position's own entry size, not a fixed shared table like
    LADDERS_BY_NAME. None clears any previously-stored rungs (e.g. a
    downgrade path, though none exists today) so a stale custom ladder
    never survives a ladder_name change to something that shouldn't have one."""
    pos = get_position(chain, token)
    if not pos:
        return None
    pos["trim_ladder"] = ladder_name
    pos["moonshot_score"] = score
    if rungs:
        pos["trim_ladder_rungs"] = rungs
    else:
        pos.pop("trim_ladder_rungs", None)
    state.set_value(_key(chain, token), pos)
    return pos


def get_trim_ladder(chain: str, token: str) -> str:
    """Defaults to 'default' (the standard aggressive ladder) for any
    position that never had a conviction score computed for it -- e.g. an
    older position, or a caller that skipped moonbag.assess_conviction."""
    pos = get_position(chain, token)
    return (pos or {}).get("trim_ladder", "default")


def remaining_pct(chain: str, token: str) -> float:
    """1.0 minus everything already trimmed off -- what's still riding."""
    pos = get_position(chain, token)
    if not pos:
        return 0.0
    trims = pos.get("moonbag_trims", {})
    return max(0.0, 1.0 - sum(t["pct_of_original"] for t in trims.values()))


def module_open_count_real(module_id: str, chain: str = None) -> int:
    """15 Nov 2026 (Ali, explicit instruction -- "fix everything... cascade... every single
    thing which is needed"): real on-chain open-position count for a module, reading
    position_state DIRECTLY instead of paper_ledger's module_open_count_real(), which counted
    paper records with live_ok=True.

    That counting method went stale the moment multichain_sniper.py (Fix #2) and
    entrypoint.py (Fix #3) stopped creating a paper shell at all for real-eligible entries --
    both now write straight into position_state, so no new paper record ever gets live_ok=True
    again for those paths. Left unfixed, books.open_count_real() would have silently reported
    0 real positions open for compound/sprint/core1/core2 even while real trades were live,
    defeating the exact position-count safety limit Fix #1 existed to enforce.

    A position counts as "open for module_id" if ANY of its stage entries is named
    f"{module_id}_real" (the convention multichain_sniper.py's act() and entrypoint.py's
    handle_stage1/2_candidate both use for real-money stage names) and that stage's buy did
    not fail (mark_stage_buy_failed sets buy_status='failed' -- a failed buy spent no real
    money and must not count against the open-position limit, same rule stage_committed_usd
    already applies)."""
    stage_name = f"{module_id}_real"
    count = 0
    for pos in list_open_positions():
        if chain is not None and pos.get("chain") != chain:
            continue
        entry = pos.get("stages", {}).get(stage_name)
        if not entry:
            continue
        if entry.get("buy_status") == "failed":
            continue
        count += 1
    return count


def module_open_cost_real(module_id: str, chain: str = None) -> float:
    """15 Nov 2026 (Ali, explicit instruction) -- real dollars still at risk in this module's
    OPEN positions, mirroring module_open_count_real() above (same stage-name convention,
    same failed-buy exclusion) but summing usd_amount x remaining_pct instead of counting.
    This is the position_state-native replacement for paper_ledger.module_open_cost_real(),
    which read paper's bolted-on live_usd_amount field -- stale for the same reason
    module_open_count_real() above exists: Fix #2/#3 no longer create that paper record at
    all for real-eligible entries."""
    stage_name = f"{module_id}_real"
    total = 0.0
    for pos in list_open_positions():
        if chain is not None and pos.get("chain") != chain:
            continue
        entry = pos.get("stages", {}).get(stage_name)
        if not entry:
            continue
        if entry.get("buy_status") == "failed":
            continue
        remaining = remaining_pct(pos["chain"], pos["token"])
        total += entry["usd_amount"] * remaining
    return round(total, 2)


def stage_committed_usd(stage: str) -> float:
    """Sum of capital still tied up in a given stage's entries across all
    OPEN positions -- i.e. the original stage amount minus whatever
    fraction moonbag.py has already trimmed off. This is what
    triggers.py checks a new fire against the stage's budget: without it,
    evaluate_stage1/evaluate_stage2 would keep firing on every qualifying
    candidate with no regard for how much of the wallet is already
    committed, which is fine against an unlimited paper wallet but not
    against a real $50-100 one."""
    total = 0.0
    for pos in list_open_positions():
        entry = pos.get("stages", {}).get(stage)
        if not entry:
            continue
        if entry.get("buy_status") == "failed":
            # See mark_stage_buy_failed's docstring: a failed buy still
            # counts as "fired" (has_stage stays True, no re-fire) but
            # never actually spent this budget, so it must not keep
            # counting against it forever.
            continue
        remaining = remaining_pct(pos["chain"], pos["token"])
        total += entry["usd_amount"] * remaining
    return total


ORPHAN_STAGE_MIN_AGE_SECONDS = 3600


def reconcile_orphan_stages(now: Optional[float] = None,
                            min_age_seconds: float = ORPHAN_STAGE_MIN_AGE_SECONDS) -> list:
    """Self-healing repair (Sept 30 2026, found via the live diagnostic):
    two BSC stage1 records from Sept 24 20:37 UTC -- written before
    entrypoint.py called any real buy (Sept 25) and before failed buys got
    tagged (Sept 28) -- had no buy_status, no fill and no tx. They counted
    as $30 committed against a $30 Stage 1 budget, so EVERY band A/B alert
    since Sept 24 was rejected as "budget exhausted".

    A stage entry is recorded and its buy attempted in the same call, so a
    stage still carrying no buy_status after an hour, on a position with no
    token fill and no transaction of any kind, never had money behind it.
    Those stages are tagged failed (same mark_stage_buy_failed path a
    refused buy uses), which frees their budget and concurrency slot. The
    position is NOT closed -- closing would feed a fake loss into the
    deployer track record. Idempotent; returns what it repaired."""
    now = now if now is not None else time.time()
    repaired = []
    for pos in list_open_positions():
        if pos.get("amount_tokens") or pos.get("tx_signature") or pos.get("unconfirmed_fills") \
                or pos.get("fill_status"):
            continue
        for stage, entry in (pos.get("stages") or {}).items():
            if entry.get("buy_status") is not None:
                continue
            if now - float(entry.get("ts") or pos.get("opened_ts") or now) < min_age_seconds:
                continue
            mark_stage_buy_failed(pos["chain"], pos["token"], stage,
                                  reason="orphan record: no buy was ever attempted/filled (auto-repaired)")
            repaired.append((pos["chain"], pos["token"], stage))
    return repaired


def update_peak_mcap(chain: str, token: str, current_mcap: Optional[float]) -> Optional[float]:
    """Highest mcap seen since entry (for the trailing stop). Writes only
    when a new high is set."""
    pos = get_position(chain, token)
    if not pos or current_mcap is None:
        return (pos or {}).get("peak_mcap")
    if current_mcap > (pos.get("peak_mcap") or 0):
        pos["peak_mcap"] = current_mcap
        state.set_value(_key(chain, token), pos)
    return pos["peak_mcap"] if pos.get("peak_mcap") else current_mcap


def mark_breakeven_locked(chain: str, token: str, pct_sold: float):
    """After the breakeven lock sells pct_sold of the original, the moonbag
    ladder's remaining rungs apply to what's left (ladder_scale)."""
    pos = get_position(chain, token)
    if not pos:
        return None
    pos["breakeven_locked"] = True
    pos["ladder_scale"] = max(0.0, 1.0 - pct_sold)
    state.set_value(_key(chain, token), pos)
    return pos


def set_exit_profile(chain: str, token: str, profile: str):
    """Locks a position's exit profile (exit_rules), e.g. "moonshot"."""
    pos = get_position(chain, token)
    if not pos:
        return None
    pos["exit_profile"] = profile
    state.set_value(_key(chain, token), pos)
    return pos


ENTRY_SANITY_MAX_RATIO = 5.0
ENTRY_SANITY_WINDOW_SECONDS = 20 * 60
# 27 Oct 2026: a REAL incident, found live -- this rebase unconditionally trusted whatever the new
# "current_mcap" read was, with no check that the NEW read itself was sane. One paper trade got its
# entry_mcap rebased from a real ~$59,303 down to $0.04 (a garbled/near-zero read), which turned a
# $10.76 stake into a fictional $10,152,470 "win" once any real price came back in against that near-
# zero base. A bad read replacing a good one is worse than keeping the original: skip the rebase
# entirely if the proposed new entry_mcap is implausibly small to be a real token's market cap.
ENTRY_SANITY_MIN_MCAP_USD = 50.0


def sanity_rebase_entry(chain: str, token: str, current_mcap: Optional[float],
                        now: Optional[float] = None) -> bool:
    """Live diagnostic Sept 30 2026: a position showed a 3,173x "gain"
    minutes after entry -- the entry mcap had come from a different data
    source/unit (GeckoTerminal) than the one management prices with
    (DexScreener). A real memecoin doesn't move >5x either way inside 20
    minutes of our entry often enough to trust such a number, so on the
    FIRST priced management read within that window, an entry more than 5x
    away from the live mcap is re-based to the live mcap. Checked once.

    27 Oct 2026: only rebase onto a new read that is itself plausible (>= ENTRY_SANITY_MIN_MCAP_USD).
    A near-zero/garbled read is a worse number than the original entry, not a better one -- see the
    constant's comment for the real incident this closes."""
    pos = get_position(chain, token)
    if not pos or pos.get("entry_checked") or not current_mcap:
        return False
    now = now if now is not None else time.time()
    pos["entry_checked"] = True
    rebased = False
    if now - (pos.get("opened_ts") or now) <= ENTRY_SANITY_WINDOW_SECONDS and current_mcap >= ENTRY_SANITY_MIN_MCAP_USD:
        for st in (pos.get("stages") or {}).values():
            em = st.get("entry_mcap")
            if em and (current_mcap / em > ENTRY_SANITY_MAX_RATIO or em / current_mcap > ENTRY_SANITY_MAX_RATIO):
                st["entry_mcap_original"] = em
                st["entry_mcap"] = current_mcap
                rebased = True
    pos["entry_rebased"] = rebased
    state.set_value(_key(chain, token), pos)
    return rebased


NEVER_BOUGHT_CLOSE_AFTER_SECONDS = 60 * 60


def close_never_bought(now: Optional[float] = None) -> int:
    """Closes open records whose every buy failed or was refused (e.g.
    EXECUTION_ENABLED off) once they're an hour old. Before this they stayed
    'open' forever: the dashboard showed them as positions (one at a fake
    -93%), and has_stage() kept answering "stage1 already fired", so the coin
    could never be bought again -- even after going live. Sept 30 2026."""
    now = now if now is not None else time.time()
    n = 0
    for pos in list_open_positions():
        stages = pos.get("stages") or {}
        if pos.get("amount_tokens") or not stages:
            continue
        if any(st.get("buy_status") != "failed" for st in stages.values()):
            continue
        if now - (pos.get("opened_ts") or now) < NEVER_BOUGHT_CLOSE_AFTER_SECONDS:
            continue
        pos["status"] = "closed"
        pos["closed_ts"] = now
        pos["close_reason"] = "never bought (every buy failed or was refused) -- record cleared"
        pos["never_bought"] = True
        state.set_value(_key(pos["chain"], pos["token"]), pos)
        n += 1
    return n
