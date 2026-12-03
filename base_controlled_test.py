"""
Controlled real-money test: one small buy + sell on Base, run against USDC_BASE (the
canonical, deepest-liquidity pair on Base -- already a known constant in swap_executor.py).

Ali, 15 Nov 2026: your Base wallet has $3, under the system's own $5 real-money floor
(get_real_wallet_usd() < 5.0 refuses sizing). This script does NOT touch that floor logic
at all -- can_open()/stake sizing in the live system are completely untouched and will
keep refusing real Base trades below $5, exactly as designed. This is a manual, one-off
test that calls execute_buy_base()/execute_sell() DIRECTLY with a fixed $1.50, bypassing
only the sizing step (not the buy/sell execution itself), purely to prove the buy/sell
wiring works on Base before you fund it past $5 -- same reasoning as the RHC test.

$1.50 is intentionally small given your $3 balance: it needs to survive gas both ways
(buy + sell) and still leave something to see. If gas eats most of it, that itself is
useful information -- tells us Base needs more than $3 to trade meaningfully at all,
which matters for deciding how much to fund it before going live there.

HOW TO RUN (on your own machine, in the repo folder -- not through the cloud session):
    cd C:\\Users\\razas\\Downloads\\gem-alert-s1c_6
    python base_controlled_test.py

Same flow as the RHC test: checks balance, checks price, asks you to confirm before the
buy, prints the full result, asks you to confirm before the sell, prints that result too.
If either step fails, it stops and does not guess -- report the output back.
"""
import sys
import time

from dotenv import load_dotenv
load_dotenv()

from executor import swap_executor as sw
from executor import position_state as ps

TEST_USD = 1.50
TOKEN = sw.USDC_BASE
CHAIN = "base"


def confirm(prompt: str) -> bool:
    ans = input(f"\n{prompt} [type 'yes' to continue, anything else to abort]: ").strip().lower()
    return ans == "yes"


def main():
    print("=" * 70)
    print("STEP 1: checking real Base wallet balance")
    print("=" * 70)
    bal = sw.get_real_wallet_usd(CHAIN)
    print(f"  Base real wallet balance (USD): {bal}")
    if bal is None or bal <= 0:
        print("  STOP: balance is missing or zero. Not safe to continue.")
        sys.exit(1)
    if bal < TEST_USD:
        print(f"  STOP: balance ${bal:.2f} is below the ${TEST_USD:.2f} this test wants to spend.")
        sys.exit(1)
    print(f"  (Note: this is below the system's own $5 live-trading floor -- that floor is")
    print(f"   NOT bypassed anywhere else; this script alone calls the buy/sell functions")
    print(f"   directly with a fixed ${TEST_USD:.2f} for test purposes only.)")

    print("\n" + "=" * 70)
    print("STEP 2: checking ETH/USD price on Base (confirms pricing actually works)")
    print("=" * 70)
    try:
        eth_price = sw._eth_price_usd()
    except Exception as e:
        print(f"  STOP: price lookup raised an exception: {e}")
        sys.exit(1)
    print(f"  ETH/USD price: {eth_price}")
    if eth_price is None or eth_price <= 0:
        print("  STOP: price lookup returned nothing usable. Not safe to continue.")
        sys.exit(1)

    print(f"\nAbout to spend ${TEST_USD:.2f} of your real ${bal:.2f} Base balance on USDC ({TOKEN}).")
    if not confirm("Proceed with the REAL buy?"):
        print("Aborted by user before spending anything. Nothing happened.")
        sys.exit(0)

    print("\n" + "=" * 70)
    print("STEP 3: executing REAL buy  (timing note: this prints as soon as the tx is")
    print("mined and confirmed on-chain -- not an artificial delay)")
    print("=" * 70)
    t0 = time.time()
    buy_result = sw.execute_buy_base(TOKEN, TEST_USD)
    elapsed = time.time() - t0
    print(f"  wall-clock time for buy (submit -> confirmed): {elapsed:.1f}s")
    print(f"  ok:                  {buy_result.ok}")
    print(f"  reason:              {buy_result.reason}")
    print(f"  tx_signature:        {buy_result.tx_signature}")
    print(f"  filled_usd:          {buy_result.filled_usd}")
    print(f"  filled_amount_tokens:{buy_result.filled_amount_tokens}")

    if not buy_result.ok:
        print("\n  BUY FAILED. Stopping here -- nothing to sell. Report this output back.")
        sys.exit(1)

    if not buy_result.filled_amount_tokens or buy_result.filled_amount_tokens <= 0:
        print("\n  Buy reported ok=True but filled_amount_tokens is missing/zero -- this is")
        print("  itself a bug worth reporting (a real tx went through but we can't size the")
        print("  sell). STOP here and report this exact output; do not guess a sell amount.")
        sys.exit(1)

    print("\n  Recording this real buy into position_state (same as the live system would)...")
    ps.record_stage_entry(CHAIN, TOKEN, "manual_test_real", TEST_USD, None,
                           "manual controlled Base buy/sell test, 15 Nov 2026")
    ps.record_fill(CHAIN, TOKEN, buy_result.filled_amount_tokens, tx_signature=buy_result.tx_signature)
    print("  Recorded.")

    if not confirm(f"Proceed with the REAL sell of {buy_result.filled_amount_tokens} USDC back to ETH?"):
        print("Aborted before selling. You are now holding this USDC position for real --")
        print("it is recorded in position_state. Nothing further to do right now.")
        sys.exit(0)

    print("\n" + "=" * 70)
    print("STEP 4: executing REAL sell")
    print("=" * 70)
    t0 = time.time()
    sell_result = sw.execute_sell(CHAIN, TOKEN, buy_result.filled_amount_tokens,
                                   reason="manual controlled test, 15 Nov 2026")
    elapsed = time.time() - t0
    print(f"  wall-clock time for sell (submit -> confirmed): {elapsed:.1f}s")
    print(f"  ok:           {sell_result.ok}")
    print(f"  reason:       {sell_result.reason}")
    print(f"  tx_signature: {sell_result.tx_signature}")
    print(f"  filled_usd:   {sell_result.filled_usd}")

    if sell_result.ok:
        ps.close_position(CHAIN, TOKEN, "manual_test_sell", exit_usd=sell_result.filled_usd)
        print("\n  Position closed in position_state.")
        spent = TEST_USD
        got_back = sell_result.filled_usd or 0.0
        print(f"\nEND-TO-END TEST COMPLETE. Spent ${spent:.2f}, got back ${got_back:.2f} "
              f"(round-trip cost incl. gas+slippage: ${spent - got_back:.4f}).")
        print(f"Buy tx: {buy_result.tx_signature}  Sell tx: {sell_result.tx_signature}")
    else:
        print("\n  SELL FAILED. You are still holding this USDC position for real -- it stays")
        print("  open in position_state. Report this exact output back; do not retry blindly.")
        sys.exit(1)


if __name__ == "__main__":
    main()
