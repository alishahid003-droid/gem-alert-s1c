from dotenv import load_dotenv
load_dotenv()
import inspect
import executor.paper_ledger as pl

print("=== _open source ===")
print(inspect.getsource(pl._open))
print()
print("=== _module_of source ===")
print(inspect.getsource(pl._module_of))
