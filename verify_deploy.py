"""Run on the Windows machine: confirms the running code actually has the
RHC buy-sizing fix (537f411) loaded, and shows the most recent compound
ENTRY lines from the live log with real timestamps, so we can tell apart
'no new attempt yet' from 'fix didn't load'."""
import subprocess
print("=== git log (should show 537f411 at HEAD) ===")
print(subprocess.run(["git", "log", "--oneline", "-3"], capture_output=True, text=True).stdout)

print("=== checking the fix is actually in the file on disk ===")
with open("executor/swap_executor.py", "r", encoding="utf-8") as f:
    src = f.read()
if "native_price = _rhc_native_price_usd(_RHC_NATIVE_PRICE_REFERENCE_TOKEN)" in src:
    print("FIX IS PRESENT in executor/swap_executor.py on disk.")
else:
    print("WARNING: fix text NOT found in executor/swap_executor.py on disk -- git pull may not have run, or file reverted.")

print()
print("=== last 10 lines of logs/local_runner.log mentioning compound or GR00T2 ===")
with open("logs/local_runner.log", "rb") as f:
    data = f.read()
text = data.decode("utf-8", errors="replace")
lines = [l for l in text.splitlines() if "compound" in l.lower() or "GR00T2" in l]
for l in lines[-10:]:
    print(l)

print()
print("=== very last 5 lines of the whole log (to see current time / activity) ===")
for l in text.splitlines()[-5:]:
    print(l)
