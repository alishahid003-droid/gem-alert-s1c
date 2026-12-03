"""Direct sanity check: calls books.can_open('compound') right now, with the
REAL fix (bf42236) loaded, and prints exactly what it computes -- real
equity, real committed, real free, vs the old paper numbers for comparison.
No live coin needed to trigger this."""
import sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import books

print("=== REAL (what the gate now uses for compound) ===")
real_eq = books.equity_real()
real_committed = books.committed_usd_real("compound")
real_free = books.free_equity_real("compound")
print("equity_real():", real_eq)
print("committed_usd_real('compound'):", real_committed)
print("free_equity_real('compound'):", real_free)

print()
print("=== OLD PAPER (for comparison only, not used by compound's gate anymore) ===")
print("equity('compound'):", books.equity("compound"))
print("committed_usd('compound'):", books.committed_usd("compound"))
print("free_equity('compound'):", books.free_equity("compound"))

print()
print("=== can_open('compound') result right now ===")
can, reason = books.can_open("compound")
print("can_open:", can)
print("reason:", reason)
