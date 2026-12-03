import os
os.environ["GEM_ALERT_STATE_FILE"] = "/tmp/dbg_state.json"
import sys
sys.path.insert(0, ".")
import state
state.LOCAL_STATE_FILE = "/tmp/dbg_state.json"
from executor import paper_ledger

pos = paper_ledger.open_paper("solana", "MINT1", "early_core2", "early_core2", 100.0, 5000.0,
                              strategy="early", exit_profile="core2", now=1000.0)
print("initial cost_pct:", pos["cost_pct"], "remaining:", pos["remaining"])
paper_ledger.manage(lambda c, t: {"mcap_usd": 7500, "liquidity_usd": 9999}, now=1010, source_prefix="early_")
p = paper_ledger._open()["early_core2:solana:MINT1"]
print("remaining after tick:", p["remaining"], "rungs_fired:", p["rungs_fired"])
print("closed trades:", paper_ledger._closed_raw())
