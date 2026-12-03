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

threading.Thread(target=dump_after, args=(8,), daemon=True).start()

import state
import scheduler
state.LOCAL_STATE_FILE = "/tmp/dbg_madeonsol_state.json"
scheduler.CONFIG.upstash_redis_rest_url = None
scheduler.CONFIG.upstash_redis_rest_token = None
scheduler.IS_GITHUB_ACTIONS = True
called = []
scheduler._run_layer1_cycle = lambda *a, **k: called.append(1) or (0, 0)
scheduler.fetch_boost_board = lambda: {"ok": False}
print("calling run_poll_fast()...", flush=True)
scheduler.run_poll_fast()
print("DONE, called:", called)
