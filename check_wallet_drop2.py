import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import paper_ledger

open_positions = paper_ledger._open()
print("=== FULL DETAIL ON THE 3 OPEN REAL POSITIONS ===")
for p in open_positions.values():
    if p.get("live_ok") is True:
        print("---")
        for k in ("symbol","token_address","chain","live_usd_amount","live_amount_tokens",
                  "live_amount_tokens_original","live_tx","live_reason","entry_price",
                  "current_price","remaining","stake","opened_at"):
            print(f"  {k}: {p.get(k)}")

print("\n=== CLOSED POSITIONS (raw type check) ===")
closed = paper_ledger._closed()
print(f"type: {type(closed)}, len: {len(closed)}")
closed_list = closed if isinstance(closed, list) else list(closed.values())
real_closed = [p for p in closed_list if p.get("live_ok") is True]
print(f"Real (live_ok=True) closed positions: {len(real_closed)}")
for p in real_closed:
    print("---")
    for k in ("symbol","token_address","chain","live_usd_amount","live_amount_tokens",
              "live_tx","pnl_pct","pct_change","closed_at"):
        print(f"  {k}: {p.get(k)}")

print("\n=== ALL real-attempted buys across open+closed ===")
all_pos = list(open_positions.values()) + closed_list
attempted = [p for p in all_pos if p.get("live_attempted") is True]
print(f"Total attempted: {len(attempted)}")
for p in attempted:
    print(f"  {p.get('symbol', p.get('token_address','?'))}: live_ok={p.get('live_ok')}, "
          f"live_usd_amount={p.get('live_usd_amount')}, live_tx={p.get('live_tx')}, "
          f"status={'OPEN' if p in open_positions.values() else 'CLOSED'}")
