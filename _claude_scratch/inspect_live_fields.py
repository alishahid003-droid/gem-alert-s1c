from dotenv import load_dotenv
load_dotenv()
import json
import executor.paper_ledger as pl
import state

data = state.get_value(pl.OPEN_KEY) or {}
print("=== compound positions: live_attempted / live_ok / live_tx / live_amount_tokens ===")
for k, v in data.items():
    if v.get("module") == "compound":
        print(k)
        for f in ("live_attempted", "live_ok", "live_reason", "live_tx", "live_usd_amount", "live_amount_tokens", "chain"):
            if f in v:
                print(f"   {f} = {v[f]}")
        print("---")
