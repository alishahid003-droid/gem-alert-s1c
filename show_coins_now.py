import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
import requests

positions = [
    {"token": "0x1cf1300994ff480aec98c9a1df86ece36a98efd6", "tokens_held": 421029.62479900115},
    {"token": "0x2b415c7394ca27fa78c54b737b0583ab916ea1fb", "tokens_held": 187236.63524109064},
    {"token": "0xad9da45d868fd75b809616a1a863640d5bb7ef0e", "tokens_held": 100411.29467015753},
]

for p in positions:
    addr = p["token"]
    try:
        r = requests.get(f"https://api.dexscreener.com/latest/dex/tokens/{addr}", timeout=15)
        data = r.json()
        pairs = data.get("pairs") or []
        pairs.sort(key=lambda x: float((x.get("liquidity") or {}).get("usd") or 0), reverse=True)
        best = pairs[0] if pairs else {}
        name = best.get("baseToken", {}).get("name", "?")
        symbol = best.get("baseToken", {}).get("symbol", "?")
        url = best.get("url", "?")
        print(f"COIN: {symbol} ({name})")
        print(f"  Contract: {addr}")
        print(f"  Tokens you hold: {p['tokens_held']:,.2f}")
        print(f"  DexScreener chart/sell link: {url}")
        print()
    except Exception as e:
        print(f"  {addr}: lookup failed: {e}")
