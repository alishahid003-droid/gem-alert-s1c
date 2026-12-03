"""Run this on the Windows machine (python check_compound_live.py) to see
whether GR00T2's compound entry actually attempted/succeeded a real buy,
and what the real-balance sizing produced if it did."""
import sys
sys.path.insert(0, ".")
import state

book = state.get_value("paper_open_positions") or {}
closed = state.get_value("paper_closed_positions") or []

found = False
for pid, pos in book.items():
    if pos.get("module") == "compound":
        found = True
        print("OPEN:", pid)
        print("  stake (paper):", pos.get("stake_usd") or pos.get("stake"))
        print("  live_attempted:", pos.get("live_attempted"))
        print("  live_ok:", pos.get("live_ok"))
        print("  live_reason:", pos.get("live_reason"))
        print("  live_tx:", pos.get("live_tx"))
        print("  live_amount_tokens:", pos.get("live_amount_tokens"))

for row in closed[-30:]:
    if row.get("module") == "compound":
        found = True
        print("CLOSED:", row.get("addr"))
        print("  live_attempted:", row.get("live_attempted"))
        print("  live_ok:", row.get("live_ok"))
        print("  live_reason:", row.get("live_reason"))
        print("  live_tx:", row.get("live_tx"))

if not found:
    print("No compound positions found in open or recent closed -- GR00T2 may have refused, "
          "or hasn't been written to this state file yet.")
