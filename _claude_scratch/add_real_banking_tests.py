path = "tests/test_staged_compound_banking.py"
with open(path) as f:
    src = f.read()

old_import = "import time\nimport pytest\nimport state\nfrom executor import books"
new_import = "import time\nimport pytest\nimport state\nfrom executor import books, position_state"
assert old_import in src
src = src.replace(old_import, new_import, 1)

new_tests = '''

# ---- REAL-money banking/cascade (15 Nov 2026, Ali, "fix everything... cascade... every single
# thing which is needed") -------------------------------------------------------------------
#
# Before this fix, compound_banked()/banked() always walked COMPOUND_STAGES against PAPER
# realized_pnl() even once compound went live for real money -- meaning the $1k/$5k/$10k
# banking stages and the $500 real-dollar cascade trigger (check_sprint_compound_cascade(),
# which funds sprint/core1/core2 with real $100 each) were all keyed off a number with zero
# connection to the real wallet. The fix: compound_banked_real()/realized_pnl_real()/
# total_value_real() walk the same ladder against REAL closed trades from position_state
# (f"{module_id}_real" stage convention), and banked() now calls the real version for
# compound specifically once compound is listed in LIVE_BOOKS -- exactly the same
# "_use_real_capital"-style live gate already used for the capital/position-count fixes.

def _record_real_close(chain, token, module_id, usd_amount, pnl_usd):
    """Record one REAL closed compound position the way multichain_sniper.py's act() actually
    records a real trade: record_stage_entry(..., f"{module_id}_real", ...), record_fill(...),
    then close_position(..., exit_usd=...) so pnl_usd lands on the record the same way a real
    exit does."""
    position_state.record_stage_entry(chain, token, f"{module_id}_real", usd_amount, 50_000,
                                       f"real {module_id} buy attempt: ok")
    position_state.record_fill(chain, token, 1000.0, tx_signature="0xtest")
    position_state.close_position(chain, token, "test_exit", exit_usd=usd_amount + pnl_usd)


def test_compound_banked_uses_paper_ladder_when_not_live(monkeypatch):
    """compound not listed in LIVE_BOOKS -- banked() must stay on the paper ladder, completely
    unaffected by any real position_state records, exactly as before this fix."""
    monkeypatch.setattr(books, "_live_books_from_env", lambda: set())
    _set_realized_pnl(monkeypatch, "compound", 950.0)  # paper total_value 1050, clears $1k paper-side
    _record_real_close("robinhood_chain", "RWontCount", "compound", 20.0, 50_000.0)  # huge real win, ignored
    assert books.banked("compound") == 325.0  # paper-only answer, real close had zero effect


def test_compound_banked_uses_real_ladder_when_live(monkeypatch):
    """compound listed in LIVE_BOOKS -- banked() must switch to the REAL ladder
    (compound_banked_real()), ignoring paper's realized_pnl() entirely."""
    monkeypatch.setattr(books, "_live_books_from_env", lambda: {"compound"})
    _set_realized_pnl(monkeypatch, "compound", 99_999.0)  # huge paper total_value, must be ignored
    # One real closed trade: $20 in, +$930 real pnl -> real total_value = 100 (seed) + 930 = 1030,
    # clears the $1,000 real stage -> banks 1000 * 0.325 = 325.00.
    _record_real_close("robinhood_chain", "R1", "compound", 20.0, 930.0)
    assert books.realized_pnl_real("compound") == 930.0
    assert books.total_value_real("compound") == 1030.0
    assert books.compound_banked_real("compound") == 325.0
    assert books.banked("compound") == 325.0  # banked() now returns the REAL answer, not paper's


def test_compound_real_ladder_stacks_stages_same_as_paper(monkeypatch):
    monkeypatch.setattr(books, "_live_books_from_env", lambda: {"compound"})
    # seed 100 + 4950 real pnl = total_value_real 5050, clears both $1k and $5k real stages.
    _record_real_close("robinhood_chain", "R1", "compound", 20.0, 4950.0)
    expected = round(1000 * 0.325 + 5000 * 0.375, 2)  # 2200.0 -- same math as the paper ladder
    assert books.compound_banked_real("compound") == expected
    assert books.banked("compound") == expected


def test_compound_real_ladder_excludes_failed_real_buys(monkeypatch):
    """A real buy attempt that failed outright (mark_stage_buy_failed) spent no real money and
    has no priced close -- it must not contribute to realized_pnl_real() at all."""
    monkeypatch.setattr(books, "_live_books_from_env", lambda: {"compound"})
    _record_real_close("robinhood_chain", "R1", "compound", 20.0, 930.0)  # real winner, as above
    position_state.record_stage_entry("robinhange_chain" if False else "robinhood_chain", "Rfail",
                                       "compound_real", 20.0, 50_000, "real compound buy attempt: refused")
    position_state.mark_stage_buy_failed("robinhood_chain", "Rfail", "compound_real", reason="refused")
    # Rfail was never filled/closed, so it has no pnl_usd and list_closed_positions() won't even
    # include it (status stays "open") -- but this test documents that explicitly either way.
    assert books.realized_pnl_real("compound") == 930.0
    assert books.compound_banked_real("compound") == 325.0


def test_sprint_compound_cascade_fires_off_real_banked_not_paper(monkeypatch, tmp_path):
    """The actual real-money consequence this fix protects: check_sprint_compound_cascade()'s
    $500 trigger must fire off compound's REAL banked vault, not a paper number -- it must NOT
    fire just because paper trading crossed $500 while compound sits well under that in real
    dollars, and it MUST fire once the real vault genuinely crosses it."""
    monkeypatch.setattr(state, "LOCAL_STATE_FILE", str(tmp_path / "cascade.json"), raising=False)
    monkeypatch.setattr(books, "_live_books_from_env", lambda: {"compound"})

    # Huge PAPER profit (would easily cross $500 banked on the old paper-based ladder) but a
    # small REAL profit that has NOT crossed the $1,000 real stage yet -> real banked = $0.
    _set_realized_pnl(monkeypatch, "compound", 99_999.0)
    _record_real_close("robinhood_chain", "R1", "compound", 20.0, 100.0)  # real total_value 220, no stage crossed
    assert books.banked("compound") == 0.0
    assert books.check_sprint_compound_cascade() is None  # must NOT fire on the paper number

    # Now give compound a real win that clears $1,000 real stage -> real banked = $325, still
    # under the $500 trigger -- cascade must still not fire.
    _record_real_close("robinhood_chain", "R2", "compound", 20.0, 830.0)  # cumulative real pnl 930 -> total_value_real 1030
    assert books.banked("compound") == 325.0
    assert books.check_sprint_compound_cascade() is None  # 325 < 500, not yet

    # One more real win pushes real banked past $500 -> cascade must fire now, pulling $300 out
    # of compound and crediting sprint/core1/core2 $100 each as real deposited seed money.
    _record_real_close("robinhood_chain", "R3", "compound", 20.0, 5000.0)  # total_value_real now way past $5k
    assert books.banked("compound") >= 500.0
    result = books.check_sprint_compound_cascade()
    assert result is not None and result.get("fired") is True
    for recipient in ("sprint", "core1", "core2"):
        assert books.deposited(recipient) == 100.0
'''

src = src.rstrip() + "\n" + new_tests
with open(path, "w") as f:
    f.write(src)
print("appended real-money banking/cascade tests")
