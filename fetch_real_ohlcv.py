#!/usr/bin/env python3
"""
Run this on your own machine (real network access), from inside the gem-alert-s1c_6 folder:

    python3 fetch_real_ohlcv.py

Pulls REAL intraday candle data (5-minute OHLCV) for each of the 50 real RHC/Base compound
signals from today, so Claude can see the REAL price path between entry and now instead of
guessing from a single before/after snapshot. Two real, free, no-signup sources tried in order
per token:
  1) DexScreener's own pair data again, to get the real POOL address (not just the token
     address) -- needed for GeckoTerminal's OHLCV endpoint below.
  2) GeckoTerminal's free public OHLCV endpoint (5-minute candles, up to 1000 per call --
     real public API, no key needed), using that real pool address.

Writes real_ohlcv_today.json with, for each token: the real candle list (ts, open, high,
low, close, volume) covering from entry to now, or an explicit "no_candles" reason if
GeckoTerminal doesn't have this pool indexed yet (common for brand-new RHC pools).

Send the resulting real_ohlcv_today.json file back in the chat once it finishes
(will take a few minutes -- 50 tokens x 2 real network calls each, rate-limited politely).
"""
import json
import time
import urllib.request

with open("real_token_prices_today.json") as f:
    SIGNALS = json.load(f)

DEXSCREENER_CHAIN_SLUG = {"robinhood_chain": "robinhood", "base": "base"}
# GeckoTerminal network slugs -- base is well known; robinhood chain's GeckoTerminal slug is
# unconfirmed (brand-new chain), so this script tries the most likely candidates and reports
# which one (if any) actually returns real pools, rather than assuming one.
GECKOTERMINAL_NETWORK_CANDIDATES = {
    "base": ["base"],
    "robinhood_chain": ["robinhood-chain", "robinhood", "robinhoodchain"],
}


def fetch_json(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8")), None
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def get_pool_address(chain, token):
    slug = DEXSCREENER_CHAIN_SLUG.get(chain)
    data, err = fetch_json(f"https://api.dexscreener.com/token-pairs/v1/{slug}/{token}")
    if err or not isinstance(data, list) or not data:
        return None, err or "no pairs"
    best = max(data, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)
    return best.get("pairAddress"), None


def try_geckoterminal_ohlcv(chain, pool_address):
    candidates = GECKOTERMINAL_NETWORK_CANDIDATES.get(chain, [])
    for net in candidates:
        url = f"https://api.geckoterminal.com/api/v2/networks/{net}/pools/{pool_address}/ohlcv/minute?aggregate=5&limit=288"
        data, err = fetch_json(url, headers={"Accept": "application/json;version=20230302"})
        if err:
            continue
        try:
            candles = data["data"]["attributes"]["ohlcv_list"]
            if candles:
                return net, candles, None
        except Exception:
            continue
    return None, None, "no GeckoTerminal network slug returned real candles for this pool"


def main():
    results = []
    for i, sig in enumerate(SIGNALS):
        chain, token = sig["chain"], sig["token"]
        print(f"[{i+1}/{len(SIGNALS)}] {chain} {token[:12]}...", end=" ", flush=True)
        pool_addr, err = get_pool_address(chain, token)
        row = dict(sig)
        if not pool_addr:
            row["ohlcv_error"] = f"could not get pool address: {err}"
            print("NO POOL ADDR")
            results.append(row)
            time.sleep(0.3)
            continue

        row["pool_address"] = pool_addr
        net, candles, err = try_geckoterminal_ohlcv(chain, pool_addr)
        if candles:
            row["geckoterminal_network_slug_used"] = net
            # candles are [timestamp, open, high, low, close, volume], newest first per GT docs
            row["ohlcv_5min"] = candles
            print(f"OK ({len(candles)} candles via '{net}')")
        else:
            row["ohlcv_error"] = err
            print(f"NO CANDLES ({err})")
        results.append(row)
        time.sleep(0.5)

    with open("real_ohlcv_today.json", "w") as f:
        json.dump(results, f)
    ok_count = sum(1 for r in results if "ohlcv_5min" in r)
    print(f"\nDone. {ok_count}/{len(results)} tokens got real candle data.")
    print("Wrote real_ohlcv_today.json -- send this back to Claude.")


if __name__ == "__main__":
    main()
