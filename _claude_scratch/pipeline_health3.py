import sys, json
sys.path.insert(0, ".")
import state

index = state.get_value("exec_position_index") or []
records = state.get_values(index)
all_real = list(records.values())

compound_real = [p for p in all_real if list(p.get("stages", {}).keys()) == ["compound_real"] and p.get("status") == "closed"]
print("compound_real closed sample (first 3 full records):")
for p in compound_real[:3]:
    print(json.dumps(p, default=str, indent=2)[:2000])
    print("=====")
