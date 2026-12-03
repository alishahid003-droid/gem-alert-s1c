import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor.config import EXECUTOR_CONFIG
from executor import swap_executor as sw
from eth_account import Account

pk = EXECUTOR_CONFIG.base_private_key
print("base_private_key set:", bool(pk))
if pk:
    try:
        addr = Account.from_key(pk).address
        print("address:", addr)
    except Exception as e:
        print("key parse failed:", e)
        addr = None
    if addr:
        bal_wei = sw._get_evm_native_balance("base", addr)
        print("balance_wei:", bal_wei)
        if bal_wei is not None:
            print("balance ETH:", bal_wei / 10**18)
        price = sw._eth_price_usd()
        print("eth_price_usd:", price)
