from dotenv import load_dotenv
load_dotenv()
import json
import state

index = state.get_value("exec_position_index") or []
for key in index:
    rec = state.get_value(key)
    if not rec:
        continue
    print(key)
    print(json.dumps(rec, default=str)[:700])
    print("---")
