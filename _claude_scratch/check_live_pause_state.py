import os
from dotenv import load_dotenv
load_dotenv()

print("LIVE_BOOKS:", repr(os.environ.get("LIVE_BOOKS")))
print("EXECUTION_ENABLED:", repr(os.environ.get("EXECUTION_ENABLED")))

import executor.books as books
print()
print("_live_books_from_env():", books._live_books_from_env())
for book_id in ("compound", "sprint", "core1", "core2"):
    ok, reason = books.can_open(book_id)
    print(f"{book_id}: can_open={ok}  reason={reason}")

print()
import executor.phase_target as phase_target
print("phase_target.is_paused():", phase_target.is_paused())
print("phase_target.status():", phase_target.status())

print()
print("banked(compound):", books.banked("compound"))
