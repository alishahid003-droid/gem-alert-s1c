from dotenv import load_dotenv
load_dotenv()
import json
import state

s = state.get_value("exec_position_index") or []
print("type:", type(s))
if isinstance(s, dict):
    print("top-level keys (first 20):", list(s.keys())[:20])
    # print one sample entry
    for k in list(s.keys())[:3]:
        print(f"--- key={k} ---")
        print(json.dumps(s[k], default=str)[:800])
elif isinstance(s, list):
    print("first entry:")
    print(json.dumps(s[0], default=str)[:800] if s else "empty")
