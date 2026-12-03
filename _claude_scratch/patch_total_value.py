path = "executor/books.py"
with open(path) as f:
    src = f.read()

old = '''def total_value(book_id: str) -> float:
    """Everything the book has made: seed + realized paper P&L (trading balance + banked vault)."""
    return max(0.0, round(cfg(book_id)["seed"] + realized_pnl(book_id), 2))'''

new = '''def total_value(book_id: str) -> float:
    """Everything the book has made: seed + realized P&L (trading balance + banked vault).

    15 Nov 2026 (Ali, "fix everything... cascade... every single thing which is needed"):
    compound switches to REAL realized P&L (total_value_real()) once it's live-armed for a
    real chain -- same live gate banked()/compound_banked() already switched on. Without this,
    banked() alone switching to the real ladder left total_value() (and therefore equity() =
    total_value() - banked(), which is what the milestone/phase-cashout ladder and
    _combined_equity_for_milestones() actually trade off of) still reading paper P&L -- a
    mismatched pair that's as broken as either one being paper-only alone. Both now move
    together: paper-only compound is entirely paper (unaffected), live compound is entirely
    real (seed + realized_pnl_real()), with no call site able to see a half-paper/half-real
    number for compound again."""
    if book_id == "compound" and SC_CASCADE_FUNDER in _live_books_from_env():
        return total_value_real(book_id)
    return max(0.0, round(cfg(book_id)["seed"] + realized_pnl(book_id), 2))'''

assert old in src, "total_value anchor not found"
src = src.replace(old, new, 1)
with open(path, "w") as f:
    f.write(src)
print("patched total_value() to route real for live compound")
