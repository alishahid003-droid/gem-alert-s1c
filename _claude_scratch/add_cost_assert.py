path = "tests/test_router_books.py"
with open(path) as f:
    src = f.read()
old = '''    assert books.open_count_real("compound", chain="robinhood_chain") == 3
    assert books.open_count("compound", chain="robinhood_chain") == 10          # paper count unchanged, for comparison

    can, reason = books.can_open("compound", chain="robinhood_chain")'''
new = '''    assert books.open_count_real("compound", chain="robinhood_chain") == 3
    assert books.open_count("compound", chain="robinhood_chain") == 10          # paper count unchanged, for comparison
    # Real committed cost must be the 3 real $5 fills ($15), not the failed 4th attempt's $5
    # and not any of the 10 paper entries' $20 stakes.
    assert books.committed_usd_real("compound") == 15.0

    can, reason = books.can_open("compound", chain="robinhood_chain")'''
assert old in src
src = src.replace(old, new, 1)
with open(path, "w") as f:
    f.write(src)
print("added committed_usd_real assertion")
