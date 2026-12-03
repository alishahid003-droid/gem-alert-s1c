#!/usr/bin/env python3
"""
Run this on your own machine (real network access) from inside the
gem-alert-s1c_6 folder:

    python3 fetch_real_token_prices.py

It pulls REAL, current DexScreener data (current mcap, current price,
price-change % over h1/h6/h24, liquidity) for each of the 50 real
RHC/Base compound signals from today/yesterday (15 Nov 2026), using the
EXACT real opened_ts and entry_mcap values pulled directly from your
state file's exec_position_index -- no estimated/reconstructed numbers.

This is the real data Claude needs to simulate what the system would have
done at a funded $75 (RHC) / $40 (Base) starting balance -- it cannot be
fetched from Claude's own sandbox (its network is blocked from reaching
DexScreener directly), so this has to run from your machine.

After it finishes, send the resulting real_token_prices_today.json file
back in the chat.
"""
import json
import time
import urllib.request

SIGNALS = json.loads(r'''
[
  {
    "chain": "robinhood_chain",
    "token": "0xe849de1442ecb105a7baefb634c3aed7beae40fb",
    "ts": 1794689131.2616842,
    "entry_mcap": 42920.31644
  },
  {
    "chain": "robinhood_chain",
    "token": "0x86f2a555e543f876b2a96167ea78be3acda2d042",
    "ts": 1794698435.0573008,
    "entry_mcap": 41445.01721
  },
  {
    "chain": "robinhood_chain",
    "token": "0x82eee520a983cfc38ca60a7123fa135a39fdeaf9",
    "ts": 1794699017.302458,
    "entry_mcap": 33931.649
  },
  {
    "chain": "robinhood_chain",
    "token": "0xbe638d4597079743e89222d85460aed6c3ab44d3",
    "ts": 1794699593.1259172,
    "entry_mcap": 37742.81312
  },
  {
    "chain": "robinhood_chain",
    "token": "0x64d6301a4793922a5cc6a4cd428c28dd6c3ef682",
    "ts": 1794700286.5601614,
    "entry_mcap": 39792.2472
  },
  {
    "chain": "robinhood_chain",
    "token": "0x32e6aeb2b976963387061f0fcfb98eaad051208d",
    "ts": 1794700734.4209285,
    "entry_mcap": 32877.23922
  },
  {
    "chain": "robinhood_chain",
    "token": "0xd965f7d74e96688e786c21237b443c095e1d4af7",
    "ts": 1794704897.850094,
    "entry_mcap": 34651.01699
  },
  {
    "chain": "robinhood_chain",
    "token": "0xd82f0c63499248a8e703e65c176c2fe9656c236e",
    "ts": 1794706402.2831078,
    "entry_mcap": 42726.04435
  },
  {
    "chain": "robinhood_chain",
    "token": "0xe2ace2cf3e22b9a5d3c2e0eeef052bf36c4de1bd",
    "ts": 1794708913.2158263,
    "entry_mcap": 32992.7984
  },
  {
    "chain": "robinhood_chain",
    "token": "0xe033fe716c721c413de167622c8c582356470065",
    "ts": 1794709846.9751155,
    "entry_mcap": 40992.43753
  },
  {
    "chain": "robinhood_chain",
    "token": "0xd984d7ede4fcff0772ba90fc6bae3c5123ff1ff4",
    "ts": 1794710653.2550862,
    "entry_mcap": 36294.80799
  },
  {
    "chain": "robinhood_chain",
    "token": "0xac5ed30542e1184905bce90e6a568d7327985958",
    "ts": 1794711918.7690666,
    "entry_mcap": 39581.43433
  },
  {
    "chain": "robinhood_chain",
    "token": "0x3a4b7aa30358c596f0a591e144a831b37d34182f",
    "ts": 1794714510.7166007,
    "entry_mcap": 42482.20134
  },
  {
    "chain": "robinhood_chain",
    "token": "0xf8f408b5287cc8e03e7889b15cd02cc8a70d1ff4",
    "ts": 1794715079.7209768,
    "entry_mcap": 39100.71042
  },
  {
    "chain": "robinhood_chain",
    "token": "0x3c9abb2f1f4e532974e7cafca11415b0f1849e6e",
    "ts": 1794716274.420358,
    "entry_mcap": 39817.20628
  },
  {
    "chain": "robinhood_chain",
    "token": "0x97a020ae0ebfe0551d498a9e8c24cb0580564447",
    "ts": 1794716828.80034,
    "entry_mcap": 49168.54692
  },
  {
    "chain": "robinhood_chain",
    "token": "0xfc1b66d51de087036012eb82bbdbc4b874cc6ad4",
    "ts": 1794717788.861993,
    "entry_mcap": 43094.91068
  },
  {
    "chain": "robinhood_chain",
    "token": "0xd22f5dd2f142378ac33ed7d78d82ef1fd06016fd",
    "ts": 1794721300.6699605,
    "entry_mcap": 40603.02757
  },
  {
    "chain": "base",
    "token": "0xa6ca27b11b7aaf03eddb673b0987915339f3caf2",
    "ts": 1794722251.5926218,
    "entry_mcap": 41624.97544
  },
  {
    "chain": "robinhood_chain",
    "token": "0x421205882fe0ebb6d4a838e80326ed568ff8fc32",
    "ts": 1794723261.6360247,
    "entry_mcap": 40531.93121
  },
  {
    "chain": "robinhood_chain",
    "token": "0xab4c2be16a684451a0c11fc822a96afffca78888",
    "ts": 1794727386.0411854,
    "entry_mcap": 45543.57719
  },
  {
    "chain": "robinhood_chain",
    "token": "0xa9dcb3573a0365d5af0ef5bce89c79cde7c9bba3",
    "ts": 1794727974.9625618,
    "entry_mcap": 34382.85074
  },
  {
    "chain": "robinhood_chain",
    "token": "0x879db3bfd86d7d48821ec444ff14a9cc0ab437d2",
    "ts": 1794732847.9046316,
    "entry_mcap": 37046.25223
  },
  {
    "chain": "robinhood_chain",
    "token": "0xbb86fdf27e572d893ab0fb3c8506f5eec756d645",
    "ts": 1794733105.348824,
    "entry_mcap": 30064.67022
  },
  {
    "chain": "robinhood_chain",
    "token": "0x67752b5aa7e815245b9d665a43ccd2a0d8e68b0c",
    "ts": 1794733822.0184286,
    "entry_mcap": 32033.92265
  },
  {
    "chain": "robinhood_chain",
    "token": "0x246191a0e7aa2200503b688ee7a5689559762020",
    "ts": 1794734456.464876,
    "entry_mcap": 34405.3587
  },
  {
    "chain": "robinhood_chain",
    "token": "0x6889468a62fb0a8baec4eb3d0443369cc2549e78",
    "ts": 1794736591.602523,
    "entry_mcap": 40407.04454
  },
  {
    "chain": "robinhood_chain",
    "token": "0xd694e5bbe4880da27a7b7ded0222ae1c2d3a96e4",
    "ts": 1794737237.8273783,
    "entry_mcap": 32721.29688
  },
  {
    "chain": "robinhood_chain",
    "token": "0xda3091520f06e212fcf122126b22aeb29dc879c4",
    "ts": 1794740232.8188515,
    "entry_mcap": 48694.40427
  },
  {
    "chain": "robinhood_chain",
    "token": "0x3a216c2b90ad80e3dfe848335246ba39da2d1f46",
    "ts": 1794745116.7991831,
    "entry_mcap": 32646.91508
  },
  {
    "chain": "robinhood_chain",
    "token": "0xfe78508c5f2bcc78ee3d68581d83721c685a78b4",
    "ts": 1794746438.2443666,
    "entry_mcap": 32712.90256
  },
  {
    "chain": "robinhood_chain",
    "token": "0xfb81f3e4a65d4c17c1f2c41adf7c7dd5255c3d0f",
    "ts": 1794747774.0004325,
    "entry_mcap": 30650.37658
  },
  {
    "chain": "robinhood_chain",
    "token": "0x8fdb1c101f50ace8276e7cfb6758b314a4f9da83",
    "ts": 1794748670.1872177,
    "entry_mcap": 32218.78736
  },
  {
    "chain": "robinhood_chain",
    "token": "0x4a1f7682ad3ff93610ec7de9467b92b8eafee612",
    "ts": 1794749304.1285467,
    "entry_mcap": 40580.71186
  },
  {
    "chain": "robinhood_chain",
    "token": "0xb1574e9f807e743eb85974cefd6a47fc2fe44f2a",
    "ts": 1794751635.1976285,
    "entry_mcap": 44104.38129
  },
  {
    "chain": "robinhood_chain",
    "token": "0xd646b12dda3309ddea85cc313368cd1dd473b86d",
    "ts": 1794752666.1426723,
    "entry_mcap": 33434.44315
  },
  {
    "chain": "base",
    "token": "0x4012e7d7d363442c0a46fcb3fa9b44f2bf1a9f01",
    "ts": 1794754161.292214,
    "entry_mcap": 7479.023044
  },
  {
    "chain": "base",
    "token": "0xc987bac769173963560af2e52b11c4c398bd0311",
    "ts": 1794754848.0732741,
    "entry_mcap": 22684.22676
  },
  {
    "chain": "robinhood_chain",
    "token": "0x5e20b29d04fb2c5654914ba641eab1614364a2f8",
    "ts": 1794755021.1288548,
    "entry_mcap": 33363.44049
  },
  {
    "chain": "robinhood_chain",
    "token": "0xe72b64bbaec68f042388352a0d1a7c7362670d93",
    "ts": 1794755677.0620675,
    "entry_mcap": 42053.20673
  },
  {
    "chain": "robinhood_chain",
    "token": "0x674c9ef0adf5b1ccec4ff838ddf8391273a9901d",
    "ts": 1794755917.6328297,
    "entry_mcap": 35678.53428
  },
  {
    "chain": "robinhood_chain",
    "token": "0x3a7388a244110159db30cc6431d2227498995fcf",
    "ts": 1794756663.6276805,
    "entry_mcap": 36924.73308
  },
  {
    "chain": "robinhood_chain",
    "token": "0x1dd049c13e25a6b09f6f0c3b91df24fc410b05df",
    "ts": 1794757395.9819276,
    "entry_mcap": 34841.59356
  },
  {
    "chain": "robinhood_chain",
    "token": "0x3d501bffda5c30795c2b5b6ce9fc163ea733193b",
    "ts": 1794757973.572888,
    "entry_mcap": 33398.43822
  },
  {
    "chain": "base",
    "token": "0x18154509148bb069ba12860bf46f687325740ac4",
    "ts": 1794758583.91922,
    "entry_mcap": 25897.40222
  },
  {
    "chain": "base",
    "token": "0xb8542cb3c7e11d63dc553ca6cf71eec9c3a0c603",
    "ts": 1794760460.0222037,
    "entry_mcap": 24480.49983
  },
  {
    "chain": "base",
    "token": "0xa24f7d1727ab81b4f8a315cdc56312d2f96a9729",
    "ts": 1794761473.9242885,
    "entry_mcap": 35637.19006
  },
  {
    "chain": "robinhood_chain",
    "token": "0xbacb6bbdb291ce7fd283955ef5fb925c3d6146e2",
    "ts": 1794762455.3983328,
    "entry_mcap": 35119.2933
  },
  {
    "chain": "robinhood_chain",
    "token": "0xa53a41d3c653cd72cb0f440046396d47115e1f4e",
    "ts": 1794764347.6647227,
    "entry_mcap": 44637.82635
  },
  {
    "chain": "robinhood_chain",
    "token": "0xa8ceeeb747fcf136947c35c5de6187ee90d6bfed",
    "ts": 1794768460.5514705,
    "entry_mcap": 31136.51026
  }
]''')

DEXSCREENER_CHAIN_SLUG = {
    "robinhood_chain": "robinhood",
    "base": "base",
}


def fetch_pairs(slug, address):
    url = f"https://api.dexscreener.com/token-pairs/v1/{slug}/{address}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"__error__": f"{type(e).__name__}: {e}"}


def main():
    results = []
    for i, sig in enumerate(SIGNALS):
        slug = DEXSCREENER_CHAIN_SLUG.get(sig["chain"])
        print(f"[{i+1}/{len(SIGNALS)}] {sig['chain']} {sig['token'][:12]}...", end=" ", flush=True)
        data = fetch_pairs(slug, sig["token"])
        row = dict(sig)
        if isinstance(data, dict) and "__error__" in data:
            row["fetch_error"] = data["__error__"]
            print("FAILED:", data["__error__"])
        elif isinstance(data, list) and data:
            best = max(data, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)
            mcap = best.get("marketCap") if best.get("marketCap") is not None else best.get("fdv")
            row["current_mcap_usd"] = mcap
            row["current_price_usd"] = best.get("priceUsd")
            row["price_change"] = best.get("priceChange") or {}
            row["liquidity_usd"] = (best.get("liquidity") or {}).get("usd")
            row["volume_24h"] = (best.get("volume") or {}).get("h24")
            row["pair_created_at_ms"] = best.get("pairCreatedAt")
            row["dex_id"] = best.get("dexId")
            print(f"OK mcap={mcap}")
        else:
            row["fetch_error"] = "no pairs returned (token likely rugged/delisted/never indexed)"
            print("NO PAIRS (likely rugged or delisted)")
        results.append(row)
        time.sleep(0.3)  # be polite to the free API

    out_path = "real_token_prices_today.json"
    with open(out_path, "w") as f:
        json.dump(results, f, indent=2)
    print(f"\nDone. Wrote {len(results)} rows to {out_path}")
    print("Send this file back to Claude in the chat.")


if __name__ == "__main__":
    main()
