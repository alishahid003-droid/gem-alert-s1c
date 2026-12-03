from dotenv import load_dotenv
load_dotenv()
import json
import state

index = state.get_value("exec_position_index") or []
for key in index:
    if "robinhood" in key:
        rec = state.get_value(key)
        print(key)
        print(json.dumps(rec, default=str)[:1200])
        print("---")

print()
print("=== all solana/bsc keys for reference (just the keys) ===")
for key in index:
    if "solana" in key or "bsc" in key:
        print(key)
