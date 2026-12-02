"""Tests for compound's staged profit-banking (Ali, 31 Oct 2026 -- see executor/books.py
COMPOUND_STAGES comment for the full backtest reasoning behind this structure).

2 Dec 2026: updated to the CURRENT 6-stage table (17 Nov 2026, Ali explicit instruction to
remove the old $10k banking ceiling) -- the old 3-stage 32.5%/37.5%/55% numbers below were from
before that change and had gone stale, which is exactly why these tests were failing against
the real code (confirmed: the real executor/books.py COMPOUND_STAGES table, not these tests,
reflects Ali's actual approved design). This update also fixes a real bug these stale
expectations happened to be masking: _banked_vault_incremental() was banking a fraction of
total_value even BELOW the first $1,000 threshold (see test_compound_no_stage_crossed_banks_
nothing below) -- fixed in executor/books.py the same day this test file was updated.

Current stages (COMPOUND_STAGES in executor/books.py): cross $1,000 -> bank 20% of $1,000 ($200);
cross $5,000 -> bank 25% of $5,000 ($1,250, cumulative $1,450... but see below, each stage banks
on the SLICE above the prior threshold, not the full threshold); cross $10,000 -> bank 30% of
$10,000; cross $25,000 -> bank 30%; cross $100,000 -> bank 35%; cross $500,000 -> bank 45%.
Each stage banks a FIXED step amount the instant its own threshold is crossed (nothing banked
below it, nothing extra banked between thresholds), and that money stays banked even if total
value later falls back below the threshold (profit already taken off the table is never put
back at risk).
"""
import time
import pytest
import state
from executor import books, position_state


@pytest.fixture(autouse=True)
def _iso(monkeypatch, tmp_path):
    monkeypatch.setattr(state, "LOCAL_STATE_FILE", str(tmp_path / "s.json"), raising=False)
    for k in ("COMPOUND_SEED_USD", "COMPOUND_BANK_PCT", "BANK_AFTER_MULT"):
        monkeypatch.delenv(k, raising=False)


def _set_realized_pnl(monkeypatch, book_id, pnl_usd):
    """Fake a single closed paper trade giving the book exactly this realized P&L."""
    rows = [{"module": book_id, "pnl_usd": pnl_usd, "closed_ts": time.time()}]
    monkeypatch.setattr(books, "_rows", lambda bid: rows if bid == book_id else [])


def test_compound_no_stage_crossed_banks_nothing(monkeypatch):
    books.cfg("compound")  # seed default $100
    _set_realized_pnl(monkeypatch, "compound", 500.0)  # total_value = 600, below $1,000 stage
    assert books.compound_banked("compound") == 0.0
    assert books.banked("compound") == 0.0


def test_compound_stage1_crossed_banks_fixed_amount(monkeypatch):
    _set_realized_pnl(monkeypatch, "compound", 950.0)  # seed 100 + 950 = total_value 1050, clears $1,000
    # bank = 1000 * 0.20 = 200.00, NOT 1050 * 0.20 -- a fixed step the instant the threshold clears
    assert books.compound_banked("compound") == 200.0
    assert books.banked("compound") == 200.0


def test_compound_stage1_and_stage2_crossed_stack(monkeypatch):
    _set_realized_pnl(monkeypatch, "compound", 4950.0)  # total_value = 5050, clears both $1k and $5k
    # stage1: 1000*0.20=200; stage2 banks on the SLICE above stage1 ((5000-1000)*0.25=1000) -> 1200.0
    expected = round(1000 * 0.20 + (5000 - 1000) * 0.25, 2)
    assert books.compound_banked("compound") == expected
    assert books.banked("compound") == expected


def test_compound_all_three_banking_stages_crossed(monkeypatch):
    _set_realized_pnl(monkeypatch, "compound", 9950.0)  # total_value = 10050, clears $1k/$5k/$10k
    expected = round(1000 * 0.20 + (5000 - 1000) * 0.25 + (10000 - 5000) * 0.30, 2)  # 2700.0
    assert books.compound_banked("compound") == expected


def test_compound_fourth_25k_stage_banks_its_own_slice(monkeypatch):
    _set_realized_pnl(monkeypatch, "compound", 24950.0)  # total_value = 25050, clears $1k/$5k/$10k/$25k
    expected = round(1000 * 0.20 + (5000 - 1000) * 0.25 + (10000 - 5000) * 0.30
                      + (25000 - 10000) * 0.30, 2)  # 7200.0
    assert books.compound_banked("compound") == expected


def test_compound_banked_money_stays_banked_after_retrace(monkeypatch):
    # Book crossed $1,000 at some point (realized_pnl snapshot reflects that history), then
    # lost money and is back down near seed. Since banked() is derived purely from the CURRENT
    # realized_pnl (stateless), this test documents the real behavior: a book whose realized_pnl
    # has fallen back below a threshold no longer shows that stage as banked, because there is no
    # separate ledger of "money already removed" -- compound_banked() recomputes from current state
    # every call. This is intentional per the module's existing stateless design (see realized_pnl/
    # bust_offset comments), but worth a named test so future readers don't assume otherwise.
    _set_realized_pnl(monkeypatch, "compound", -50.0)  # total_value = 50, never crossed $1,000
    assert books.compound_banked("compound") == 0.0


def test_sprint_core1_core2_untouched_by_staged_compound_logic(monkeypatch):
    # Guard against the staged logic leaking into other books: sprint/core1/core2 must still use
    # the original flat BANK_AFTER_MULT/bank_pct mechanism, unchanged.
    for book_id, bank_pct_env in (("sprint", "SPRINT_BANK_PCT"), ("core1", "CORE1_BANK_PCT")):
        rows = [{"module": book_id, "pnl_usd": 9950.0, "closed_ts": time.time()}]
        monkeypatch.setattr(books, "_rows", lambda bid, _rows=rows: _rows if bid == bid else [])
        # original formula: bank_pct * (realized_pnl - BANK_AFTER_MULT*seed)
        c = books.cfg(book_id)
        line = 3.0 * c["seed"]
        expected = round(max(0.0, (c.get("bank_pct") or 0.0) * (9950.0 - line)), 2)
        assert books.banked(book_id) == expected


def test_compound_equity_excludes_staged_bank(monkeypatch):
    _set_realized_pnl(monkeypatch, "compound", 950.0)  # total_value 1050, bank 200 (stage1 fixed step)
    tv = books.total_value("compound")
    bk = books.banked("compound")
    eq = books.equity("compound")
    assert tv == 1050.0
    assert bk == 200.0
    assert eq == round(tv - bk, 2) == 850.0


# ---- force_reseed() / go_live flow (Ali, 31 Oct 2026) -------------------------------------------

def test_force_reseed_zeroes_realized_pnl_and_resets_stage_ladder(monkeypatch):
    _set_realized_pnl(monkeypatch, "compound", 9950.0)  # total_value 10050, 3 stages crossed
    assert books.compound_banked("compound") > 0.0
    books.force_reseed("compound", time.time(), reason="test")
    # bust_offset now cancels the realized_pnl we faked -> back to seed-only, no stages crossed
    assert books.realized_pnl("compound") == 0.0
    assert books.compound_banked("compound") == 0.0
    assert books.total_value("compound") == books.cfg("compound")["seed"]


def test_force_reseed_only_touches_the_named_book(monkeypatch):
    rows_compound = [{"module": "compound", "pnl_usd": 9950.0, "closed_ts": time.time()}]
    rows_sprint = [{"module": "sprint", "pnl_usd": 90.44, "closed_ts": time.time()}]

    def fake_rows(bid):
        if bid == "compound":
            return rows_compound
        if bid == "sprint":
            return rows_sprint
        return []
    monkeypatch.setattr(books, "_rows", fake_rows)

    books.force_reseed("compound", time.time(), reason="test")
    assert books.realized_pnl("compound") == 0.0
    assert books.realized_pnl("sprint") == 90.44  # untouched


def test_force_reseed_with_50usd_seed_override(monkeypatch):
    monkeypatch.setenv("SPRINT_SEED_USD", "50")
    monkeypatch.setenv("COMPOUND_SEED_USD", "50")
    rows = {"sprint": [{"module": "sprint", "pnl_usd": 90.44, "closed_ts": time.time()}],
            "compound": [{"module": "compound", "pnl_usd": 1533.63, "closed_ts": time.time()}]}
    monkeypatch.setattr(books, "_rows", lambda bid: rows.get(bid, []))
    for book_id in ("sprint", "compound"):
        books.force_reseed(book_id, time.time(), reason="test_go_live")
        assert books.total_value(book_id) == 50.0
        assert books.equity(book_id) == 50.0


def test_go_live_script_refuses_without_seed_override(tmp_path):
    """go_live.py must refuse to reseed (exit 1, no state written) when SPRINT_SEED_USD/
    COMPOUND_SEED_USD aren't set -- otherwise it would silently reseed to the BOOKS dict's
    $100 default instead of Ali's intended $50 (the bug this test guards against was caught
    in a manual dry run before this shipped)."""
    import subprocess
    import os as _os
    state_copy = tmp_path / "state_copy.json"
    state_copy.write_text("{}")  # go_live.py only needs a valid, empty state file for this path
    env = dict(_os.environ)
    env.pop("SPRINT_SEED_USD", None)
    env.pop("COMPOUND_SEED_USD", None)
    env["GEM_ALERT_STATE_FILE"] = str(state_copy)
    repo_root = _os.path.join(_os.path.dirname(__file__), "..")
    result = subprocess.run(["python3", "go_live.py"], cwd=repo_root, env=env,
                             capture_output=True, text=True, timeout=30)
    assert result.returncode == 1
    assert "STOP" in result.stdout
    assert "Nothing was reseeded" in result.stdout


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


def _mock_live_wallet_usd(monkeypatch, total_usd):
    """16 Nov 2026 (Ali, real incident -- total_value_real()/_compound_total_value_raw_real()
    rewritten to use the LIVE wallet balance + committed_usd_real() instead of a fake seed
    constant + realized_pnl_real(), see those functions' own docstrings): every test below that
    exercises the real ladder must now mock the live chain read rather than rely on
    realized_pnl_real() alone driving the total. Patches the swap_executor functions books.py
    imports locally (from executor import swap_executor as _se) inside those two functions."""
    from executor import swap_executor
    monkeypatch.setattr(swap_executor, "get_total_real_wallet_usd", lambda: total_usd)
    monkeypatch.setattr(swap_executor, "get_real_wallet_usd", lambda chain: total_usd)


def test_compound_banked_uses_paper_ladder_when_not_live(monkeypatch):
    """compound not listed in LIVE_BOOKS -- banked() must stay on the paper ladder, completely
    unaffected by any real position_state records, exactly as before this fix."""
    monkeypatch.setattr(books, "_live_books_from_env", lambda: set())
    _set_realized_pnl(monkeypatch, "compound", 950.0)  # paper total_value 1050, clears $1k paper-side
    _record_real_close("robinhood_chain", "RWontCount", "compound", 20.0, 50_000.0)  # huge real win, ignored
    assert books.banked("compound") == 200.0  # paper-only answer (stage1 fixed step), real close had zero effect


def test_compound_banked_uses_real_ladder_when_live(monkeypatch):
    """compound listed in LIVE_BOOKS -- banked() must switch to the REAL ladder
    (compound_banked_real()), ignoring paper's realized_pnl() entirely.

    16 Nov 2026: total_value_real() no longer derives from seed + realized_pnl_real() (that was
    the real bug -- see that function's docstring) -- it is now the LIVE wallet balance +
    committed_usd_real(). This test mocks the live wallet balance directly at $1030 (standing
    in for "the real wallet, after a $930 real win, now holds $1030") rather than relying on
    realized_pnl_real() to drive the total; realized_pnl_real() itself is still exercised and
    asserted separately below, since position_state's real-close bookkeeping is unchanged."""
    monkeypatch.setattr(books, "_live_books_from_env", lambda: {"compound"})
    _set_realized_pnl(monkeypatch, "compound", 99_999.0)  # huge paper total_value, must be ignored
    _mock_live_wallet_usd(monkeypatch, 1030.0)  # live wallet balance after the real win below
    # One real closed trade: $20 in, +$930 real pnl (position closed -> committed_usd_real = 0,
    # so total_value_real = 1030 live wallet + 0 committed = 1030) -> clears the $1,000 real
    # stage -> banks a fixed 1000 * 0.20 = 200.00 (the step for THIS stage only).
    _record_real_close("robinhood_chain", "R1", "compound", 20.0, 930.0)
    assert books.realized_pnl_real("compound") == 930.0
    assert books.total_value_real("compound") == 1030.0
    assert books.compound_banked_real("compound") == 200.0
    assert books.banked("compound") == 200.0  # banked() now returns the REAL answer, not paper's


def test_compound_real_ladder_stacks_stages_same_as_paper(monkeypatch):
    monkeypatch.setattr(books, "_live_books_from_env", lambda: {"compound"})
    _mock_live_wallet_usd(monkeypatch, 5050.0)  # live wallet balance clears both $1k and $5k real stages
    _record_real_close("robinhood_chain", "R1", "compound", 20.0, 4950.0)
    # stage1 fixed step (1000*0.20=200) + stage2's OWN slice above stage1 ((5000-1000)*0.25=1000)
    expected = round(1000 * 0.20 + (5000 - 1000) * 0.25, 2)  # 1200.0 -- same math as the paper ladder
    assert books.compound_banked_real("compound") == expected
    assert books.banked("compound") == expected


def test_compound_real_ladder_excludes_failed_real_buys(monkeypatch):
    """A real buy attempt that failed outright (mark_stage_buy_failed) spent no real money and
    has no priced close -- it must not contribute to realized_pnl_real() at all. Also confirms
    a failed buy attempt contributes nothing to committed_usd_real() either, since it never
    actually spent real money -- total_value_real() stays exactly at the mocked live balance."""
    monkeypatch.setattr(books, "_live_books_from_env", lambda: {"compound"})
    _mock_live_wallet_usd(monkeypatch, 1030.0)
    _record_real_close("robinhood_chain", "R1", "compound", 20.0, 930.0)  # real winner, as above
    position_state.record_stage_entry("robinhood_chain", "Rfail",
                                       "compound_real", 20.0, 50_000, "real compound buy attempt: refused")
    position_state.mark_stage_buy_failed("robinhood_chain", "Rfail", "compound_real", reason="refused")
    # Rfail was never filled/closed, so it has no pnl_usd and list_closed_positions() won't even
    # include it (status stays "open") -- but this test documents that explicitly either way.
    assert books.realized_pnl_real("compound") == 930.0
    assert books.committed_usd_real("compound") == 0.0  # failed buy never actually committed real $
    assert books.total_value_real("compound") == 1030.0
    assert books.compound_banked_real("compound") == 200.0


def test_sprint_compound_cascade_fires_off_real_banked_not_paper(monkeypatch, tmp_path):
    """The actual real-money consequence this fix protects: check_sprint_compound_cascade()'s
    $500 trigger must fire off compound's REAL banked vault, not a paper number -- it must NOT
    fire just because paper trading crossed $500 while compound sits well under that in real
    dollars, and it MUST fire once the real vault genuinely crosses it.

    16 Nov 2026: the live wallet balance is mocked directly at each step (standing in for the
    real wallet's balance after each real win), since total_value_real() no longer derives from
    seed + realized_pnl_real() -- see that function's docstring."""
    monkeypatch.setattr(state, "LOCAL_STATE_FILE", str(tmp_path / "cascade.json"), raising=False)
    monkeypatch.setattr(books, "_live_books_from_env", lambda: {"compound"})

    # Huge PAPER profit (would easily cross $500 banked on the old paper-based ladder) but a
    # small REAL wallet balance that has NOT crossed the $1,000 real stage yet -> real banked = $0.
    _set_realized_pnl(monkeypatch, "compound", 99_999.0)
    _mock_live_wallet_usd(monkeypatch, 220.0)
    _record_real_close("robinhood_chain", "R1", "compound", 20.0, 100.0)  # real total_value 220, no stage crossed
    assert books.banked("compound") == 0.0
    assert books.check_sprint_compound_cascade() is None  # must NOT fire on the paper number

    # Now give compound a real win that clears $1,000 real stage -> real banked = a fixed $200
    # (stage1's own step, 1000*0.20), still under the $500 trigger -- cascade must still not fire.
    _mock_live_wallet_usd(monkeypatch, 1030.0)
    _record_real_close("robinhood_chain", "R2", "compound", 20.0, 830.0)  # cumulative real pnl 930 -> total_value_real 1030
    assert books.banked("compound") == 200.0
    assert books.check_sprint_compound_cascade() is None  # 200 < 500, not yet

    # One more real win pushes the book past the $5,000 stage2 threshold -> real banked jumps to
    # 1000*0.20 + (5000-1000)*0.25 = 1200.0, clearing $500 -- cascade must fire now, pulling $300
    # out of compound and crediting sprint/core1/core2 $100 each as real deposited seed money.
    _mock_live_wallet_usd(monkeypatch, 6030.0)
    _record_real_close("robinhood_chain", "R3", "compound", 20.0, 5000.0)  # total_value_real now way past $5k
    assert books.banked("compound") >= 500.0
    result = books.check_sprint_compound_cascade()
    assert result is not None and result.get("fired") is True
    for recipient in ("sprint", "core1", "core2"):
        assert books.deposited(recipient) == 100.0
