path = "tests/test_executor_entrypoint.py"
with open(path, "r", encoding="utf-8") as f:
    src = f.read()

old = '''    entrypoint.handle_stage1_candidate(
        "robinhood_chain", "0xRealToken1", score_band="A", deployer_tier="elite",
        convergence_count=3, entry_mcap=50000,
    )
    assert paper_ledger.module_open_count("stage1") == 0, (
        "a paper position was opened for a real-money chain -- paper trading must not exist "
        "at all for robinhood_chain/base"
    )
    # The real store still gets the entry, with the signal tagged on it.
    pos = position_state.get_position("robinhood_chain", "0xRealToken1")
    assert pos is not None
    assert pos["stages"]["stage1"]["signal"] == "deployer_trusted"

    # Solana (paper/pattern-ID only) is completely unaffected.
    entrypoint.handle_stage1_candidate(
        "solana", "MintPaperStillWorks", score_band="A", deployer_tier="elite",
        convergence_count=3, entry_mcap=50000,
    )
    assert paper_ledger.module_open_count("stage1") == 1, "solana's paper trading must be unaffected"'''

new = '''    assert len(paper_ledger._open()) == 0, "fixture leaked a paper position before the test ran"

    entrypoint.handle_stage1_candidate(
        "robinhood_chain", "0xRealToken1", score_band="A", deployer_tier="elite",
        convergence_count=3, entry_mcap=50000,
    )
    assert len(paper_ledger._open()) == 0, (
        "a paper position was opened for a real-money chain -- paper trading must not exist "
        "at all for robinhood_chain/base"
    )
    # The real store still gets the entry, with the signal tagged on it.
    pos = position_state.get_position("robinhood_chain", "0xRealToken1")
    assert pos is not None
    assert pos["stages"]["stage1"]["signal"] == "deployer_trusted"

    # Solana (paper/pattern-ID only) is completely unaffected.
    entrypoint.handle_stage1_candidate(
        "solana", "MintPaperStillWorks", score_band="A", deployer_tier="elite",
        convergence_count=3, entry_mcap=50000,
    )
    assert len(paper_ledger._open()) == 1, "solana's paper trading must be unaffected"'''

assert old in src
src = src.replace(old, new, 1)

old2 = '''    entrypoint.handle_stage2_candidate(
        "base", "0xRealToken4", current_mcap_usd=60000,
        fomo_convergence_count=3, graduated=True,
    )
    assert paper_ledger.module_open_count("stage2") == 0, (
        "a paper position was opened for a real-money chain in handle_stage2_candidate"
    )
    pos = position_state.get_position("base", "0xRealToken4")
    assert pos is not None
    assert pos["stages"]["stage2"]["signal"] == "fomo_convergence"'''

new2 = '''    result = entrypoint.handle_stage2_candidate(
        "base", "0xRealToken4", current_mcap_usd=60000,
        fomo_convergence_count=3, graduated=True,
    )
    assert len(paper_ledger._open()) == 0, (
        "a paper position was opened for a real-money chain in handle_stage2_candidate"
    )
    assert result["fired"] is True, f"stage2 did not fire -- test setup issue, not the fix under test: {result}"
    pos = position_state.get_position("base", "0xRealToken4")
    assert pos is not None
    assert pos["stages"]["stage2"]["signal"] == "fomo_convergence"'''

assert old2 in src
src = src.replace(old2, new2, 1)

with open(path, "w", encoding="utf-8") as f:
    f.write(src)
print("OK")
