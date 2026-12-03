"""Direct check: did the CSI compound entry (opened moments ago, post-fix)
actually attempt/succeed a real buy?"""
import sys
sys.path.insert(0, ".")
import state

book = state.get_value("paper_open_positions") or {}
found = False
for pid, pos in book.items():
    if pos.get("module") == "compound" and "CSI" in str(pos.get("tags", {}).get("name", "")):
        found = True
        print("Position:", pid)
        print("  stake (paper):", pos.get("usd"))
        print("  live_attempted:", pos.get("live_attempted"))
        print("  live_ok:", pos.get("live_ok"))
        print("  live_reason:", pos.get("live_reason"))
        print("  live_tx:", pos.get("live_tx"))
        print("  live_usd_amount:", pos.get("live_usd_amount"))
if not found:
    print("CSI compound position not found in open book -- may have closed already, or not opened as expected.")
    print("All currently open compound positions:")
    for pid, pos in book.items():
        if pos.get("module") == "compound":
            print(" -", pid, "| live_attempted:", pos.get("live_attempted"), "| live_ok:", pos.get("live_ok"))
