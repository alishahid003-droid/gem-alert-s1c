path = "tests/test_milestone_ladder.py"
with open(path) as f:
    src = f.read()

old = '''    # Phase 1 -> cashout (compound alone; cascade must fire first)
    _fire_cascade(now)
    _seed_closed_trade("compound", 3500.0, now, "p1")
    drain()
    # Phase 2 -> cashout ($15k trigger, compound+sprint)
    _seed_closed_trade("compound", 14000.0, now + 1, "p2")
    drain()
    # Phase 3 -> cashout ($12k trigger)
    _seed_closed_trade("compound", 12000.0, now + 2, "p3")
    drain()
    # Phase 4 -> cashout ($105k trigger)
    _seed_closed_trade("compound", 105000.0, now + 3, "p4")
    drain()
    # Phase 5 -> ladder only, push well past $1,000,000
    _seed_closed_trade("compound", 1_200_000.0, now + 4, "p5")
    drain()'''

new = '''    # Phase 1 -> cashout (compound alone; cascade must fire first). LIVE_BOOKS=compound is
    # armed inside _fire_cascade() -- from that point on, compound's total_value()/banked()/
    # equity() all read REAL position_state records, not paper's CLOSED_KEY rows (15 Nov 2026
    # fix), so every phase step below seeds a real closed trade, not a paper one.
    _fire_cascade(now)
    _seed_real_closed_trade("compound", 3500.0, 20.0, "p1")
    drain()
    # Phase 2 -> cashout ($15k trigger, compound+sprint)
    _seed_real_closed_trade("compound", 14000.0, 20.0, "p2")
    drain()
    # Phase 3 -> cashout ($12k trigger)
    _seed_real_closed_trade("compound", 12000.0, 20.0, "p3")
    drain()
    # Phase 4 -> cashout ($105k trigger)
    _seed_real_closed_trade("compound", 105000.0, 20.0, "p4")
    drain()
    # Phase 5 -> ladder only, push well past $1,000,000
    _seed_real_closed_trade("compound", 1_200_000.0, 20.0, "p5")
    drain()'''

assert old in src, "full phase walk anchor not found"
src = src.replace(old, new, 1)
with open(path, "w") as f:
    f.write(src)
print("patched full phase walk test")
