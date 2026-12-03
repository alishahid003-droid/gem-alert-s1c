import sys
sys.path.insert(0, ".")
import state

closed = state.get_value("paper_closed_positions") or []
print("total closed positions on file:", len(closed))
compound_closed = [r for r in closed if r.get("module") == "compound"]
print("compound closed positions:", len(compound_closed))
for r in compound_closed[-5:]:
    print("---")
    print("addr:", r.get("addr"))
    print("tags name:", (r.get("tags") or {}).get("name"))
    print("closed_reason:", r.get("closed_reason") or r.get("exit_reason"))
    print("live_attempted:", r.get("live_attempted"))
    print("live_ok:", r.get("live_ok"))
    print("live_reason:", r.get("live_reason"))

open_book = state.get_value("paper_open_positions") or {}
print()
print("total OPEN positions right now (all modules):", len(open_book))
for pid, pos in open_book.items():
    print(" -", pid, "| module:", pos.get("module"))
