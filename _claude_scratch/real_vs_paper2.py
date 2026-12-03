import sys, json, time
sys.path.insert(0, ".")
import state

raw = state.get_value("position_state_v1") or state.get_value("positions_v1") or {}
print("checking likely state keys for positions...")
for key in ["position_state_v1", "positions_v1", "real_positions", "position_state"]:
    v = state.get_value(key)
    if v:
        print(key, "->", type(v), len(v) if hasattr(v, "__len__") else v)
