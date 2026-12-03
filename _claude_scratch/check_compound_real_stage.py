from dotenv import load_dotenv
load_dotenv()
import json
import state

index = state.get_value("exec_position_index") or []
for key in index:
    rec = state.get_value(key)
    if not rec:
        continue
    stages = rec.get("stages") or {}
    if "compound_real" in stages:
        print(key, "status=", rec.get("status"), "stage_keys=", list(stages.keys()))
