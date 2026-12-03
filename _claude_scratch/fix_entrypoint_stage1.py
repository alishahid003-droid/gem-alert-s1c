path = "executor/entrypoint.py"
with open(path, "r", encoding="utf-8") as f:
    src = f.read()

old = '''    decision = triggers.evaluate_stage1(chain, token, score_band, deployer_tier, convergence_count,
                                        signal_coverage=signal_coverage)
    signal = paper_ledger.classify_stage1_signal(score_band, deployer_tier, convergence_count, signal_coverage)
    ctx = dict(entry_ctx or {})
    ctx.setdefault("liquidity_usd", liquidity_usd)
    ctx.setdefault("signals", 1 + int(deployer_tier in ("elite", "good")) + int(convergence_count >= 2))
    guard_ok, guard_why = entry_guards.check(score_band, triggers.stage1_position_usd_for_band(score_band), ctx)
    if signal and _paper_eligible(decision):
        paper_ledger.open_paper(chain, token, "stage1", signal,
                                triggers.stage1_position_usd_for_band(score_band), entry_mcap,
                                band=score_band, liquidity_usd=liquidity_usd,
                                guard="pass" if guard_ok else "blocked")
    if decision.should_fire:
        allowed, why = paper_ledger.signal_allowed(signal)
        if not allowed:
            return {"fired": False, "stage": "stage1", "reason": f"paper-record gate: {why}"}
        if not guard_ok:
            return {"fired": False, "stage": "stage1", "reason": f"entry guard: {guard_why}"}
    if not decision.should_fire:
        return {"fired": False, "stage": "stage1", "reason": decision.reason}
    if _sprint_only():
        return {"fired": False, "stage": "stage1", "reason": "sprint mode: wallet reserved for the sprint (paper only)"}

    position_state.record_stage_entry(chain, token, "stage1", decision.position_usd, entry_mcap, decision.reason)'''

new = '''    decision = triggers.evaluate_stage1(chain, token, score_band, deployer_tier, convergence_count,
                                        signal_coverage=signal_coverage)
    signal = paper_ledger.classify_stage1_signal(score_band, deployer_tier, convergence_count, signal_coverage)
    ctx = dict(entry_ctx or {})
    ctx.setdefault("liquidity_usd", liquidity_usd)
    ctx.setdefault("signals", 1 + int(deployer_tier in ("elite", "good")) + int(convergence_count >= 2))
    guard_ok, guard_why = entry_guards.check(score_band, triggers.stage1_position_usd_for_band(score_band), ctx)
    # 15 Nov 2026 (Ali, explicit instruction -- "I do not want paper trades anymore... for
    # base/robinhood... real balances, real wallet balances, real equity, real trades"): a
    # real-money chain (not in _LIVE_BLOCKED_CHAINS, i.e. robinhood_chain/base) never opens a
    # paper position here any more -- solana/bsc (both _LIVE_BLOCKED_CHAINS, paper-only by
    # design) are completely unaffected and keep opening paper exactly as before. The
    # signal_allowed() gate below is real-data for a real-money chain (real_signal_allowed(),
    # built off executor.position_state's own closed positions) rather than paper's.
    _real_chain = chain not in _LIVE_BLOCKED_CHAINS
    if signal and _paper_eligible(decision) and not _real_chain:
        paper_ledger.open_paper(chain, token, "stage1", signal,
                                triggers.stage1_position_usd_for_band(score_band), entry_mcap,
                                band=score_band, liquidity_usd=liquidity_usd,
                                guard="pass" if guard_ok else "blocked")
    if decision.should_fire:
        if _real_chain:
            allowed, why = position_state.real_signal_allowed(signal)
            gate_label = "real-record gate"
        else:
            allowed, why = paper_ledger.signal_allowed(signal)
            gate_label = "paper-record gate"
        if not allowed:
            return {"fired": False, "stage": "stage1", "reason": f"{gate_label}: {why}"}
        if not guard_ok:
            return {"fired": False, "stage": "stage1", "reason": f"entry guard: {guard_why}"}
    if not decision.should_fire:
        return {"fired": False, "stage": "stage1", "reason": decision.reason}
    if _sprint_only():
        return {"fired": False, "stage": "stage1", "reason": "sprint mode: wallet reserved for the sprint (paper only)"}

    position_state.record_stage_entry(chain, token, "stage1", decision.position_usd, entry_mcap,
                                       decision.reason, signal=signal)'''

assert old in src
src = src.replace(old, new, 1)
with open(path, "w", encoding="utf-8") as f:
    f.write(src)
print("OK")
