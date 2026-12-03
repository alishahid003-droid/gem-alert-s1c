path = "tests/test_milestone_ladder.py"
with open(path) as f:
    src = f.read()

old_import = "import state as st\nfrom executor import books, paper_ledger as pl"
new_import = "import state as st\nfrom executor import books, paper_ledger as pl, position_state as ps"
assert old_import in src
src = src.replace(old_import, new_import, 1)

old_fire = '''def _fire_cascade(now: float):
    """Helper: arms LIVE_BOOKS=compound, seeds enough compound profit to cross the cascade's own
    $500 banked() trigger, and fires it -- used by every phase-1-cashout test, since phase 1's
    cashout is now gated on this having already happened."""
    import os
    os.environ["LIVE_BOOKS"] = "compound"
    _seed_closed_trade("compound", 5000.0, now - 1000, "cascade_seed")
    result = books.check_sprint_compound_cascade(now - 1000)
    assert result is not None and result.get("fired") is True, "cascade did not fire in test setup"
    return result'''

new_fire = '''def _seed_real_closed_trade(module: str, pnl_usd: float, usd_amount: float, token: str):
    """15 Nov 2026: real-money counterpart to _seed_closed_trade() above. Once compound is
    listed in LIVE_BOOKS, books.banked()/check_sprint_compound_cascade() read REAL closed
    trades from position_state (via books.compound_banked_real()), not paper's CLOSED_KEY rows
    -- see executor/books.py's compound_banked_real()/banked() docstrings for why. Records one
    real closed position the way multichain_sniper.py's act() actually records a real trade:
    record_stage_entry(..., f"{module}_real", ...), record_fill(...), close_position(...)."""
    ps.record_stage_entry("robinhood_chain", token, f"{module}_real", usd_amount, 50_000,
                           f"real {module} buy attempt: ok")
    ps.record_fill("robinhood_chain", token, 1000.0, tx_signature="0xtest_milestone")
    ps.close_position("robinhood_chain", token, "test_exit", exit_usd=usd_amount + pnl_usd)


def _fire_cascade(now: float):
    """Helper: arms LIVE_BOOKS=compound, seeds enough REAL compound profit to cross the
    cascade's own $500 banked() trigger, and fires it -- used by every phase-1-cashout test,
    since phase 1's cashout is now gated on this having already happened.

    15 Nov 2026: switched from seeding a PAPER closed trade (_seed_closed_trade) to a REAL one
    (_seed_real_closed_trade) -- now that compound is live-armed here (LIVE_BOOKS=compound),
    books.banked()/check_sprint_compound_cascade() correctly ignore paper P&L entirely and
    read real position_state records instead, so a paper seed no longer fires the cascade in
    this test, exactly as it should no longer fire it for real money either."""
    import os
    os.environ["LIVE_BOOKS"] = "compound"
    _seed_real_closed_trade("compound", 5000.0, 20.0, "cascade_seed_real")
    result = books.check_sprint_compound_cascade(now - 1000)
    assert result is not None and result.get("fired") is True, "cascade did not fire in test setup"
    return result'''

assert old_fire in src, "fire_cascade anchor not found"
src = src.replace(old_fire, new_fire, 1)

with open(path, "w") as f:
    f.write(src)
print("patched test_milestone_ladder.py")
