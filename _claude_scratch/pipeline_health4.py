import sys, json, time
sys.path.insert(0, ".")
import state

index = state.get_value("exec_position_index") or []
records = state.get_values(index)
all_real = list(records.values())

compound_real = [p for p in all_real if list(p.get("stages", {}).keys()) == ["compound_real"]]
never_bought = [p for p in compound_real if p.get("never_bought")]
actually_bought = [p for p in compound_real if not p.get("never_bought")]

print(f"compound_real total: {len(compound_real)}")
print(f"  never_bought (refused before spending): {len(never_bought)}")
print(f"  actually executed (real money moved): {len(actually_bought)}")
print()
for p in never_bought:
    stage = p.get("stages", {}).get("compound_real", {})
    print(f"  [{p.get('chain')}] {time.strftime('%m-%d %H:%M',time.gmtime(p.get('opened_ts',0)))} -- {stage.get('fail_reason')}")

print()
print("=== actually bought (real trades) ===")
for p in actually_bought:
    print(json.dumps({k: p.get(k) for k in ("chain","token","status","closed_ts","close_reason","pnl_usd","exit_usd","total_usd")}, default=str))

print()
print("=== stage1 sample check (is it also never_bought?) ===")
stage1 = [p for p in all_real if list(p.get("stages", {}).keys()) == ["stage1"]]
s1_never = [p for p in stage1 if p.get("never_bought")]
print(f"stage1 total={len(stage1)} never_bought={len(s1_never)}")
for p in stage1[:3]:
    print(json.dumps({k: p.get(k) for k in ("chain","status","close_reason","pnl_usd","never_bought","total_usd")}, default=str))
