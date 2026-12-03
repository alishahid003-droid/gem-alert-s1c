path = "executor/position_state.py"
with open(path, "r", encoding="utf-8") as f:
    src = f.read()

# 1. inner function: accept and store signal
old_inner = '''def record_stage_entry(chain: str, token: str, stage: str, usd_amount: float,
                        entry_mcap: Optional[float], reason: str):
    """stage: 'stage1' or 'stage2'. Adds to the position, doesn't overwrite
    the other stage's entry if one already exists."""
    pos = get_position(chain, token)
    if not pos or pos.get("never_bought"):
        pos = {"chain": chain, "token": token, "stages": {}, "total_usd": 0.0,
               "opened_ts": time.time(), "status": "open"}
    pos["stages"][stage] = {
        "usd_amount": usd_amount, "entry_mcap": entry_mcap,
        "reason": reason, "ts": time.time(),
    }
    pos["total_usd"] = sum(s["usd_amount"] for s in pos["stages"].values())
    pos["double_confirmed"] = "stage1" in pos["stages"] and "stage2" in pos["stages"]
    state.set_value(_key(chain, token), pos)
    return pos'''

new_inner = '''def record_stage_entry(chain: str, token: str, stage: str, usd_amount: float,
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
    return pos'''

assert old_inner in src
src = src.replace(old_inner, new_inner, 1)

# 2. outer wrapper: pass signal through
old_wrap = '''def record_stage_entry(chain: str, token: str, stage: str, usd_amount: float,
                        entry_mcap: Optional[float], reason: str):
    pos = _record_stage_entry_inner(chain, token, stage, usd_amount, entry_mcap, reason)
    _index_add(chain, token)
    return pos'''

new_wrap = '''def record_stage_entry(chain: str, token: str, stage: str, usd_amount: float,
                        entry_mcap: Optional[float], reason: str, signal: Optional[str] = None):
    pos = _record_stage_entry_inner(chain, token, stage, usd_amount, entry_mcap, reason, signal=signal)
    _index_add(chain, token)
    return pos'''

assert old_wrap in src
src = src.replace(old_wrap, new_wrap, 1)

with open(path, "w", encoding="utf-8") as f:
    f.write(src)
print("OK")
