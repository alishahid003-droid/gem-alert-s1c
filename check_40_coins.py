import json, sys
sys.path.insert(0, '.')
from layers.layer14_revival import fetch_dexscreener_batch

with open('.gem_alert_state.json') as f:
    d = json.load(f)

rows = []
for chain in ['base', 'robinhood_chain']:
    keys = [k for k in d if k.startswith(f'exec_position:{chain}:')]
    for k in keys:
        token = k.split(':', 2)[2]
        for stage, s in d[k].get('stages', {}).items():
            rows.append({'chain': chain, 'token': token, 'entry_mcap': s.get('entry_mcap'), 'ts': s.get('ts')})

print(f"Total coins to check: {len(rows)}\n")

for chain in ['base', 'robinhood_chain']:
    chain_rows = [r for r in rows if r['chain'] == chain]
    addrs = [r['token'] for r in chain_rows]
    print(f"=== {chain} ({len(addrs)} coins) ===")
    try:
        results = fetch_dexscreener_batch(chain, addrs)
    except Exception as e:
        print(f"  fetch_dexscreener_batch ERROR: {e!r}")
        continue
    for r in chain_rows:
        pair = results.get(r['token'].lower()) or results.get(r['token'])
        entry_mcap = r['entry_mcap'] or 0
        if pair:
            now_fdv = pair.get('fdv') or pair.get('marketCap')
            liq_now = (pair.get('liquidity') or {}).get('usd')
            mult = (now_fdv / entry_mcap) if (now_fdv and entry_mcap) else None
            print(f"  {r['token'][:16]}  entry_mcap=${entry_mcap:,.0f}  now_fdv=${now_fdv or 0:,.0f}  "
                  f"mult={mult:.2f}x  liq_now=${liq_now or 0:,.0f}" if mult else
                  f"  {r['token'][:16]}  entry_mcap=${entry_mcap:,.0f}  now_fdv={now_fdv}  liq_now={liq_now}")
        else:
            print(f"  {r['token'][:16]}  entry_mcap=${entry_mcap:,.0f}  -> NO PAIR DATA (likely dead/delisted/unpriceable)")
    print()
