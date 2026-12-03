import time, threading, sys, traceback

def dump_after(seconds):
    time.sleep(seconds)
    with open("/tmp/stackdump2.log", "w") as f:
        for th in threading.enumerate():
            f.write(f"--- thread {th.name} ---\n")
            frame = sys._current_frames().get(th.ident)
            if frame:
                traceback.print_stack(frame, file=f)
        f.flush()
    import os
    os._exit(1)

threading.Thread(target=dump_after, args=(6,), daemon=True).start()

import dashboard
import time as _time

print("calling _module_cards...", flush=True)
now = _time.time()
feed = [
    {"module": "dev_list", "token_symbol": "AAA", "chain": "solana", "ago": "1m ago", "headline": "dev launched",
     "band": None, "links": {}, "ts": now, "tags": {}},
    {"module": "own", "token_symbol": "BBB", "chain": "solana", "ago": "2m ago", "headline": "score",
     "band": "A", "links": {}, "ts": now - 10, "tags": {"Dev holding": "low (2%)", "Deployer age": "old"}},
]
fs = [{"token_symbol": "CCC", "trader": "whale", "tier": "elite", "detail": "bought", "ts": now, "ago": "now", "chain": "solana"}]
fc = [{"display_name": "newguy", "balance_usd": 12000, "pnl_7d": 5, "pnl_30d": 9, "ts": now, "ago": "now"}]
cards = {c["id"]: c for c in dashboard._module_cards(feed, fs, fc, [])}
print("DONE:", list(cards.keys()), flush=True)
