path = "executor/books.py"
with open(path) as f:
    src = f.read()

old = '''def total_value(book_id: str) -> float:
    """Everything the book has made: seed + realized paper P&L (trading balance + banked vault)."""
    return max(0.0, round(cfg(book_id)["seed"] + realized_pnl(book_id), 2))'''

new = '''def total_value(book_id: str) -> float:
    """Everything the book has made: seed + realized paper P&L (trading balance + banked vault)."""
    return max(0.0, round(cfg(book_id)["seed"] + realized_pnl(book_id), 2))


def total_value_real(book_id: str, chain: str = None) -> float:
    """15 Nov 2026: REAL counterpart to total_value() -- seed + realized_pnl_real() instead of
    paper's realized_pnl(). Used by compound_banked_real() to walk COMPOUND_STAGES against the
    book's REAL total value, so the real banking ladder and the real cascade trigger move off
    real trading outcomes, not paper ones."""
    return max(0.0, round(cfg(book_id)["seed"] + realized_pnl_real(book_id, chain=chain), 2))'''

assert old in src, "total_value anchor not found"
src = src.replace(old, new, 1)

old2 = '''def _compound_total_value_raw(book_id: str) -> float:
    """compound's seed + realized P&L, WITHOUT subtracting any bank -- the undiscounted total this
    book has ever made, used only to figure out which stage line has been crossed."""
    c = cfg(book_id)
    return max(0.0, round(c["seed"] + realized_pnl(book_id), 2))


def compound_banked(book_id: str) -> float:
    """Staged version of banked() for compound: walks COMPOUND_STAGES in order, banking bank_pct of
    the total value AT THE MOMENT each threshold is first crossed (not continuously re-banking a
    percentage of ever-growing equity, which would double-bank). Stateless and idempotent: recomputed
    fresh from realized_pnl() every call, like the rest of this module -- no separate stage-tracking
    state to get out of sync. A book that has retraced below a threshold it once crossed keeps the
    bank from having crossed it (money already taken off the table stays off), since each stage bank
    amount is fixed at the threshold VALUE itself, not the book's current (possibly lower) value."""
    raw = _compound_total_value_raw(book_id)
    total_banked = 0.0
    for threshold, bank_pct in COMPOUND_STAGES:
        if raw >= threshold and bank_pct > 0:
            total_banked += threshold * bank_pct
    return round(total_banked, 2)


def banked(book_id: str) -> float:
    """Profit taken OUT of play (the vault).
    compound: staged escalating bank-out per COMPOUND_STAGES above (Ali, 31 Oct 2026).
    sprint/core1/core2/copy books: original mechanism -- once realized profit passes
    BANK_AFTER_MULT x seed (default 3x), bank_pct of the profit above that line is locked away.
    Both are stateless: derived from realized P&L, so neither ever gets out of sync."""
    if book_id == "compound":
        return compound_banked(book_id)
    c = cfg(book_id)
    line = float(os.environ.get("BANK_AFTER_MULT", "3")) * c["seed"]
    return round(max(0.0, (c.get("bank_pct") or 0.0) * (realized_pnl(book_id) - line)), 2)'''

new2 = '''def _compound_total_value_raw(book_id: str) -> float:
    """compound's seed + realized P&L, WITHOUT subtracting any bank -- the undiscounted total this
    book has ever made, used only to figure out which stage line has been crossed."""
    c = cfg(book_id)
    return max(0.0, round(c["seed"] + realized_pnl(book_id), 2))


def _compound_total_value_raw_real(book_id: str, chain: str = None) -> float:
    """15 Nov 2026: REAL counterpart to _compound_total_value_raw() -- the undiscounted REAL
    total compound has ever made (seed + realized_pnl_real()), used only by
    compound_banked_real() to figure out which COMPOUND_STAGES line has been crossed in real
    dollars."""
    c = cfg(book_id)
    return max(0.0, round(c["seed"] + realized_pnl_real(book_id, chain=chain), 2))


def compound_banked(book_id: str) -> float:
    """Staged version of banked() for compound: walks COMPOUND_STAGES in order, banking bank_pct of
    the total value AT THE MOMENT each threshold is first crossed (not continuously re-banking a
    percentage of ever-growing equity, which would double-bank). Stateless and idempotent: recomputed
    fresh from realized_pnl() every call, like the rest of this module -- no separate stage-tracking
    state to get out of sync. A book that has retraced below a threshold it once crossed keeps the
    bank from having crossed it (money already taken off the table stays off), since each stage bank
    amount is fixed at the threshold VALUE itself, not the book's current (possibly lower) value."""
    raw = _compound_total_value_raw(book_id)
    total_banked = 0.0
    for threshold, bank_pct in COMPOUND_STAGES:
        if raw >= threshold and bank_pct > 0:
            total_banked += threshold * bank_pct
    return round(total_banked, 2)


def compound_banked_real(book_id: str, chain: str = None) -> float:
    """15 Nov 2026 (Ali, "fix everything... cascade... every single thing which is needed"):
    REAL counterpart to compound_banked() -- walks the exact same COMPOUND_STAGES ladder
    ($1k@32.5%, $5k@37.5%, $10k@55%, $20k final) but against compound's REAL total value
    (_compound_total_value_raw_real()) instead of paper's. This is what check_sprint_compound_
    cascade() below must use once compound is live for real money: the $500 cascade trigger
    and the $1k/$5k/$10k banking stages all need to reflect the real wallet's real profit, not
    a paper number with no connection to it -- compound_banked() alone was the last paper-based
    link left in the real-money path after Fix #1/#2/#3 closed the sizing/count/entry gaps."""
    raw = _compound_total_value_raw_real(book_id, chain=chain)
    total_banked = 0.0
    for threshold, bank_pct in COMPOUND_STAGES:
        if raw >= threshold and bank_pct > 0:
            total_banked += threshold * bank_pct
    return round(total_banked, 2)


def banked(book_id: str) -> float:
    """Profit taken OUT of play (the vault).
    compound: staged escalating bank-out per COMPOUND_STAGES above (Ali, 31 Oct 2026). Uses the
    REAL ladder (compound_banked_real()) once compound is live-armed for a real chain (15 Nov
    2026) -- see compound_banked_real()'s docstring for why. Falls back to the paper ladder
    whenever compound isn't live yet, so paper-only testing is completely unaffected.
    sprint/core1/core2/copy books: original mechanism -- once realized profit passes
    BANK_AFTER_MULT x seed (default 3x), bank_pct of the profit above that line is locked away.
    Both are stateless: derived from realized P&L, so neither ever gets out of sync."""
    if book_id == "compound":
        if SC_CASCADE_FUNDER in _live_books_from_env():
            return compound_banked_real(book_id)
        return compound_banked(book_id)
    c = cfg(book_id)
    line = float(os.environ.get("BANK_AFTER_MULT", "3")) * c["seed"]
    return round(max(0.0, (c.get("bank_pct") or 0.0) * (realized_pnl(book_id) - line)), 2)'''

assert old2 in src, "compound_banked/banked anchor not found"
src = src.replace(old2, new2, 1)

with open(path, "w") as f:
    f.write(src)
print("patched books.py step 2 (total_value_real, compound_banked_real, banked() wiring)")
