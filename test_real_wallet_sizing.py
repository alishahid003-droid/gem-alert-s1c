"""One-off manual test: confirm get_real_wallet_usd()/get_total_real_wallet_usd()
(new 14 Nov 2026) read Ali's REAL on-chain balance on RHC and Base correctly,
and that bankroll_tier() sizing off that real number lands in a sane range.
Run directly on the Windows machine (python test_real_wallet_sizing.py) --
NOT through device_bash's sandbox (no real internet to the RPCs/DexScreener).
Safe to delete after running once.
"""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as swap
from executor import config as execcfg

rhc_usd = swap.get_real_wallet_usd("robinhood_chain")
base_usd = swap.get_real_wallet_usd("base")
total_usd = swap.get_total_real_wallet_usd()

print("real RHC wallet USD:", rhc_usd)
print("real Base wallet USD:", base_usd)
print("real TOTAL wallet USD (both chains):", total_usd)

for chain, usd in (("robinhood_chain", rhc_usd), ("base", base_usd)):
    if usd is not None:
        tier = execcfg.bankroll_tier(usd)
        real_stake = round(usd * tier["position_pct"], 2)
        print(f"{chain}: tier={tier['tier']} position_pct={tier['position_pct']} -> real_stake=${real_stake}")
