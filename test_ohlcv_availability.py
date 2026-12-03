"""One-off test (20 Nov 2026, Ali's ask): does GeckoTerminal expose HISTORICAL OHLCV
candles for our specific real candidate pool addresses? If yes, we can backtest the
exit ladder against the 96 already-logged candidates' full price history (not just
entry mcap) without waiting for the forward-only shadow sim to accumulate new data.
Read-only test -- makes GET requests only, writes nothing to any real log or state."""
import json
from config import CONFIG
from utils.http import get_json
from multichain_sniper import resolve_rhc

_b = CONFIG.geckoterminal_base_url
print(f"base_url: {_b}")

slug = resolve_rhc()
print(f"robinhood_chain slug resolved: {slug}")

# Pull a few real candidate addresses straight from the real log
addrs = []
with open("logs/candidate_eval.jsonl") as f:
    for line in f:
        r = json.loads(line)
        if r.get("chain") == "robinhood_chain" and r.get("mcap") is not None:
            addrs.append(r["addr"])
        if len(addrs) >= 3:
            break

for addr in addrs:
    url = f"{_b}/networks/{slug}/pools/{addr}/ohlcv/minute?aggregate=5&limit=20"
    print(f"\n--- testing {addr} ---")
    try:
        r = get_json(url)
        if r.get("ok"):
            body = r.get("json") or {}
            candles = (((body.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or [])
            print(f"OK -- {len(candles)} candles returned")
            if candles:
                print("most recent candle:", candles[0])
                print("oldest candle:", candles[-1])
        else:
            print("NOT OK:", r)
    except Exception as exc:
        print("EXCEPTION:", repr(exc))
