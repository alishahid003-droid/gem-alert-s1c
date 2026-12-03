from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as sw

bal = sw.get_real_wallet_usd("robinhood_chain")
print("RHC real wallet balance (USD):", bal)

price = sw._rhc_native_price_usd(sw._RHC_NATIVE_PRICE_REFERENCE_TOKEN)
print("HOOKR native price check:", price)
