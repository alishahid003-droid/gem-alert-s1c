"""One-off manual check (14 Nov 2026, 10:48 AM PKT): Ali reports the real trading
wallet (MetaMask shows $30.97, "A7-Sniper-BSC") dropped from the ~$120 confirmed
last night to ~$31 now -- a ~74% drop. Pulls REAL current on-chain balance per
chain (RHC + Base) plus checks real open/closed compound positions for what
actually happened. Run directly on the Windows machine:
python check_wallet_drop.py
"""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as swap
from executor import paper_ledger

print("=== REAL WALLET BALANCE (on-chain, right now) ===")
rhc_usd = swap.get_real_wallet_usd("robinhood_chain")
base_usd = swap.get_real_wallet_usd("base")
total_usd = swap.get_total_real_wallet_usd()
print(f"RHC:   ${rhc_usd}")
print(f"Base:  ${base_usd}")
print(f"TOTAL: ${total_usd}")

print("\n=== OPEN COMPOUND POSITIONS WITH REAL BUYS ===")
open_positions = paper_ledger._open()
real_open = [p for p in open_positions.values() if p.get("live_ok") is True]
total_committed_real = 0.0
for p in real_open:
    amt = float(p.get("live_usd_amount") or 0)
    remaining = float(p.get("remaining", 1.0))
    committed = amt * remaining
    total_committed_real += committed
    print(f"  {p.get('symbol', p.get('token_address', '?'))}: live_usd_amount=${amt:.2f}, "
          f"remaining={remaining:.2f}, still-committed=${committed:.2f}, "
          f"chain={p.get('chain')}, live_tx={p.get('live_tx')}")
print(f"Total real $ still committed in OPEN positions: ${total_committed_real:.2f}")

print("\n=== CLOSED POSITIONS WITH REAL BUYS (realized P&L) ===")
try:
    closed_positions = paper_ledger._closed()
except AttributeError:
    closed_positions = {}
real_closed = [p for p in closed_positions.values() if p.get("live_ok") is True] if closed_positions else []
for p in real_closed:
    amt = float(p.get("live_usd_amount") or 0)
    pnl_pct = p.get("pnl_pct") or p.get("pct_change")
    print(f"  {p.get('symbol', p.get('token_address', '?'))}: live_usd_amount=${amt:.2f}, "
          f"pnl_pct={pnl_pct}, chain={p.get('chain')}, live_tx={p.get('live_tx')}")

print("\n=== ALL real-attempted buys (live_attempted=True), any outcome ===")
all_positions = list(open_positions.values())
try:
    all_positions += list(closed_positions.values())
except Exception:
    pass
attempted = [p for p in all_positions if p.get("live_attempted") is True]
print(f"Total positions with a real buy attempt: {len(attempted)}")
ok_count = sum(1 for p in attempted if p.get("live_ok") is True)
fail_count = sum(1 for p in attempted if p.get("live_ok") is False)
print(f"  Successful real buys: {ok_count}")
print(f"  Failed real buys: {fail_count}")
total_spent = sum(float(p.get("live_usd_amount") or 0) for p in attempted if p.get("live_ok") is True)
print(f"  Total USD spent on SUCCESSFUL real buys (gross, before any sells): ${total_spent:.2f}")
