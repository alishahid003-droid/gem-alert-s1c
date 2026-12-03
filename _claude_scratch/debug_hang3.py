import time, threading, sys, traceback

def dump_after(seconds):
    time.sleep(seconds)
    with open("/tmp/stackdump.log", "w") as f:
        for th in threading.enumerate():
            f.write(f"--- thread {th.name} ---\n")
            frame = sys._current_frames().get(th.ident)
            if frame:
                traceback.print_stack(frame, file=f)
        f.flush()
    import os
    os._exit(1)

threading.Thread(target=dump_after, args=(6,), daemon=True).start()

print("before import", flush=True)
import dashboard
print("after import dashboard", flush=True)
import state
print("after import state", flush=True)
from layers import modules as mods
print("after import modules", flush=True)
from telegram_alert import Alert
print("after import telegram_alert", flush=True)
from executor import paper_ledger
print("after import paper_ledger -- ALL IMPORTS DONE", flush=True)
