from dotenv import load_dotenv
load_dotenv()
import os
from executor import books, config as execcfg

print("LIVE_BOOKS raw:", repr(os.environ.get("LIVE_BOOKS")))
print("_live_books_from_env():", books._live_books_from_env())
print("EXECUTION_ENABLED:", execcfg.EXECUTOR_CONFIG.execution_enabled)
for ch in ("robinhood_chain", "base"):
    print(f"ready_for_chain({ch}):", execcfg.EXECUTOR_CONFIG.ready_for_chain(ch))
for b in ("compound", "sprint", "core1", "core2"):
    print(f"{b} is_live_armed:", books.is_live_armed(b))
