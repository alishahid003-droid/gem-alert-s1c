path = "executor/swap_executor.py"
with open(path) as f:
    src = f.read()

old_base = '''    filled_tokens = _get_evm_fill_amount("base", confirmed.get("receipt") or {}, token_checksum, account.address)
    result = ExecutionResult(True, "buy submitted and confirmed", tx_signature=tx_hash,
                              filled_usd=usd_amount, filled_amount_tokens=filled_tokens)
    _log_trade("buy", "base", token_checksum, result)
    return result'''

new_base = '''    filled_tokens = _get_evm_fill_amount("base", confirmed.get("receipt") or {}, token_checksum, account.address)
    result = ExecutionResult(True, "buy submitted and confirmed", tx_signature=tx_hash,
                              filled_usd=usd_amount, filled_amount_tokens=filled_tokens)
    _log_trade("buy", "base", token_checksum, result)
    # 15 Nov 2026 (Ali, execution-speed fix): kick off the sell-side approve() in the
    # background now, while there's real idle time before exit_rules/moonbag's next poll
    # cycle could possibly trigger a sell -- see _preapprove_base_background's docstring.
    # Fire-and-forget, never blocks this return, never affects the buy result above.
    _preapprove_base_background(token_checksum)
    return result'''

assert old_base in src, "base buy return anchor not found"
src = src.replace(old_base, new_base, 1)

old_rhc = '''    result = ExecutionResult(True, "buy submitted and confirmed", tx_signature=tx_hash,
                              filled_usd=usd_amount, filled_amount_tokens=filled_tokens)
    _log_trade("buy", "robinhood_chain", token_checksum, result)
    return result'''

new_rhc = '''    result = ExecutionResult(True, "buy submitted and confirmed", tx_signature=tx_hash,
                              filled_usd=usd_amount, filled_amount_tokens=filled_tokens)
    _log_trade("buy", "robinhood_chain", token_checksum, result)
    # 15 Nov 2026 (Ali, execution-speed fix): kick off the TWO sell-side approve() calls in
    # the background now (ERC20->Permit2, Permit2->Router) -- see
    # _preapprove_rhc_background's docstring. Fire-and-forget, never blocks this return.
    _preapprove_rhc_background(token_checksum)
    return result'''

assert old_rhc in src, "rhc buy return anchor not found"
src = src.replace(old_rhc, new_rhc, 1)

with open(path, "w") as f:
    f.write(src)
print("wired pre-approve calls into both buy functions")
