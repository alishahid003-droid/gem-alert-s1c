"""
2 Dec 2026 -- Ali: "then what to do... we can't just give up on this."
OFFLINE, READ-ONLY, APPEND-ONLY. Does not open, close, modify, or touch any live
position, book, or state file. Safe to run standalone or on a schedule (e.g. every
15 min via Task Scheduler) alongside the live system without any interaction with it.

PURPOSE
-------
check_nopop_aftermath.py (run 2 Dec 2026) proved: 22% of historical no-pop losses
eventually pop to >=1.5x, but mostly 8+ DAYS after we exited -- confirming this is
NOT a timing-window bug, since pops on that timescale are incompatible with a
fast-turnover scalping strategy.

What we DON'T have yet is the FINE-GRAINED timing distribution for the near-term
window: of the no-pop exits, how many pop within 15/30/60/120 minutes of exit --
a window a tight re-entry rule COULD plausibly catch? The one-shot check only
looked at "current price now" for trades that, by the time they were checked, were
already hours-to-days old. This script instead starts watching a no-pop exit THE
MOMENT it happens and polls frequently for the first 2 hours, so we get the actual
timing curve, not just an endpoint.

MECHANISM
---------
1. Reads logs/shadow_compound_sim.jsonl for no-pop close events.
2. Maintains its own separate state file (logs/nopop_aftermath_watch_state.json)
   listing which no-pop exits are currently being watched and which have aged out.
3. For each watched coin, re-checks price via the bot's own
   layers.layer0_scoring.fetch_dexscreener_snapshot() (same function the live bot
   already trusts -- no new network surface, no new API key).
4. Logs every price check as an append-only line to
   logs/nopop_aftermath_timeline.jsonl -- never overwrites, never deletes.
5. A coin is watched for WATCH_WINDOW_MIN minutes after its no-pop exit, then
   dropped from active watching (its full timeline stays in the log).

This is a DATA COLLECTION script only. It makes no recommendation and changes no
filter. Once it accumulates a few days/weeks of real near-term timing data, THAT
data goes through the same train/test validation bar as everything else before any
change to the live system is even considered.

Run cadence: intended to be invoked every ~5-15 minutes by Windows Task Scheduler,
exactly like the existing shadow-sim / fast-watch cadence already in use. Each run
is idempotent -- safe to run as often as desired, it just skips coins already fully
aged out.
"""
import json
import os
import sys
import time

sys.path.insert(0, ".")

from layers.layer0_scoring import fetch_dexscreener_snapshot  # noqa: E402

STATE_FILE = "logs/nopop_aftermath_watch_state.json"
TIMELINE_FILE = "logs/nopop_aftermath_timeline.jsonl"
SHADOW_LOG = "logs/shadow_compound_sim.jsonl"

WATCH_WINDOW_MIN = 120          # stop watching a coin 2 hours after its no-pop exit
MIN_POLL_GAP_S = 240            # don't re-check the same coin more than once per ~4 min


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"watched": {}, "last_scanned_ts": 0}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_FILE)


def append_timeline(record):
    with open(TIMELINE_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def main():
    state = load_state()
    watched = state.get("watched", {})
    last_scanned_ts = state.get("last_scanned_ts", 0)
    now = time.time()

    # 1) Pick up any NEW no-pop closes since we last scanned the shadow log.
    new_last_scanned_ts = last_scanned_ts
    if os.path.exists(SHADOW_LOG):
        with open(SHADOW_LOG, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("event") != "close":
                    continue
                ts = d.get("ts") or 0
                if ts <= last_scanned_ts:
                    continue
                new_last_scanned_ts = max(new_last_scanned_ts, ts)
                if "no pop after" not in (d.get("reason") or ""):
                    continue
                chain = d.get("chain")
                addr = d.get("addr")
                entry_mcap = d.get("entry_mcap")
                if not chain or not addr or not entry_mcap:
                    continue
                key = f"{chain}:{addr}:{int(ts)}"
                if key not in watched:
                    watched[key] = {
                        "chain": chain,
                        "addr": addr,
                        "entry_mcap": entry_mcap,
                        "peak_mcap_at_exit": d.get("peak_mcap"),
                        "exit_ts": ts,
                        "last_poll_ts": 0,
                        "done": False,
                    }
                    print(f"[new] watching {chain} {addr[:12]}... exited at "
                          f"{time.strftime('%H:%M:%S', time.gmtime(ts))} UTC")
    state["last_scanned_ts"] = new_last_scanned_ts

    # 2) Poll every still-active watched coin (within window, not polled too recently).
    n_polled = 0
    for key, w in list(watched.items()):
        if w.get("done"):
            continue
        age_min = (now - w["exit_ts"]) / 60.0
        if age_min > WATCH_WINDOW_MIN:
            w["done"] = True
            continue
        if now - w.get("last_poll_ts", 0) < MIN_POLL_GAP_S:
            continue
        try:
            snap = fetch_dexscreener_snapshot(w["chain"], w["addr"])
        except Exception as e:
            snap = None
            append_timeline({
                "watch_key": key, "chain": w["chain"], "addr": w["addr"],
                "exit_ts": w["exit_ts"], "poll_ts": now, "age_min_since_exit": round(age_min, 2),
                "error": str(e),
            })
            w["last_poll_ts"] = now
            n_polled += 1
            continue
        cur_mcap = float(snap["mcap_usd"]) if snap and snap.get("mcap_usd") else None
        mult = (cur_mcap / w["entry_mcap"]) if (cur_mcap and w["entry_mcap"]) else None
        append_timeline({
            "watch_key": key, "chain": w["chain"], "addr": w["addr"],
            "exit_ts": w["exit_ts"], "poll_ts": now, "age_min_since_exit": round(age_min, 2),
            "entry_mcap": w["entry_mcap"], "peak_mcap_at_exit": w["peak_mcap_at_exit"],
            "current_mcap": cur_mcap, "mult_vs_entry": round(mult, 4) if mult is not None else None,
        })
        w["last_poll_ts"] = now
        n_polled += 1

    state["watched"] = watched
    save_state(state)

    n_active = sum(1 for w in watched.values() if not w.get("done"))
    n_done = sum(1 for w in watched.values() if w.get("done"))
    print(f"polled {n_polled} coins this run | active={n_active} aged_out={n_done} "
          f"total_tracked={len(watched)}")


if __name__ == "__main__":
    main()
