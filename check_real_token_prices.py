import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
import requests

positions = [
    {"token": "0x1cf1300994ff480aec98c9a1df86ece36a98efd6", "tokens_held": 421029.62479900115, "paper_usd": 30.18},
    {"token": "0x2b415c7394ca27fa78c54b737b0583ab916ea1fb", "tokens_held": 187236.63524109064, "paper_usd": 24.89},
    {"token": "0xad9da45d868fd75b809616a1a863640d5bb7ef0e", "tokens_held": 100411.29467015753, "paper_usd": 24.89},
]

total_current_value = 0.0
for p in positions:
    addr = p["token"]
    print(f"=== {addr} ===")
    try:
        r = requests.get(f"https://api.dexscreener.com/latest/dex/tokens/{addr}", timeout=15)
        data = r.json()
        pairs = data.get("pairs") or []
        if not pairs:
            print("  NO PAIR DATA FOUND")
            continue
        # pick the pair with highest liquidity
        pairs.sort(key=lambda x: float((x.get("liquidity") or {}).get("usd") or 0), reverse=True)
        best = pairs[0]
        price_usd = float(best.get("priceUsd") or 0)
        liq = (best.get("liquidity") or {}).get("usd")
        mcap = best.get("marketCap") or best.get("fdv")
        current_value = p["tokens_held"] * price_usd
        total_current_value += current_value
        print(f"  price per token (USD, real DexScreener): {price_usd}")
        print(f"  pair liquidity USD: {liq}")
        print(f"  mcap/fdv: {mcap}")
        print(f"  tokens held: {p['tokens_held']}")
        print(f"  paper-intended entry $: {p['paper_usd']}")
        print(f"  REAL CURRENT VALUE of this holding: ${current_value:.2f}")
    except Exception as e:
        print(f"  lookup failed: {e}")
    print()

print(f"TOTAL real current value of all 3 open token positions: ${total_current_value:.2f}")
print(f"Plus liquid wallet balance: ~$30.89")
print(f"GRAND TOTAL (tokens + liquid): ~${total_current_value + 30.89:.2f}")
