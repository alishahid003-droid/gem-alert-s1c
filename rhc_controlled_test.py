"""
Controlled real-money test: one small buy + sell on Robinhood Chain (RHC), run against
HOOKR (the same deep-liquidity, $889K+ reference token swap_executor.py already trusts
for pricing -- see _RHC_NATIVE_PRICE_REFERENCE_TOKEN in executor/swap_executor.py).

Ali, 15 Nov 2026: you asked to end-to-end test real buy/sell on RHC with the $7 sitting
in that wallet, before letting the live scanner pick its own token. This does exactly
that, manually, with full logging at every step, and nothing unattended -- it buys once,
waits for you to confirm before selling, and never risks more than ~$2 of the $7.

HOW TO RUN (on your own machine, in the repo folder -- do NOT run this through the cloud
session, its network can't reach the price APIs or the chain):
    cd C:\\Users\\razas\\Downloads\\gem-alert-s1c_6
    python rhc_controlled_test.py

It will:
  1. Print your real RHC wallet balance (must be >= $5, your floor).
  2. Print the HOOKR reference price check (confirms price lookup actually works).
  3. Ask you to type "yes" before spending anything real.
  4. Execute ONE real buy of $2.00 worth of HOOKR.
  5. Print the full ExecutionResult: ok/fail, tx signature, filled tokens.
  6. If the buy succeeded, record it into position_state (so the dashboard and
     exit_rules see it like any other real position) and ask you to type "yes" again
     before selling it back.
  7. Execute the real sell, print the full result, and close the position_state record.

If step 1 shows anything but a number >= $5, or step 2 fails, STOP -- do not continue,
and tell me what it printed. If the buy in step 4 fails, STOP there too; don't attempt
the sell on a position that was never actually opened.
"""
import sys
import time

from dotenv import load_dotenv
load_dotenv()

from executor import swap_executor as sw
from executor import position_state as ps

TEST_USD = 2.00
TOKEN = sw._RHC_NATIVE_PRICE_REFERENCE_TOKEN  # HOOKR
CHAIN = "robinhood_chain"


def confirm(prompt: str) -> bool:
    ans = input(f"\n{prompt} [type 'yes' to continue, anything else to abort]: ").strip().lower()
    return ans == "yes"


def main():
    print("=" * 70)
    print("STEP 1: checking real RHC wallet balance")
    print("=" * 70)
    bal = sw.get_real_wallet_usd(CHAIN)
    print(f"  RHC real wallet balance (USD): {bal}")
    if bal is None or bal < 5.0:
        print("  STOP: balance is missing or below the $5 floor. Not safe to continue.")
        sys.exit(1)

    print("\n" + "=" * 70)
    print("STEP 2: checking HOOKR reference price (confirms pricing actually works)")
    print("=" * 70)
    try:
        price = sw._rhc_native_price_usd(TOKEN)
    except Exception as e:
        print(f"  STOP: price lookup raised an exception: {e}")
        sys.exit(1)
    print(f"  HOOKR native RHC price (USD): {price}")
    if price is None or price <= 0:
        print("  STOP: price lookup returned nothing usable. Not safe to continue.")
        sys.exit(1)

    print(f"\nAbout to spend ${TEST_USD:.2f} of your real {bal:.2f} RHC balance on HOOKR ({TOKEN}).")
    if not confirm("Proceed with the REAL buy?"):
        print("Aborted by user before spending anything. Nothing happened.")
        sys.exit(0)

    print("\n" + "=" * 70)
    print("STEP 3: executing REAL buy")
    print("=" * 70)
    buy_result = sw.execute_buy_robinhood_chain(TOKEN, TEST_USD)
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
                           "manual controlled RHC buy/sell test, 15 Nov 2026")
    ps.record_fill(CHAIN, TOKEN, buy_result.filled_amount_tokens, tx_signature=buy_result.tx_signature)
    print("  Recorded.")

    print(f"\nBuy confirmed on-chain. Waiting 10 seconds before the sell (lets you eyeball")
    print(f"the tx on an explorer first if you want -- tx: {buy_result.tx_signature}).")
    time.sleep(10)

    if not confirm(f"Proceed with the REAL sell of {buy_result.filled_amount_tokens} HOOKR back to RHC?"):
        print("Aborted before selling. You are now holding this HOOKR position for real --")
        print("it is recorded in position_state, the live dashboard will show it as an open")
        print("real position, and exit_rules will manage it normally (stop-loss/trailing/time-stop)")
        print("exactly like any other real entry. Nothing further to do right now.")
        sys.exit(0)

    print("\n" + "=" * 70)
    print("STEP 4: executing REAL sell")
    print("=" * 70)
    sell_result = sw.execute_sell(CHAIN, TOKEN, buy_result.filled_amount_tokens,
                                   reason="manual controlled test, 15 Nov 2026")
    print(f"  ok:           {sell_result.ok}")
    print(f"  reason:       {sell_result.reason}")
    print(f"  tx_signature: {sell_result.tx_signature}")
    print(f"  filled_usd:   {sell_result.filled_usd}")

    if sell_result.ok:
        ps.close_position(CHAIN, TOKEN, "manual_test_sell", exit_usd=sell_result.filled_usd)
        print("\n  Position closed in position_state.")
        print(f"\nEND-TO-END TEST COMPLETE. Bought ${TEST_USD:.2f}, sold back for "
              f"${sell_result.filled_usd}. Buy tx: {buy_result.tx_signature}  "
              f"Sell tx: {sell_result.tx_signature}")
    else:
        print("\n  SELL FAILED. You are still holding this HOOKR position for real -- it stays")
        print("  open in position_state and the live system's exit_rules will keep trying to")
        print("  manage/exit it normally. Report this exact output back; do not retry blindly.")
        sys.exit(1)


if __name__ == "__main__":
    main()
