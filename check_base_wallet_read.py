"""
Read-only diagnostic (Ali, 15 Nov 2026): verifies get_real_wallet_usd("base") actually
works on your real machine. Does NOT buy, sell, or spend anything -- pure read.

Context: while investigating why real compound trades aren't firing, one real Base buy
attempt (11-15 05:57 UTC) was refused with "could not read a real base wallet balance
(or it's below $5)". That could mean either (a) a genuine bug reading your Base wallet
on your machine, or (b) the balance/price read simply failed that one time (RPC hiccup,
rate limit, etc) and would work fine on a retry. This script can't be run from Claude's
cloud sandbox to tell the difference -- that sandbox's network is blocked from reaching
the exact APIs needed (confirmed separately), so it always shows None there regardless
of whether your real setup is fine. Only a run on your own machine, with real internet
access, can actually answer this.

HOW TO RUN (on your own machine, in the repo folder):
    cd C:\\Users\\razas\\Downloads\\gem-alert-s1c_6
    python check_base_wallet_read.py

It prints exactly where in the chain the read succeeds or fails, so if it DOES fail here
too, you'll see precisely which piece (private key, RPC balance call, or ETH price call)
is the real problem, rather than just a generic refusal message.
"""
import sys

from dotenv import load_dotenv
load_dotenv()

from executor.config import EXECUTOR_CONFIG
from executor import swap_executor as sw
from eth_account import Account


def main():
    print("=" * 70)
    print("STEP 1: checking BASE_PRIVATE_KEY is set and parses to a valid address")
    print("=" * 70)
    pk = EXECUTOR_CONFIG.base_private_key
    if not pk:
        print("  FAIL: EXECUTOR_CONFIG.base_private_key is empty/unset. Check your .env's")
        print("  BASE_PRIVATE_KEY value.")
        sys.exit(1)
    try:
        address = Account.from_key(pk).address
    except Exception as e:
        print(f"  FAIL: private key does not parse to a valid address: {e!r}")
        sys.exit(1)
    print(f"  OK -- wallet address: {address}")

    print("\n" + "=" * 70)
    print("STEP 2: reading real native ETH balance on Base via RPC (3 attempts)")
    print("=" * 70)
    balance_wei = None
    for attempt in range(1, 4):
        balance_wei = sw._get_evm_native_balance("base", address)
        print(f"  attempt {attempt}: _get_evm_native_balance returned {balance_wei!r}")
        if balance_wei is not None:
            break
    if balance_wei is None:
        print("  FAIL: could not read the real on-chain balance after 3 attempts. This is")
        print("  a REAL problem -- check your Base RPC endpoint/API key in .env, and your")
        print("  internet connection, then try running this script again.")
        sys.exit(1)
    print(f"  OK -- balance: {balance_wei / 10**18:.8f} ETH ({balance_wei} wei)")

    print("\n" + "=" * 70)
    print("STEP 3: reading real ETH/USD price (3 attempts)")
    print("=" * 70)
    price = None
    for attempt in range(1, 4):
        price = sw._eth_price_usd()
        print(f"  attempt {attempt}: _eth_price_usd returned {price!r}")
        if price is not None and price > 0:
            break
    if price is None or price <= 0:
        print("  FAIL: could not read a live ETH/USD price after 3 attempts. This is a")
        print("  REAL problem -- the price source(s) swap_executor._eth_price_usd() uses")
        print("  are not reachable or are returning bad data right now.")
        sys.exit(1)
    print(f"  OK -- ETH price: ${price:,.2f}")

    usd_value = (balance_wei / 10 ** 18) * price
    print("\n" + "=" * 70)
    print(f"RESULT: get_real_wallet_usd('base') would return ${usd_value:.2f}")
    print("=" * 70)

    print("\nCross-checking against the real function directly...")
    direct = sw.get_real_wallet_usd("base")
    print(f"  get_real_wallet_usd('base') -> {direct!r}")
    if direct is None:
        print("  MISMATCH: step-by-step succeeded but the real function still returned None.")
        print("  Report this exact output back -- there's a real bug somewhere between the")
        print("  pieces above and the function itself.")
        sys.exit(1)
    elif direct < 5.0:
        print(f"  Balance read correctly (${direct:.2f}), but it's below the $5 floor -- this")
        print("  explains the refusal you saw, and it's the funding issue, not a bug. Top up")
        print("  this wallet and a real buy should go through on the next signal.")
    else:
        print(f"  Balance read correctly and is above $5 -- the wallet-read path is working")
        print("  fine. If you still see refusals after this, something else changed between")
        print("  now and then (re-run this script right when a refusal happens next).")


if __name__ == "__main__":
    main()
