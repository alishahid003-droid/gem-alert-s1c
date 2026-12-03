import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import paper_ledger
from executor import swap_executor as swap

open_positions = paper_ledger._open()
real_open = [p for p in open_positions.values() if p.get("live_ok") is True]

print(f"Found {len(real_open)} real open positions\n")

for p in real_open:
    token_addr = p.get("token_address")
    chain = p.get("chain")
    tokens = float(p.get("live_amount_tokens") or 0)
    tx = p.get("live_tx")
    print(f"=== token={token_addr} chain={chain} tx={tx} ===")
    print(f"  tokens held: {tokens}")
    try:
        # try to get a current price for this token on its chain
        if chain == "robinhood_chain":
            price = swap._rhc_native_price_usd(token_addr)
        else:
            price = None
        print(f"  current price per token (native-denominated helper): {price}")
    except Exception as e:
        print(f"  price lookup failed: {e}")
    # Also print the raw dict for full context
    print(f"  full record keys: {list(p.keys())}")
    print()
