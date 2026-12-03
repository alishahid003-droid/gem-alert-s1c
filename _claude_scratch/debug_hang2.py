import sys, time, threading, traceback
sys.path.insert(0, ".")

def dump_after(seconds):
    time.sleep(seconds)
    print("=== STACK DUMP AFTER TIMEOUT ===", flush=True)
    for th in threading.enumerate():
        print(f"--- thread {th.name} ---")
        frame = sys._current_frames().get(th.ident)
        if frame:
            traceback.print_stack(frame)
    sys.exit(1)

threading.Thread(target=dump_after, args=(15,), daemon=True).start()

import pytest
sys.exit(pytest.main(["tests/test_modules.py", "-q", "-x"]))
