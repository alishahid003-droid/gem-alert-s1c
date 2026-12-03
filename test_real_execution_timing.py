"""
2 Dec 2026 (Ali: "execution should be foolproof...fix your script so we can get it
tested") -- v2, FIXED.

WHY v1 FAILED: it used HOOKR, an old/established token. find_v4_pool() finds a pool
by scanning BLOCK RANGES BACKWARD from the chain tip looking for that pool's
Initialize event (5000-block chunks, up to 1,164 chunks worst case -- a deliberate,
sane bound, built so a token with literally no pool gives up instead of scanning
forever). For a brand-new launch (what the real sniper actually targets) this exits
on chunk 1 -- "zero extra latency" by the code's own design comment. For an OLD
token like HOOKR, the scan has to walk a long way back through real chain history,
each chunk a real network round trip -- that's what actually ate the minutes Ali
saw, not a hang or a bug. Every individual network call still had its own timeout
(DexScreener 20s, RPC 15s) -- it just took many of them in sequence.

THE FIX: use a genuinely FRESH candidate instead -- the real scanner's own most
recent robinhood_chain find (pulled from logs/candidate_eval.jsonl, same real data
source this session has used all along), so the pool-discovery scan behaves exactly
like it does for every real trade the live system makes: found on chunk 1, instant.

SAFETY ADDED (v1 didn't have this): before spending anything, this re-checks the
token's CURRENT live liquidity via fetch_dexscreener_snapshot() (read-only, same
function used throughout this session, zero new network surface) -- a memecoin
found by the scanner 10-60 minutes ago can rug or drain in that time, so this
refuses to spend real money on a pick that's gone bad since it was logged. If the
auto-picked candidate fails this live check, the script says so and stops rather
than spending anything -- it does NOT fall back to guessing a different token.

Run this directly on the Windows machine (`python test_real_execution_timing.py`),
not through device_bash's sandbox, which cannot reach the real network at all.
"""
import sys
import time
import json

sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from executor import swap_executor as swap  # noqa: E402
from layers.layer0_scoring import fetch_dexscreener_snapshot  # noqa: E402

BUY_USD = 2.0
MIN_LIVE_LIQUIDITY_USD = 5000.0   # refuse to test-buy into anything thinner than this, live, right now
MAX_CANDIDATE_AGE_MIN_TO_CONSIDER = 180  # only look at candidates the scanner saw in the last 3 hours


def pick_fresh_candidate():
    """Reads the real scanner's own candidate_eval.jsonl and returns the most
    recently-seen robinhood_chain candidate, so pool-discovery behaves like a
    real live trade (found on chunk 1) instead of HOOKR's slow backward scan."""
    now = time.time()
    best = None
    try:
        with open("logs/candidate_eval.jsonl", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if row.get("chain") != "robinhood_chain":
                    continue
                ts = row.get("ts")
                if not ts or (now - ts) / 60.0 > MAX_CANDIDATE_AGE_MIN_TO_CONSIDER:
                    continue
                if best is None or ts > best["ts"]:
                    best = row
    except FileNotFoundError:
        return None
    return best


print("=" * 70)
print("REAL EXECUTION TIMING TEST v2 -- robinhood_chain, tiny real amounts")
print("=" * 70)

candidate = pick_fresh_candidate()
if candidate is None:
    print(f"\nNo robinhood_chain candidate found in logs/candidate_eval.jsonl from the "
          f"last {MAX_CANDIDATE_AGE_MIN_TO_CONSIDER} minutes.")
    print("This means the real scanner hasn't found a fresh robinhood_chain coin recently "
          "enough to safely reuse here -- refusing to guess one. Wait for worker_fast_watch.py "
          "to log a new candidate, then re-run this script.")
    sys.exit(1)

ADDR = candidate["addr"]
scan_age_min = (time.time() - candidate["ts"]) / 60.0
print(f"\nUsing real scanner candidate: {ADDR}")
print(f"  seen by the scanner {scan_age_min:.1f} min ago, was {candidate.get('age_min')} min old "
      f"at that time, liq at scan time=${candidate.get('liq'):,.0f}" if candidate.get("liq") else "")

print(f"\nRe-checking CURRENT live liquidity before spending anything (could have changed "
      f"since the scan)...")
snap = fetch_dexscreener_snapshot("robinhood_chain", ADDR)
live_liq = (snap or {}).get("liquidity_usd")
if live_liq is None:
    print(f"  Could not get a live liquidity read right now -- refusing to test-buy blind.")
    sys.exit(1)
print(f"  current live liquidity: ${live_liq:,.0f}")
if live_liq < MIN_LIVE_LIQUIDITY_USD:
    print(f"  Below the ${MIN_LIVE_LIQUIDITY_USD:,.0f} safety floor for this test -- "
          f"refusing to spend real money on it. Re-run later for a fresh pick.")
    sys.exit(1)
print(f"  OK -- proceeding with real ${BUY_USD} buy.")

print(f"\n[1/2] Attempting real ${BUY_USD} buy...")
t0 = time.time()
buy_result = swap.execute_buy_robinhood_chain(ADDR, BUY_USD)
wall_clock_buy = time.time() - t0

print(f"  ok: {buy_result.ok}")
print(f"  reason: {buy_result.reason}")
print(f"  tx_signature: {buy_result.tx_signature}")
print(f"  filled_amount_tokens: {buy_result.filled_amount_tokens}")
print(f"  filled_usd: {buy_result.filled_usd}")
print(f"  REAL elapsed_seconds (submit->confirm, from inside swap_executor): {buy_result.elapsed_seconds}")
print(f"  wall-clock time this script measured around the whole call: {wall_clock_buy:.2f}s")

if not buy_result.ok or not buy_result.filled_amount_tokens:
    print("\nBuy failed or filled 0 tokens -- stopping here, nothing to sell.")
    print("This itself is real, useful information about right-now execution reliability.")
    sys.exit(1)

print(f"\nWaiting 5 seconds before selling...")
time.sleep(5)

print(f"\n[2/2] Attempting real sell of {buy_result.filled_amount_tokens} tokens "
      f"(first-ever sell of this token for this wallet -- the real worst-case "
      f"approval-timing scenario)...")
t0 = time.time()
sell_result = swap.execute_sell("robinhood_chain", ADDR, buy_result.filled_amount_tokens,
                                 "manual timing test -- not a real strategy exit")
wall_clock_sell = time.time() - t0

print(f"  ok: {sell_result.ok}")
print(f"  reason: {sell_result.reason}")
print(f"  tx_signature: {sell_result.tx_signature}")
print(f"  filled_usd: {sell_result.filled_usd}")
print(f"  REAL elapsed_seconds (submit->confirm, from inside swap_executor): {sell_result.elapsed_seconds}")
print(f"  wall-clock time this script measured around the whole call: {wall_clock_sell:.2f}s")

print("\n" + "=" * 70)
print("SUMMARY")
print("=" * 70)
print(f"Buy:  elapsed_seconds={buy_result.elapsed_seconds}  wall_clock={wall_clock_buy:.2f}s")
print(f"Sell: elapsed_seconds={sell_result.elapsed_seconds}  wall_clock={wall_clock_sell:.2f}s")
print()
print("If the sell's elapsed_seconds is meaningfully larger than the buy's (roughly")
print("2x or more), that real gap IS the approval-transaction cost Claude flagged --")
print("concrete evidence for whether pre-approving at buy-time is worth building.")
