path = "executor/entrypoint.py"
with open(path, "r", encoding="utf-8") as f:
    src = f.read()

old = '''    decision = triggers.evaluate_stage2(chain, token, current_mcap_usd, fomo_convergence_count, graduated)
    if _paper_eligible(decision):
        from executor.config import EXECUTOR_CONFIG
        paper_ledger.open_paper(chain, token, "stage2", signal_name,
                                EXECUTOR_CONFIG.stage2_position_usd, current_mcap_usd,
                                tags={"traders": fomo_convergence_count})
    if decision.should_fire:
        allowed, why = paper_ledger.signal_allowed(signal_name)
        if not allowed:
            return {"fired": False, "stage": "stage2", "reason": f"paper-record gate: {why}"}
    if not decision.should_fire:
        return {"fired": False, "stage": "stage2", "reason": decision.reason}
    if _sprint_only():
        return {"fired": False, "stage": "stage2", "reason": "sprint mode: wallet reserved for the sprint (paper only)"}

    position_state.record_stage_entry(chain, token, "stage2", decision.position_usd, current_mcap_usd, decision.reason)'''

new = '''    decision = triggers.evaluate_stage2(chain, token, current_mcap_usd, fomo_convergence_count, graduated)
    # 15 Nov 2026 (Ali, explicit instruction): same real-vs-paper split as handle_stage1_candidate
    # above -- a real-money chain never opens a paper position here; solana/bsc are unaffected.
    _real_chain = chain not in _LIVE_BLOCKED_CHAINS
    if _paper_eligible(decision) and not _real_chain:
        from executor.config import EXECUTOR_CONFIG
        paper_ledger.open_paper(chain, token, "stage2", signal_name,
                                EXECUTOR_CONFIG.stage2_position_usd, current_mcap_usd,
                                tags={"traders": fomo_convergence_count})
    if decision.should_fire:
        if _real_chain:
            allowed, why = position_state.real_signal_allowed(signal_name)
            gate_label = "real-record gate"
        else:
            allowed, why = paper_ledger.signal_allowed(signal_name)
            gate_label = "paper-record gate"
        if not allowed:
            return {"fired": False, "stage": "stage2", "reason": f"{gate_label}: {why}"}
    if not decision.should_fire:
        return {"fired": False, "stage": "stage2", "reason": decision.reason}
    if _sprint_only():
        return {"fired": False, "stage": "stage2", "reason": "sprint mode: wallet reserved for the sprint (paper only)"}

    position_state.record_stage_entry(chain, token, "stage2", decision.position_usd, current_mcap_usd,
                                       decision.reason, signal=signal_name)'''

assert old in src
src = src.replace(old, new, 1)
with open(path, "w", encoding="utf-8") as f:
    f.write(src)
print("OK")
