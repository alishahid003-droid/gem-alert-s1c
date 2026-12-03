import sys, json, time
sys.path.insert(0, ".")
import state

index = state.get_value("exec_position_index") or []
records = state.get_values(index)
all_real = list(records.values())
stage1 = [p for p in all_real if list(p.get("stages", {}).keys()) == ["stage1"]]
not_never = [p for p in stage1 if not p.get("never_bought")]
print("stage1 actually-bought count:", len(not_never))
for p in not_never:
    print(json.dumps(p, default=str, indent=2)[:1500])

print()
print("=== now let's see WHY so many refusals: what's the real wallet balance pattern over time ===")
refusal_amounts = []
for p in all_real:
    stage = list(p.get("stages", {}).values())
    if stage and "fail_reason" in stage[0]:
        fr = stage[0]["fail_reason"]
        if "wallet is $" in fr:
            try:
                bal = float(fr.split("wallet is $")[1].split(",")[0])
                refusal_amounts.append((p.get("opened_ts"), p.get("chain"), bal))
            except Exception:
                pass
refusal_amounts.sort()
for ts, chain, bal in refusal_amounts:
    print(f"  {time.strftime('%m-%d %H:%M', time.gmtime(ts))} {chain}: ${bal}")
