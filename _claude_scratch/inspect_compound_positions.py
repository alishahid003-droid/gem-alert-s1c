from dotenv import load_dotenv
load_dotenv()
import json
import state
import executor.position_state as position_state

# Find compound's open positions via position_state, the real source of truth for auto-sell
s = state.get_value("exec_position_index") or []
print("exec_position_index total entries:", len(s))
print()
print("=== raw entries, filtered to anything book=compound or stage mentioning compound ===")
compound_entries = [e for e in s if isinstance(e, dict) and "compound" in json.dumps(e).lower()]
print(f"{len(compound_entries)} entries mention 'compound'")
for e in compound_entries[:15]:
    print(json.dumps(e, default=str))
    print("---")
