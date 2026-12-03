path = "tests/test_router_books.py"
with open(path) as f:
    src = f.read()

old_import = "import state\nfrom layers import router\nfrom executor import books, paper_ledger"
new_import = "import state\nfrom layers import router\nfrom executor import books, paper_ledger, position_state"
assert old_import in src, "import line not found"
src = src.replace(old_import, new_import, 1)

old_test = '''def test_compound_position_count_limit_uses_real_fills_not_paper_entries(monkeypatch):
    """14 Nov 2026 (Ali, explicit instruction -- "why would I even need paper trades when...
    it even blocks at times the max open count to my real trading"): compound's can_open()
    position-count LIMIT must count only confirmed real buys (live_ok=True) when compound is
    live-armed for a real chain, exactly mirroring the capital-side fix (committed_usd_real/
    equity_real) that already existed. Before this fix, open_count() counted every paper entry
    regardless of live_ok, so a book could show "N open positions" and refuse new real-eligible
    entries while the real wallet had plenty of room and only a handful of real fills.
    """
    monkeypatch.setattr(books, "_live_books_from_env", lambda: {"compound"})
    monkeypatch.setattr(books, "equity_real", lambda: 120.0)          # plenty of real wallet room
    monkeypatch.setattr(books, "max_open", lambda book_id, eq: 8)      # same cap as live deployment

    # 10 paper entries opened (matches the real incident: many signals pass the filter and
    # always get a paper record), but only 3 have a confirmed real buy (live_ok=True) --
    # the other 7 either never attempted a real buy, or attempted and were refused/failed.
    for i in range(10):
        pos = paper_ledger.open_paper("robinhood_chain", f"T{i}", "compound", "early_compound",
                                       20, 50_000, module="compound", strategy="early")
        assert pos is not None, "open_paper refused the test entry -- fixture setup bug, not the fix under test"
    # open_paper's returned dict is a copy of what's stored -- mutate the actually-persisted
    # book in place (same pattern as other tests in this file, e.g. _fill() + state.set_value
    # above) so live_ok/chain changes are visible to open_count_real()/can_open() afterward.
    book = paper_ledger._open()
    for i, p in enumerate(book.values()):
        p["chain"] = "robinhood_chain"
        p["live_ok"] = i < 3
        if i < 3:
            p["live_usd_amount"] = 5.0
    state.set_value(paper_ledger.OPEN_KEY, book)

    # Real count must be 3 (only the confirmed real fills), not 10 (every paper entry) --
    # well under the 8-slot cap, so a real-eligible entry must NOT be refused on count.
    assert books.open_count_real("compound", chain="robinhood_chain") == 3
    assert books.open_count("compound", chain="robinhood_chain") == 10          # paper count unchanged, for comparison

    can, reason = books.can_open("compound", chain="robinhood_chain")
    assert can is True, f"expected can_open to allow a new real-eligible entry, got refused: {reason}"'''

new_test = '''def test_compound_position_count_limit_uses_real_fills_not_paper_entries(monkeypatch):
    """14 Nov 2026 (Ali, explicit instruction -- "why would I even need paper trades when...
    it even blocks at times the max open count to my real trading"): compound's can_open()
    position-count LIMIT must count only confirmed real buys when compound is live-armed for
    a real chain, exactly mirroring the capital-side fix (committed_usd_real/equity_real) that
    already existed. Before this fix, open_count() counted every paper entry regardless of
    live_ok, so a book could show "N open positions" and refuse new real-eligible entries
    while the real wallet had plenty of room and only a handful of real fills.

    15 Nov 2026: rewritten to record against position_state directly instead of mutating a
    paper record's live_ok field. multichain_sniper.py's and entrypoint.py's real-money paths
    (Fix #2/#3) stopped creating a paper shell at all for real-eligible entries -- they write
    straight into position_state via record_stage_entry(..., f"{lane}_real", ...) -- so a test
    that only sets live_ok on a paper record no longer reflects how a real trade is actually
    recorded, and open_count_real()/committed_usd_real() were re-pointed at position_state to
    match (see their docstrings in books.py / position_state.py for the full incident).
    """
    monkeypatch.setattr(books, "_live_books_from_env", lambda: {"compound"})
    monkeypatch.setattr(books, "equity_real", lambda: 120.0)          # plenty of real wallet room
    monkeypatch.setattr(books, "max_open", lambda book_id, eq: 8)      # same cap as live deployment

    # 10 paper entries opened (matches the real incident: many signals pass the filter and
    # always get a paper record for unrelated reasons -- e.g. solana lanes on the same cycle),
    # none of which should count toward compound's REAL position limit at all.
    for i in range(10):
        pos = paper_ledger.open_paper("robinhood_chain", f"P{i}", "compound", "early_compound",
                                       20, 50_000, module="compound", strategy="early")
        assert pos is not None, "open_paper refused the test entry -- fixture setup bug, not the fix under test"

    # 3 REAL positions recorded the way multichain_sniper.py's act() actually records them:
    # record_stage_entry(chain, token, f"{lane}_real", usd_amount, mcap, reason) -- directly in
    # position_state, with zero paper record involved.
    for i in range(3):
        position_state.record_stage_entry("robinhood_chain", f"R{i}", "compound_real", 5.0,
                                           50_000, "real compound buy attempt: ok")
        position_state.record_fill("robinhood_chain", f"R{i}", 1000.0, tx_signature=f"0xtx{i}")
    # A 4th real attempt that FAILED must not count -- no real money left the wallet for it.
    position_state.record_stage_entry("robinhood_chain", "R-failed", "compound_real", 5.0,
                                       50_000, "real compound buy attempt: refused")
    position_state.mark_stage_buy_failed("robinhood_chain", "R-failed", "compound_real", reason="refused")

    # Real count must be 3 (only the confirmed real fills), not 10 (every paper entry) and
    # not 4 (the failed attempt excluded) -- well under the 8-slot cap, so a real-eligible
    # entry must NOT be refused on count.
    assert books.open_count_real("compound", chain="robinhood_chain") == 3
    assert books.open_count("compound", chain="robinhood_chain") == 10          # paper count unchanged, for comparison

    can, reason = books.can_open("compound", chain="robinhood_chain")
    assert can is True, f"expected can_open to allow a new real-eligible entry, got refused: {reason}"'''

assert old_test in src, "old test body not found"
src = src.replace(old_test, new_test, 1)

with open(path, "w") as f:
    f.write(src)
print("patched test_router_books.py")
