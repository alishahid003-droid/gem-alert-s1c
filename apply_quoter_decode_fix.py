"""REAL root-cause fix (14 Nov 2026, Ali's real incident -- SUPERSEDES the
earlier shrink-size patch, which treated a symptom, not the cause):

Uniswap V4's on-chain quoter (IV4Quoter.quoteExactInputSingle) does NOT
return a normal value -- by design, documented in Uniswap's own
QuoterRevert.sol, it ALWAYS reverts, encoding the real quote inside a
custom error QuoteSwap(uint256 amount). This is deliberate: a quote has to
simulate real pool state changes, which only a revert can safely unwind in
a view-style eth_call. Confirmed by pulling the REAL verified V4Quoter
source (0x8dc178efb8111bb0973dd9d722ebeff267c98f94) from Blockscout.

_rhc_quote_exact_input_single was written as if a successful quote comes
back as a normal eth_call return value. Since the quoter ALWAYS reverts by
design, this meant EVERY quote attempt was being treated as "no quote
available" -- even on a healthy pool with real liquidity (confirmed:
tinfoil#1's PoolManager holds a real 11,371 tokens, yet every quote size
from 100% down to 1% was reported as failed). That false "no quote"
result is what triggered the OLD dangerous fallback (amount_out_minimum=0),
which is what caused every real sell to revert.

This patch rewrites the quote-parsing to correctly extract the real quote
from the revert, exactly the way `test_quoter_raw.py` proved works this
session against the real chain.
"""

path = "executor/swap_executor.py"
with open(path, "r", encoding="utf-8") as f:
    src = f.read()

old = '''    for _attempt in range(2):  # original try + 1 retry
        if _attempt > 0:
            __import__("time").sleep(1.5)
        result = rpc_call("robinhood_chain", "eth_call", [
            {"to": UNISWAP_V4_QUOTER_RHC, "data": "0x" + calldata.hex()}, "latest",
        ])
        if not result.get("ok"):
            continue  # transient failure -- try again (once) before giving up
        raw = result.get("result")
        if not isinstance(raw, str) or not raw.startswith("0x") or len(raw) <= 2:
            continue
        try:
            return decode_quote_exact_input_single_result(bytes.fromhex(raw[2:]))
        except Exception:  # noqa: BLE001 -- malformed/unexpected quoter response, treat as "no quote available" and retry
            continue
    return None  # both the original attempt and the retry failed -- genuinely no quote available'''

new = '''    for _attempt in range(2):  # original try + 1 retry
        if _attempt > 0:
            __import__("time").sleep(1.5)
        result = rpc_call("robinhood_chain", "eth_call", [
            {"to": UNISWAP_V4_QUOTER_RHC, "data": "0x" + calldata.hex()}, "latest",
        ])
        # 14 Nov 2026 (Ali, real incident, REAL ROOT CAUSE -- confirmed via
        # free on-chain replay + Blockscout's verified V4Quoter source):
        # IV4Quoter.quoteExactInputSingle is designed to ALWAYS revert, with
        # the real quote encoded inside a custom error QuoteSwap(uint256)
        # (see Uniswap's own QuoterRevert.sol). A successful quote is NOT a
        # clean eth_call return -- it's specifically this revert shape. The
        # OLD code only handled result["ok"]==True, so every real quote
        # (which always comes back as ok=False, by design) was wrongly
        # treated as "no quote available", even against pools with real,
        # healthy liquidity.
        if not result.get("ok"):
            parsed = _try_parse_quoteswap_revert(result.get("reason") or "")
            if parsed is not None:
                return parsed
            continue  # genuinely not a QuoteSwap revert -- real transient failure, retry once
        raw = result.get("result")
        if not isinstance(raw, str) or not raw.startswith("0x") or len(raw) <= 2:
            continue
        try:
            return decode_quote_exact_input_single_result(bytes.fromhex(raw[2:]))
        except Exception:  # noqa: BLE001 -- malformed/unexpected quoter response, treat as "no quote available" and retry
            continue
    return None  # both the original attempt and the retry failed -- genuinely no quote available


def _try_parse_quoteswap_revert(rpc_error_reason: str) -> Optional[int]:
    """Extracts the real quoted amountOut from a V4Quoter revert. The
    quoter intentionally reverts on every call (see
    _rhc_quote_exact_input_single's 14 Nov 2026 note); the real quote is
    inside a QuoteSwap(uint256) custom error, sometimes wrapped one level
    deeper inside UnexpectedRevertBytes(bytes) depending on the exact
    code path taken inside the quoter. Returns None (never raises) for
    any revert that is NOT a valid quote (a genuine error, e.g.
    NotEnoughLiquidity) -- callers treat None exactly like the old
    "no quote available" case.

    Selectors below are real keccak256 selectors of the real, verified
    V4Quoter source (0x8dc178efb8111bb0973dd9d722ebeff267c98f94 on RHC),
    confirmed via Blockscout, not guessed."""
    import re
    from eth_utils import keccak
    from eth_abi import decode as abi_decode

    m = re.search(r"'data':\\s*'(0x[0-9a-fA-F]*)'", rpc_error_reason)
    if not m:
        return None
    data_hex = m.group(1)
    if len(data_hex) < 10:
        return None
    try:
        data_bytes = bytes.fromhex(data_hex[2:])
    except ValueError:
        return None
    if len(data_bytes) < 4:
        return None

    quoteswap_sel = keccak(text="QuoteSwap(uint256)")[:4]
    unexpected_sel = keccak(text="UnexpectedRevertBytes(bytes)")[:4]
    outer_sel = data_bytes[:4]

    if outer_sel == quoteswap_sel and len(data_bytes) >= 36:
        return int.from_bytes(data_bytes[4:36], "big")

    if outer_sel == unexpected_sel:
        try:
            inner = abi_decode(["bytes"], data_bytes[4:])[0]
        except Exception:  # noqa: BLE001 -- malformed wrapper, not a usable quote
            return None
        if len(inner) >= 36 and inner[:4] == quoteswap_sel:
            return int.from_bytes(inner[4:36], "big")
        return None  # a real error (e.g. NotEnoughLiquidity) -- genuinely no quote

    return None  # some other revert entirely -- genuinely no quote'''

if old not in src:
    print("PATCH FAILED: exact old text not found. Aborting, no changes made.")
    raise SystemExit(1)

src = src.replace(old, new, 1)
with open(path, "w", encoding="utf-8") as f:
    f.write(src)

print("PATCH APPLIED successfully.")
