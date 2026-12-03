import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as sw

try:
    bal = sw.get_real_wallet_usd("base")
    print("base real wallet USD:", bal)
except Exception as e:
    print("EXCEPTION:", repr(e))
