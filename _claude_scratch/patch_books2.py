path = "executor/books.py"
with open(path) as f:
    src = f.read()

# 1. Add realized_pnl_real() right after realized_pnl()
old = '''def realized_pnl(book_id: str) -> float:
    """Paper P&L of the current cycle (cashed-out profit is subtracted: it left the book;
    deposited-in capital is added: it's new seed money, not trading profit, but it must still
    show up in total_value() the same way a reseed's seed does)."""
    gross = sum(float(r.get("pnl_usd") or 0.0) for r in _rows(book_id))
    return round(gross - withdrawn(book_id) + deposited(book_id) - bust_offset(book_id), 2)'''

new = '''def realized_pnl(book_id: str) -> float:
    """Paper P&L of the current cycle (cashed-out profit is subtracted: it left the book;
    deposited-in capital is added: it's new seed money, not trading profit, but it must still
    show up in total_value() the same way a reseed's seed does)."""
    gross = sum(float(r.get("pnl_usd") or 0.0) for r in _rows(book_id))
    return round(gross - withdrawn(book_id) + deposited(book_id) - bust_offset(book_id), 2)


def realized_pnl_real(book_id: str, chain: str = None) -> float:
    """15 Nov 2026 (Ali, "fix everything... cascade... every single thing which is needed"):
    REAL counterpart to realized_pnl() above -- gross real P&L from position_state (via
    position_state.module_realized_pnl_real(), the f"{module_id}_real" stage convention) instead
    of paper's pnl_usd rows. withdrawn()/deposited()/bust_offset() are intentionally reused
    UNCHANGED: cashouts/deposits (e.g. the sprint/core1/core2 cascade's $300 pull and $100 seeds)
    and busts are already real-dollar ledger entries with no paper/real split of their own -- a
    dollar pulled out of compound's real banked vault is the same real dollar whichever side of
    this split computed the gross P&L it came from."""
    from executor import position_state
    gross = position_state.module_realized_pnl_real(book_id, chain=chain)
    return round(gross - withdrawn(book_id) + deposited(book_id) - bust_offset(book_id), 2)'''

assert old in src, "realized_pnl anchor not found"
src = src.replace(old, new, 1)

with open(path, "w") as f:
    f.write(src)
print("patched books.py step 1 (realized_pnl_real)")
