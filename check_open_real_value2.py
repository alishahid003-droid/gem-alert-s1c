import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import paper_ledger
from executor import swap_executor as swap
from web3 import Web3

open_positions = paper_ledger._open()
real_open = [p for p in open_positions.values() if p.get("live_ok") is True]

print(f"Found {len(real_open)} real open positions\n")

for p in real_open:
    token_addr = p.get("token")
    chain = p.get("chain")
    tokens_held = float(p.get("live_amount_tokens") or 0)
    tx = p.get("live_tx")
    paper_usd_size = p.get("usd")
    entry_mcap = p.get("entry_mcap")
    peak_mcap = p.get("peak_mcap")
    liquidity_usd = p.get("liquidity_usd")
    print(f"=== token={token_addr} chain={chain} ===")
    print(f"  tx: {tx}")
    print(f"  tokens held (real, on-chain): {tokens_held}")
    print(f"  paper-side entry size (usd field): {paper_usd_size}")
    print(f"  entry_mcap: {entry_mcap}  peak_mcap: {peak_mcap}  liquidity_usd: {liquidity_usd}")
    try:
        checksum = Web3.to_checksum_address(token_addr) if token_addr else None
        price = swap._rhc_native_price_usd(checksum) if checksum else None
        print(f"  current price-per-token helper result: {price}")
        if price:
            est_value = tokens_held * price
            print(f"  ESTIMATED current value of real holding: ${est_value:.2f}")
    except Exception as e:
        print(f"  price lookup failed: {e}")
    print()

print("\n=== REAL CURRENT WALLET TOTAL (re-confirm) ===")
print(f"RHC:   ${swap.get_real_wallet_usd('robinhood_chain')}")
print(f"Base:  ${swap.get_real_wallet_usd('base')}")
print(f"TOTAL: ${swap.get_total_real_wallet_usd()}")
