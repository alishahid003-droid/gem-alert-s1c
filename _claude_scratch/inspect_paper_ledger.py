from dotenv import load_dotenv
load_dotenv()
import inspect
import executor.paper_ledger as pl

print("=== module_open_count source ===")
print(inspect.getsource(pl.module_open_count))
