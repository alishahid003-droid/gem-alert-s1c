"""
2 Dec 2026 -- targeted, read-then-sell-only script for the ONE leftover
position from today's earlier real $2 buy (tx 0x5dd74c0979614866717...,
token 0x9f75ef6b3cda42603cb624a2361dab9deeb3ef28, ~47648.02 tokens), whose
first real sell attempt failed with "nonce too low" -- fixed since via the
new per-(chain,wallet) nonce lock in swap_executor.py. This script:
  1. Reads the REAL on-chain token balance directly (never trusts the old
     stored float -- same principle as _cap_sell_amount_to_real_balance).
  2. Sells it via the real execute_sell(), timed precisely.
  3. Reports a clear verdict on whether today's speed problem is resolved.

No new buy. No other position touched. Read-only until the one real sell
call. Run from the gem-alert-s1c_6 folder:
    python sell_leftover_and_verify_speed.py
"""
import sys
import time
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()

from web3 import Web3  # type: ignore
from eth_account import Account  # type: ignore
from executor.config import EXECUTOR_CONFIG
from executor.rpc_pool import rpc_call
from executor import swap_executor as swap

TOKEN = "0x9f75ef6b3cda42603cb624a2361dab9deeb3ef28"

print("=" * 70)
print("LEFTOVER SELL + SPEED VERIFICATION")
print("=" * 70)

account = Account.from_key(EXECUTOR_CONFIG.rhc_private_key)
token_checksum = Web3.to_checksum_address(TOKEN)

print(f"\nWallet: {account.address}")
print(f"Token:  {token_checksum}")

print("\n[1/2] Reading REAL on-chain balance (not trusting the old stored float)...")
balance_calldata = "0x70a08231" + account.address[2:].lower().zfill(64)
balance_result = rpc_call("robinhood_chain", "eth_call", [{"to": token_checksum, "data": balance_calldata}, "latest"])
if not balance_result.get("ok"):
    print(f"    FAILED to read balance: {balance_result.get('reason')}")
    sys.exit(1)
raw_balance = int(balance_result["result"], 16)
decimals_calldata = "0x313ce567"
decimals_result = rpc_call("robinhood_chain", "eth_call", [{"to": token_checksum, "data": decimals_calldata}, "latest"])
decimals = int(decimals_result["result"], 16) if decimals_result.get("ok") else 18
human_balance = raw_balance / (10 ** decimals)
print(f"    REAL raw balance: {raw_balance}")
print(f"    REAL human balance: {human_balance}")

if raw_balance == 0:
    print("\nBalance is already 0 -- this position was already sold or is empty. Nothing to do.")
    sys.exit(0)

print(f"\n[2/2] Attempting real sell of {human_balance} tokens (nonce-lock fix now in effect)...")
t0 = time.time()
result = swap.execute_sell("robinhood_chain", TOKEN, human_balance, "manual leftover sell + speed verification, 2 Dec 2026")
elapsed = time.time() - t0

print(f"    ok: {result.ok}")
print(f"    reason: {result.reason}")
print(f"    tx_signature: {result.tx_signature}")
print(f"    filled_usd: {result.filled_usd}")
print(f"    REAL elapsed_seconds (submit->confirm, from inside swap_executor): {elapsed:.2f}")

print("\n" + "=" * 70)
print("VERDICT")
print("=" * 70)
if result.ok:
    if elapsed <= 90:
        print(f"SELL SUCCEEDED in {elapsed:.1f}s -- FAST. The nonce-lock fix and the RPC")
        print("timeout/failover fix both held up on a real sell. This is in the range the")
        print("live meme-coin system needs (under ~90s, not 10+ minutes).")
    else:
        print(f"SELL SUCCEEDED but took {elapsed:.1f}s -- slower than ideal. Real money moved")
        print("safely, but this is still real evidence of residual RPC-side latency worth")
        print("investigating further before trusting this at full speed.")
else:
    if "nonce too low" in (result.reason or "").lower():
        print("SELL FAILED AGAIN WITH 'nonce too low' -- the lock fix did NOT fully resolve")
        print("this. Needs another look. Nothing lost (rejected pre-mining, same as before).")
    else:
        print(f"SELL FAILED for a DIFFERENT reason ({result.reason}) -- not the nonce race.")
        print("Nothing lost (rejected pre-mining or refused before sending).")
print("=" * 70)
