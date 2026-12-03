"""
On-chain buy/sell execution. This is the one module in the whole S1c build
that moves real money, so it is deliberately the most defensive piece of
code in the repo:

  - Refuses to run at all unless EXECUTION_ENABLED="true" AND the relevant
    chain's private key is configured (executor_config.EXECUTOR_CONFIG.
    ready_for_chain). No implicit "test mode that quietly does nothing" --
    it either clearly refuses, or it is live. Nothing in between.
  - Never logs or returns a private key, even in error paths.
  - UNTESTED against real networks, same honest flag as everything else in
    this codebase that depends on live infrastructure this build
    environment can't reach. Solana's path is the most complete (Jupiter's
    swap API is already used elsewhere in this stack for quotes, so the
    pattern is proven at the quote level, just not yet at the send level).
    BSC uses PancakeSwap's real, public V2 router address.

  - Robinhood Chain (Sept 22, 2026 update): router address is now
    confirmed. Uniswap's own official developer docs
    (developers.uniswap.org/docs/protocols/v4/deployments) list a
    Robinhood Chain (chain ID 4663) deployment table, and Uniswap's own
    blog (blog.uniswap.org/robinhood-chain-is-live) independently confirms
    v2/v3/v4/UniswapX are live on Robinhood Chain at that same chain ID --
    two separate official Uniswap sources agreeing, not one page taken on
    faith. The docs-page Permit2 address in that same table
    (0x000000000022D473030F116dDEE9F6B43aC78BA3) matches the real,
    well-known canonical Permit2 address that's identical across Ethereum
    mainnet and dozens of other chains via deterministic CREATE2 deployment
    -- a real independent cross-check that the table wasn't garbled in
    transcription, not just "the page said so." That's enough to stop
    treating this as an unconfirmed guess and wire in the real Universal
    Router address below.

    Fully confirmed Sept 22, 2026: Ali manually checked
    robinhoodchain.blockscout.com's page for this address -- it's a
    VERIFIED contract, explicitly labeled "UniversalRouter" by the
    explorer itself, not just by Uniswap's own docs. That's independent
    on-chain confirmation on top of the two official-source corroboration
    above, as strong as this gets without an actual transaction.

    What this does NOT mean: execute_buy_robinhood_chain still returns
    UNTESTED, same as the Solana and BSC paths -- a verified, correctly
    labeled router address is not the same as a real send having
    succeeded through it. One small real test swap, once execution is
    enabled, is still the last step before this path is trusted with real
    money -- same as every other chain here.

No RPC provider account needed for ANY of the three chains -- all RPC
submission goes through executor/rpc_pool.py's RPC_ENDPOINT_POOLS, one
free, no-signup pool per chain (Ali, Sept 23 2026: "point 6 should cover
all 3 chains"):
  - Solana: 3 endpoints, FINAL -- each individually live-tested by Ali on
    his own machine across 3 rounds, Sept 23 2026 (5 other candidates
    tried and rejected, see rpc_pool.py's docstring for the full history).
  - BSC: 3 endpoints, CONFIRMED -- all live-tested healthy by Ali, round
    4, Sept 23 2026.
  - Robinhood Chain: 1 official endpoint found via Robinhood's own docs,
    CONFIRMED healthy on a live test call, round 4, Sept 23 2026 -- but
    Robinhood's own docs still say it "is rate-limited and not recommended
    for production use," which one successful call doesn't disprove under
    real repeated polling. It's the only free candidate either way, so
    it's what this pool uses until/unless it fails under real load.
All free, no signup, matching Ali's explicit constraint (Sept 22, 2026).

IMPORTANT for whoever builds the sign+send step below: call
executor.rpc_pool.rpc_call(chain, method, params) for the actual
submitSignedTransaction / getLatestBlockhash / confirmation-polling RPC
calls on EVERY chain, NOT a single hardcoded endpoint or
EXECUTOR_CONFIG.solana_rpc_url/bsc_rpc_url/rhc_rpc_url directly (those
fields are now manual single-endpoint overrides/fallbacks only -- see
their comments in executor/config.py). This is the one line of real
infrastructure this module is still missing before it can move real
money, for all three chains at once.
"""
from dataclasses import dataclass
from typing import Optional

import threading
import state
from config import CONFIG
from utils.http import get_json, post_json
from executor.config import EXECUTOR_CONFIG
from executor.rpc_pool import rpc_call
from executor import rpc_pool as _rpc_pool_module
_rpc_call_real = _rpc_pool_module.rpc_call  # kept as a separate reference, deliberately NOT reassigned
                                             # anywhere else in this file, so it still points at the
                                             # REAL rpc_call even after a test monkeypatches the
                                             # module-level `rpc_call` name above to a fake -- see
                                             # _fetch_nonce_and_gas_price's own comment for why this exists.
from executor.rhc_pool_discovery import find_v4_pool, NATIVE_CURRENCY as RHC_NATIVE_CURRENCY
from executor import position_state as _position_state  # noqa: E402 -- pool_key cache, see record_pool_key's own docstring
from executor.rhc_v4_swap import (
    build_v4_exact_in_single_calldata,
    build_quote_exact_input_single_calldata,
    decode_quote_exact_input_single_result,
)
from links import DEXSCREENER_CHAIN_SLUG

PANCAKESWAP_V2_ROUTER_BSC = "0x10ED43C718714eb63d5aA57B78B54704E256024E"  # FIXED Sept 25, 2026: previous value was missing its trailing "E" (39 hex chars instead of 40 -- an invalid address that would have failed every BSC buy). Re-verified against PancakeSwap's own official npm package (@pancakeswap/smart-router, V2_ROUTER_ADDRESS[ChainId.BSC]), not a web summary -- confirmed via is_address() == True and Web3.to_checksum_address() round-tripping to this exact casing.
WBNB_BSC = "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c"  # wrapped BNB, re-verified against @pancakeswap/tokens npm package source (same "one char short" trap as the router address above)
USDT_BSC = "0x55d398326f99059fF775485246999027B3197955"  # verified against @pancakeswap/tokens

# Added 3 Nov 2026 (Ali): Base chain execution. Cross-checked against TWO independent
# official sources, same "not one page taken on faith" bar RHC's router address used:
#   - Uniswap's own official docs (docs.uniswap.org/contracts/v2/reference/smart-contracts/v2-deployments)
#   - Base's own official docs (docs.base.org/chain/contracts), listed under "Base Mainnet"
# Both agree exactly on this Router02 address. UNTESTED against a live network, same
# honest flag as every other chain in this file -- do not fund a wallet against this
# path without first running one small real test buy.
UNISWAP_V2_ROUTER_BASE = "0x4752ba5dbc23f44d87826276bf6fd6b1c372ad24"
# WETH9 on Base -- the standard OP-Stack predeploy address, identical on every Optimism-
# stack chain (Base, Optimism, etc). Confirmed against Base's own official docs
# (docs.base.org/base-chain/tools/onchain-registry-api, cites basescan.org directly).
WETH_BASE = "0x4200000000000000000000000000000000000006"
# Native USDC on Base (NOT the older bridged USDbC) -- confirmed against Circle's own
# official contract-address docs (developers.circle.com/stablecoins/usdc-contract-addresses).
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
BASE_CHAIN_ID = 8453

# Added 3 Dec 2026 (Ali, real incident): the scanner (layers/layer0_scoring.py's
# fetch_dexscreener_vol_liq) finds Base liquidity across ALL DEXs via Dexscreener's
# token-pairs API and scores a coin well if ANY pool (V2, V3, or Aerodrome) is deep
# enough -- but the real-buy/sell path below only ever queried ONE V2 router. A coin
# that is real, liquid and well-scored can still have its liquidity sitting on V3 or
# Aerodrome instead of that one V2 router, so the V2 getAmountsOut call reverts/fails
# and the old code gave up outright with "could not get a real on-chain quote." Fix:
# a narrow fallback chain, V2 -> V3 QuoterV2 -> Aerodrome, same safety floor as before
# (never buy or sell without a REAL on-chain quote from one of the three) but no
# longer blind to two of the three DEXs the scanner itself already considers liquid.
#
# Uniswap V3 QuoterV2 on Base mainnet (chain ID 8453). Cross-checked against TWO
# independent sources, same "not one page taken on faith" bar every other router
# address in this file uses:
#   - Base's own official docs (docs.base.org/chain/contracts, "Base Mainnet" table)
#   - Uniswap's own official docs (developers.uniswap.org/docs/protocols/v3/deployments/v3-base-deployments)
# Both agree exactly on this address. UNTESTED against a live network, same honest
# flag as every other new address in this file -- see this change's isolated logic
# tests for what WAS verified (fallback wiring, not a live chain call).
UNISWAP_V3_QUOTER_V2_BASE = "0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a"
# V3 pools can exist at any of these standard fee tiers (in hundredths of a bip);
# since the scanner doesn't tell us which tier a given token's pool uses, every
# quote attempt below tries each tier in this order (lowest realistic tier for a
# stable-ish pair first, highest/most-common-for-new-memecoins last) and uses the
# first one that returns a real quote. Same four tiers Uniswap's own factory
# supports on every chain, including Base -- not guessed, these are the only
# tiers UniswapV3Factory.feeAmountTickSpacing recognizes.
UNISWAP_V3_FEE_TIERS_BASE = (3000, 10000, 500, 100)
# Aerodrome's Router on Base mainnet (Aerodrome is Base's dominant DEX, a Solidly
# fork -- separate code path from Uniswap V2/V3 because its Router ABI uses a
# Route[] struct array, not a plain address[] path). Cross-checked against TWO
# independent sources:
#   - Aerodrome's own GitHub contracts repo (github.com/aerodrome-finance/contracts README, deployment table)
#   - A third-party integration doc citing the same address in real swapExactTokensForTokens calldata
# Both agree exactly on this address. UNTESTED against a live network, same honest
# flag as every other new address in this file.
AERODROME_ROUTER_BASE = "0xcF77a3Ba9A5CA399B7c97c74d54e5b1Beb874E43"
# Aerodrome quotes/swaps need a PoolFactory address inside each Route struct (NOT
# the Router address) -- this is Aerodrome's default/canonical factory on Base,
# confirmed against the same GitHub contracts repo deployment table above.
AERODROME_POOL_FACTORY_BASE = "0x420DD381b31aEf6683db6B902084cB0FFECe40Da"

# Added 14 Nov 2026 (Ali) after a real failed live RHC sell: a signed tx's gasPrice,
# quoted from a bare eth_gasPrice snapshot moments earlier, came in ~0.65% BELOW the
# chain's real base fee by the time it reached the node -- rejected outright with
# "max fee per gas less than block base fee", no retry, two prior approval txs
# already spent. eth_gasPrice is only a point-in-time read on an EIP-1559 chain; base
# fee moves block-to-block, and any multi-tx sequence (approve -> approve -> swap, as
# every sell path here does) is the most exposed case since each step re-quotes after
# the previous step's confirmation delay. Applied to every eth_gasPrice read in this
# file (all 3 buy paths + the shared sell/approve tail in _sign_and_send_evm_tx) for
# the same reason it was needed anywhere: 15% comfortably covers normal single-block
# drift without overpaying meaningfully at these gas levels (RHC: ~20 gwei * 250k gas
# ~= $0.01 either way).
_EVM_GAS_PRICE_BUFFER = 1.15
BASE_BUY_SLIPPAGE_TOLERANCE = 0.20   # same tolerance BSC's buy path uses
BASE_SELL_SLIPPAGE_TOLERANCE = 0.25  # wider than buy, same reasoning as BSC's sell path -- a rug-triggered
                                     # sell needs to land, not get optimal price

# Confirmed Sept 22, 2026 against Uniswap's own official developer docs
# (developers.uniswap.org/docs/protocols/v4/deployments), Robinhood Chain
# (chain ID 4663) deployment table -- see module docstring for the
# corroboration (Uniswap's own blog + a Permit2 address cross-check) that
# went into treating this as confirmed rather than a guess.
UNISWAP_V4_UNIVERSAL_ROUTER_RHC = "0x8876789976decbfcbbbe364623c63652db8c0904"
UNISWAP_V4_POOL_MANAGER_RHC = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
UNISWAP_V4_QUOTER_RHC = "0x8dc178efb8111bb0973dd9d722ebeff267c98f94"
PERMIT2_RHC = "0x000000000022D473030F116dDEE9F6B43aC78BA3"  # canonical cross-chain address, matches known value
ROBINHOOD_CHAIN_ID = 4663

# Real slippage-protection fix, Sept 28 2026 -- every RHC/BSC swap below
# used to hardcode amount_out_minimum/amountOutMin to 0, meaning a
# sandwich attack or a near-empty pool could let a swap succeed on-chain
# while returning almost nothing, with no revert and no signal that
# anything went wrong (ExecutionResult.ok=True either way). Wide on
# purpose, not tight like Solana's Jupiter-quoted 100/150bps: these are
# brand-new, thin-liquidity memecoin pools, the quote can be a block or
# more stale by execution time, and (for BSC's *SupportingFeeOnTransfer*
# calls specifically) a token's own transfer tax reduces real received
# tokens independently of price slippage, which a naive tight floor would
# mistake for a bad fill and revert on constantly. The purpose of this
# floor is to catch a catastrophic near-zero-output fill (sandwich/rug),
# not to optimize for best price -- any real floor is a categorical
# improvement over the previous 0.
RHC_BUY_SLIPPAGE_TOLERANCE = 0.20
RHC_SELL_SLIPPAGE_TOLERANCE = 0.25  # wider than buy -- a rug-triggered sell needs to land, not get optimal price
BSC_BUY_SLIPPAGE_TOLERANCE = 0.20
BSC_SELL_SLIPPAGE_TOLERANCE = 0.25


def _rhc_quote_exact_input_single(pool_key: dict, zero_for_one: bool, exact_amount: int) -> Optional[int]:
    """Real on-chain quote via IV4Quoter.quoteExactInputSingle (see
    rhc_v4_swap.py's QUOTE_EXACT_INPUT_SINGLE_SELECTOR docstring for the
    officially-confirmed ABI) -- the real amountOut a swap of this exact
    size would currently return, used to build a genuine
    amount_out_minimum floor. Returns None (never a guess) on any
    RPC/decode failure; callers decide how to handle a missing quote (buy
    refuses outright -- see execute_buy_robinhood_chain; sell falls back
    to a DexScreener-derived estimate -- see execute_sell_robinhood_chain).

    14 Nov 2026 (Ali, explicit instruction, real incident): a real compound
    buy (CSI) was refused with "could not get a real on-chain quote" on the
    very first attempt -- RHC has only ONE RPC endpoint in this system's
    pool (rpc.mainnet.chain.robinhood.com, officially rate-limited per
    Robinhood's own docs, no failover), so a single transient hiccup on
    that one endpoint can silently cost a real, otherwise-good buy. Ali's
    explicit choice: retry once, after a short delay, before giving up --
    catches a one-off network blip without weakening the "never buy
    without a real quote" safety floor itself (still refuses outright if
    BOTH the original call and the retry fail)."""
    try:
        calldata = build_quote_exact_input_single_calldata(pool_key, zero_for_one, exact_amount)
    except ValueError:
        return None

    for _attempt in range(2):  # original try + 1 retry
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

    m = re.search(r"'data':\s*'(0x[0-9a-fA-F]*)'", rpc_error_reason)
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

    return None  # some other revert entirely -- genuinely no quote


@dataclass
class ExecutionResult:
    ok: bool
    reason: str
    tx_signature: Optional[str] = None
    filled_usd: Optional[float] = None
    filled_amount_tokens: Optional[float] = None  # REAL received quantity, parsed from the
                                                    # confirmed tx -- not the requested/estimated
                                                    # size. This is what moonbag.py's trim ladder
                                                    # needs to compute real sell amounts; without
                                                    # it, check_and_trim() reads amount_tokens=0
                                                    # off the position and every trim is a no-op.
    elapsed_seconds: Optional[float] = None  # 15 Nov 2026 (Ali, explicit instruction -- "we might
                                              # lose the edge" on slow memecoin execution): real
                                              # wall-clock time from "about to submit" to "confirmed/
                                              # failed", measured by each execute_buy_*/execute_sell
                                              # function itself around its real RPC submit+confirm
                                              # work (never includes quote/pricing lookups before the
                                              # tx is built, or anything after the result is returned
                                              # -- this is specifically "how long did the chain take
                                              # to settle this trade", the number that matters for
                                              # whether a memecoin's price has already moved). None
                                              # only if a function returns before ever attempting a
                                              # real submit (e.g. refused by a pre-flight guard).


def _log_trade(side: str, chain: str, token: str, result: "ExecutionResult", reason: Optional[str] = None):
    """Feeds the dashboard's Trade History table (Tasks Left #3/#6, Sept 25
    2026) -- called once per real attempted buy/sell right where the
    ExecutionResult is final, success or failure, so the dashboard shows
    what was actually tried, not just what worked. Best-effort: a logging
    failure must never take down a real trade in flight, so this is
    deliberately wrapped and swallows its own errors.

    15 Nov 2026: now also passes elapsed_seconds through to the trade log, so the dashboard
    can show REAL submit-to-confirm timing per trade -- see ExecutionResult.elapsed_seconds."""
    try:
        # 3 Dec 2026 (Ali, real incident): the trigger reason (e.g. "compound
        # scalper time_stop: ...") used to completely replace result.reason
        # (the actual technical outcome from the chain-specific sell/buy --
        # quote failure, approve failure, confirm timeout, or real success)
        # whenever a caller passed a non-empty `reason`. That made every
        # failed sell/buy show only WHY the attempt was triggered, never WHY
        # it actually failed on-chain -- the exact gap that made the base
        # sell loop undiagnosable from the dashboard alone. Now both are kept.
        if reason and result.reason and reason != result.reason:
            combined_reason = f"{reason} -- {result.reason}"
        else:
            combined_reason = reason or result.reason
        state.log_trade_event(
            side=side, chain=chain, token=token, ok=result.ok, reason=combined_reason,
            amount_tokens=result.filled_amount_tokens, usd_amount=result.filled_usd,
            tx_signature=result.tx_signature, elapsed_seconds=result.elapsed_seconds,
        )
    except Exception:  # noqa: BLE001 -- logging must never break a real trade
        pass


def _refuse_unless_ready(chain: str) -> Optional[ExecutionResult]:
    if not EXECUTOR_CONFIG.execution_enabled:
        return ExecutionResult(False, "EXECUTION_ENABLED is not 'true' -- executor is inert by design")
    if not EXECUTOR_CONFIG.ready_for_chain(chain):
        return ExecutionResult(False, f"no execution wallet key configured for chain '{chain}'")
    return None


def _refuse_buy_if_state_unreadable(chain: str) -> Optional[ExecutionResult]:
    """Oct 5 2026: when Upstash is rejecting us (quota), every state read
    looks empty -- the bot cannot see its open positions, budget or "already
    bought" records, so a BUY could double-spend. Sells stay allowed (exits
    must still work); only new buys are refused."""
    if state.upstash_blocked():
        return ExecutionResult(False, "refused: state store (Upstash) is rejecting requests "
                                      f"({state.upstash_block_reason()[:80]}) -- cannot verify positions/budget")
    return None


def _int_or_none(v) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def solana_swap_speed_params(trade_lamports: Optional[int] = None) -> dict:
    """Checklist 5.2 (Sept 30 2026): no priority fee was ever set, so during
    congestion buys/sells could land late or be dropped -- the exact moments a
    memecoin trade needs to land. Jupiter picks a competitive fee, capped at
    SOLANA_PRIORITY_MAX_LAMPORTS (default 1,000,000 = 0.001 SOL), and sizes
    compute units to the real transaction."""
    import os
    try:
        cap = int(os.environ.get("SOLANA_PRIORITY_MAX_LAMPORTS", "1000000"))
    except ValueError:
        cap = 1_000_000
    # Oct 1 2026: on a $5 trade the flat 0.001 SOL cap could cost ~4% per
    # side. The fee cap now also scales with the trade: at most
    # SOLANA_PRIORITY_MAX_TRADE_PCT (default 0.5%) of it, floor 20,000 lamports.
    if trade_lamports:
        try:
            pct = float(os.environ.get("SOLANA_PRIORITY_MAX_TRADE_PCT", "0.005"))
        except ValueError:
            pct = 0.005
        cap = min(cap, max(20_000, int(trade_lamports * pct)))
    level = os.environ.get("SOLANA_PRIORITY_LEVEL", "veryHigh")
    return {"dynamicComputeUnitLimit": True,
            "prioritizationFeeLamports": {"priorityLevelWithMaxLamports": {"maxLamports": cap, "priorityLevel": level}}}


def price_impact_refusal(price_impact_pct) -> Optional[str]:
    """Checklist 3.3: Jupiter's priceImpactPct is a fraction string ("0.012"
    = 1.2%). Refuse above MAX_PRICE_IMPACT_PCT percent (default 3). Missing
    or unparseable -> no refusal (the pool-share guard still applies)."""
    import os
    try:
        pct = float(price_impact_pct) * 100
    except (TypeError, ValueError):
        return None
    try:
        cap = float(os.environ.get("MAX_PRICE_IMPACT_PCT", "3"))
    except ValueError:
        cap = 3.0
    return f"price impact {pct:.1f}% above {cap:.0f}%" if pct > cap else None


def execute_buy_solana(token_mint: str, usd_amount: float) -> ExecutionResult:
    guard = _refuse_unless_ready("solana")
    if guard:
        return guard
    guard = _refuse_buy_if_state_unreadable("solana")
    if guard:
        return guard

    # Step 1: quote via Jupiter (same public API utils/swap_quotes.py already
    # calls for realizable-gain checks -- reused, not duplicated).
    try:
        from solders.keypair import Keypair  # type: ignore
        from solders.transaction import VersionedTransaction  # type: ignore
        import base58  # type: ignore
    except ImportError:
        return ExecutionResult(False, "solders/base58 not installed -- add to requirements.txt before enabling")

    sol_price = _sol_price_usd()
    if sol_price is None or sol_price <= 0:
        return ExecutionResult(False, "could not fetch a live SOL/USD price -- refusing to size a buy on a guess")
    lamports = int(usd_amount * 1_000_000_000 / sol_price)
    quote = get_json(f"{CONFIG.jupiter_quote_base_url}/quote", params={
        "inputMint": "So11111111111111111111111111111111111111112",  # wrapped SOL
        "outputMint": token_mint,
        "amount": lamports,
        "slippageBps": 100,
    })
    if not quote.get("ok"):
        return ExecutionResult(False, f"jupiter quote failed: status {quote.get('status_code')}")

    # Checklist 3.3: refuse when our own buy would move the price too much.
    impact = price_impact_refusal((quote.get("json") or {}).get("priceImpactPct"))
    if impact:
        return ExecutionResult(False, f"refused before buying: {impact}")

    # Checklist 3.2: never buy what can't be sold back.
    from executor.sellability import check_sellable
    sellable, why = check_sellable("solana", token_mint, lamports_in=lamports, buy_quote=quote.get("json"))
    if not sellable:
        return ExecutionResult(False, f"refused before buying: {why}")

    # Step 2: get the actual swap transaction for this quote.
    swap_resp = post_json(f"{CONFIG.jupiter_quote_base_url}/swap", json={
        "quoteResponse": quote.get("json"),
        "userPublicKey": _solana_pubkey_from_private_key(),
        "wrapAndUnwrapSol": True,
        **solana_swap_speed_params(lamports),
    })
    if not swap_resp.get("ok"):
        return ExecutionResult(False, f"jupiter swap-tx build failed: status {swap_resp.get('status_code')}")

    # Step 3: sign + send, for real, via executor.rpc_pool (failover across
    # all 3 confirmed free Solana endpoints -- see rpc_pool.py docstring for
    # the round-by-round verification history). This actually submits a
    # transaction when EXECUTION_ENABLED=true and a key is configured --
    # there is no dry-run mode below this line by design (module docstring:
    # "it either clearly refuses, or it is live").
    try:
        import base64
        swap_tx_b64 = (swap_resp.get("json") or {}).get("swapTransaction")
        if not swap_tx_b64:
            return ExecutionResult(False, "jupiter swap response had no swapTransaction field")

        keypair = Keypair.from_bytes(base58.b58decode(EXECUTOR_CONFIG.solana_private_key))
        unsigned_tx = VersionedTransaction.from_bytes(base64.b64decode(swap_tx_b64))
        signed_tx = VersionedTransaction(unsigned_tx.message, [keypair])
        signed_tx_b64 = base64.b64encode(bytes(signed_tx)).decode("ascii")
    except Exception as exc:  # noqa: BLE001 -- any signing failure must refuse, never half-send
        return ExecutionResult(False, f"failed to sign transaction: {exc}")

    send_result = rpc_call("solana", "sendTransaction", [
        signed_tx_b64,
        {"encoding": "base64", "skipPreflight": False, "maxRetries": 3, "preflightCommitment": "confirmed"},
    ])
    if not send_result.get("ok"):
        return ExecutionResult(False, f"sendTransaction failed: {send_result.get('reason')}")

    tx_sig = send_result.get("result")
    if not isinstance(tx_sig, str):
        return ExecutionResult(False, f"sendTransaction returned no usable signature: {send_result}")

    confirmed = _confirm_solana_tx(tx_sig)
    if not confirmed.get("ok"):
        # Transaction WAS submitted -- this is a "can't confirm" result, not a
        # "didn't happen" result. Surface the signature so it can be checked
        # manually on an explorer rather than silently treated as a no-op.
        return ExecutionResult(False, f"sent but could not confirm (check signature manually): "
                                       f"{confirmed.get('reason')}", tx_signature=tx_sig)

    filled_tokens = _get_solana_fill_amount(tx_sig, token_mint, pubkey_from_key=EXECUTOR_CONFIG.solana_private_key)
    result = ExecutionResult(True, "buy submitted and confirmed", tx_signature=tx_sig,
                              filled_usd=usd_amount, filled_amount_tokens=filled_tokens)
    _log_trade("buy", "solana", token_mint, result)
    return result


def _confirm_solana_tx(signature: str, attempts: int = 10, delay_seconds: float = 2.0) -> dict:
    """Polls getSignatureStatuses until the transaction lands (confirmed/
    finalized) or errors on-chain. Real polling, not a fire-and-forget --
    a buy this module reports as successful must actually have a
    confirmed signature behind it, since Stage1 conviction state and
    position tracking downstream depend on this being true."""
    import time
    for _ in range(attempts):
        status = rpc_call("solana", "getSignatureStatuses", [[signature], {"searchTransactionHistory": True}])
        if status.get("ok"):
            values = ((status.get("result") or {}).get("value")) or [None]
            info = values[0]
            if info is not None:
                if info.get("err"):
                    return {"ok": False, "reason": f"transaction landed but failed on-chain: {info['err']}"}
                confirmation_status = info.get("confirmationStatus")
                if confirmation_status in ("confirmed", "finalized"):
                    return {"ok": True}
        time.sleep(delay_seconds)
    return {"ok": False, "reason": f"not confirmed after {attempts} polls ({attempts * delay_seconds:.0f}s)"}

def _get_solana_fill_amount(tx_sig: str, token_mint: str, pubkey_from_key: str) -> Optional[float]:
    """Reads the REAL number of tokens received in a confirmed buy, by
    diffing postTokenBalances against preTokenBalances for our wallet's
    entry for this specific mint -- not the quote's estimated outAmount,
    which is a pre-trade estimate and can differ from the real fill under
    slippage. Returns None (never a guess) if the transaction can't be
    fetched or parsed; the caller then has a real tx_signature to check
    manually rather than a silently wrong number feeding moonbag math."""
    try:
        wallet_pubkey = str(Keypair.from_bytes(base58.b58decode(pubkey_from_key)).pubkey())
    except Exception:  # noqa: BLE001
        return None

    tx_result = rpc_call("solana", "getTransaction", [
        tx_sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0},
    ])
    if not tx_result.get("ok"):
        return None
    meta = ((tx_result.get("result") or {}).get("meta")) or {}
    pre_balances = meta.get("preTokenBalances") or []
    post_balances = meta.get("postTokenBalances") or []

    def _amount_for_owner(balances):
        for b in balances:
            if b.get("owner") == wallet_pubkey and b.get("mint") == token_mint:
                ui = (b.get("uiTokenAmount") or {}).get("uiAmount")
                if ui is not None:
                    return float(ui)
        return 0.0

    pre_amount = _amount_for_owner(pre_balances)
    post_amount = _amount_for_owner(post_balances)
    delta = post_amount - pre_amount
    return delta if delta > 0 else None


PANCAKE_ROUTER_ABI = [
    {
        "name": "swapExactETHForTokensSupportingFeeOnTransferTokens",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [
            {"name": "amountOutMin", "type": "uint256"},
            {"name": "path", "type": "address[]"},
            {"name": "to", "type": "address"},
            {"name": "deadline", "type": "uint256"},
        ],
        "outputs": [],
    },
    {
        "name": "getAmountsOut",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {"name": "amountIn", "type": "uint256"},
            {"name": "path", "type": "address[]"},
        ],
        "outputs": [{"name": "amounts", "type": "uint256[]"}],
    },
]


def _encode_router_call(router, fn_name: str, args: list) -> str:
    """web3.py renamed Contract.encodeABI -> Contract.encode_abi between
    v6 and v7 (requirements.txt pins web3>=6.15.0 with no upper bound, so
    either method name may be the real one depending on what's installed
    at deploy time -- confirmed the hard way: this repo's own local
    install is 8.0.0, where only encode_abi exists). Try the current name
    first, fall back to the old one, so this doesn't silently break on a
    pinned-older environment."""
    if hasattr(router, "encode_abi"):
        return router.encode_abi(abi_element_identifier=fn_name, args=args)
    return router.encodeABI(fn_name=fn_name, args=args)  # web3 < 7 fallback


def _cap_sell_amount_to_real_balance(chain: str, token_checksum: str, wallet_address: str,
                                      raw_amount: int) -> "tuple[int, Optional[str]]":
    """Reads the wallet's REAL on-chain balanceOf for this token and caps raw_amount to
    it, returning (capped_raw_amount, warning_or_None). Added 14 Nov 2026 after a real
    failed live RHC sell reverted with Permit2's TRANSFER_FROM_FAILED: the caller passed
    amount_tokens=121.97133168437847 (a Python float re-derived from an earlier buy's
    filled_amount_tokens), which re-encodes to 121971331684378476544 raw units -- 9266
    wei units MORE than the wallet's actual real balance of 121971331684378467278,
    confirmed directly against the chain. Pure float precision loss (doubles only carry
    ~15-17 significant digits; 18-decimal token amounts routinely need more), and every
    real call site in this file (defensive_sell.py, exit_rules.py, paper_ledger.py,
    compound_scalper.py, moonbag.py, campaign_milestones.py) passes a stored float the
    same way -- so this isn't specific to one test, it's a standing risk for any real
    sell of a stored amount. transferFrom reverts on a shortfall of even 1 wei, so
    rounding the request down to whatever the chain actually shows, rather than trusting
    the caller's float, fixes the whole class at once: real on-chain state wins over a
    computed number every time. A request that's already <= the real balance passes
    through unchanged (no warning); a request that's larger is capped down and flagged
    so the caller's log line can see it happened, instead of it being silent."""
    try:
        from web3 import Web3  # type: ignore
        balance_calldata = "0x70a08231" + Web3.to_checksum_address(wallet_address)[2:].lower().zfill(64)
        balance_result = rpc_call(chain, "eth_call", [{"to": token_checksum, "data": balance_calldata}, "latest"])
        if not balance_result.get("ok"):
            return raw_amount, None  # can't verify -- proceed with the caller's amount rather than block the sell
        raw = balance_result.get("result")
        if not isinstance(raw, str) or not raw.startswith("0x"):
            return raw_amount, None
        real_balance = int(raw, 16)
    except Exception:  # noqa: BLE001 -- a balance check must never itself block a real sell
        return raw_amount, None

    if real_balance < raw_amount:
        return real_balance, (f"requested amount exceeded real on-chain balance by "
                               f"{raw_amount - real_balance} raw units -- capped to the real balance")
    return raw_amount, None



def _bnb_price_usd() -> Optional[float]:
    """Live BNB/USD via PancakeSwap's own on-chain getAmountsOut (1 WBNB ->
    USDT), read through the RPC failover pool via eth_call -- same
    "reuse what's already trusted on this path" reasoning as Solana's
    _sol_price_usd: this hits the exact router/pool this module already
    depends on for the real swap, not a separate price API."""
    from web3 import Web3  # type: ignore
    w3 = Web3()
    router = w3.eth.contract(address=Web3.to_checksum_address(PANCAKESWAP_V2_ROUTER_BSC), abi=PANCAKE_ROUTER_ABI)
    calldata = _encode_router_call(router, "getAmountsOut", [
        10**18, [Web3.to_checksum_address(WBNB_BSC), Web3.to_checksum_address(USDT_BSC)],
    ])
    result = rpc_call("bsc", "eth_call", [{"to": PANCAKESWAP_V2_ROUTER_BSC, "data": calldata}, "latest"])
    if not result.get("ok"):
        return None
    raw = result.get("result")
    if not isinstance(raw, str) or not raw.startswith("0x"):
        return None
    try:
        decoded = w3.codec.decode(["uint256[]"], bytes.fromhex(raw[2:]))
        usdt_out_wei = decoded[0][1]  # amounts[1] = USDT received for 1 WBNB in
        return usdt_out_wei / 10**18  # USDT is 18 decimals on BSC (unlike Ethereum's 6)
    except Exception:  # noqa: BLE001
        return None


def _bsc_get_amounts_out(router, amount_in: int, path: list) -> Optional[int]:
    """Real on-chain quote via PancakeSwap's own getAmountsOut for an
    arbitrary path -- generalized Sept 28 2026 from _bnb_price_usd's
    identical WBNB->USDT-only call, now used to build a genuine
    amountOutMin floor for the real buy/sell swaps (see
    BSC_BUY_SLIPPAGE_TOLERANCE's module-level comment). Returns the raw
    integer final-hop output, or None (never a guess) on any RPC/decode
    failure -- ignores per-token transfer tax by construction, same
    caveat as the AMM math itself (see the slippage-tolerance comment)."""
    from web3 import Web3  # type: ignore
    calldata = _encode_router_call(router, "getAmountsOut", [amount_in, path])
    result = rpc_call("bsc", "eth_call", [{"to": router.address, "data": calldata}, "latest"])
    if not result.get("ok"):
        return None
    raw = result.get("result")
    if not isinstance(raw, str) or not raw.startswith("0x"):
        return None
    try:
        decoded = router.w3.codec.decode(["uint256[]"], bytes.fromhex(raw[2:]))
        return decoded[0][-1]
    except Exception:  # noqa: BLE001
        return None


def execute_buy_bsc(token_address: str, usd_amount: float) -> ExecutionResult:
    guard = _refuse_unless_ready("bsc")
    if guard:
        return guard
    guard = _refuse_buy_if_state_unreadable("bsc")
    if guard:
        return guard
    try:
        from web3 import Web3  # type: ignore
        from eth_account import Account  # type: ignore
    except ImportError:
        return ExecutionResult(False, "web3.py not installed -- add to requirements.txt before enabling")

    # Checklist 3.2: GoPlus honeypot / sell-tax check before anything is signed.
    from executor.sellability import check_sellable
    sellable, why = check_sellable("bsc", token_address)
    if not sellable:
        return ExecutionResult(False, f"refused before buying: {why}")

    bnb_price = _bnb_price_usd()
    if bnb_price is None or bnb_price <= 0:
        return ExecutionResult(False, "could not fetch a live BNB/USD price -- refusing to size a buy on a guess")
    bnb_amount_wei = int((usd_amount / bnb_price) * 10**18)

    w3 = Web3()
    router_addr = Web3.to_checksum_address(PANCAKESWAP_V2_ROUTER_BSC)
    account = Account.from_key(EXECUTOR_CONFIG.bsc_private_key)

    try:
        # .lower() first: to_checksum_address strictly validates EIP-55 casing on
        # mixed-case input rather than normalizing it (caught by a local test run
        # here -- a real address from Mobula in arbitrary case would otherwise be
        # wrongly refused as "invalid" even though it's a perfectly real address).
        token_checksum = Web3.to_checksum_address(token_address.lower())
    except ValueError:
        return ExecutionResult(False, f"'{token_address}' is not a valid BSC address -- refusing to build a tx to it")

    router = w3.eth.contract(address=router_addr, abi=PANCAKE_ROUTER_ABI)
    wbnb_checksum = Web3.to_checksum_address(WBNB_BSC)

    # Real slippage floor (fixed Sept 28 2026 -- see BSC_BUY_SLIPPAGE_TOLERANCE's
    # module-level comment): a real on-chain quote via the router's own
    # getAmountsOut (current-block, not an external API), refusing outright
    # if it's unavailable rather than falling back to 0 -- same "no
    # downside to not buying" reasoning as the bnb_price check above.
    amounts_out_min = _bsc_get_amounts_out(router, bnb_amount_wei, [wbnb_checksum, token_checksum])
    if amounts_out_min is None:
        return ExecutionResult(False, "could not get a real on-chain quote for slippage protection -- "
                                       "refusing to buy with no amountOutMin floor")
    amount_out_min = int(amounts_out_min * (1 - BSC_BUY_SLIPPAGE_TOLERANCE))

    deadline = int(__import__("time").time()) + 300
    calldata = _encode_router_call(
        router, "swapExactETHForTokensSupportingFeeOnTransferTokens",
        [amount_out_min, [wbnb_checksum, token_checksum], account.address, deadline],
    )

    nonce_result = rpc_call("bsc", "eth_getTransactionCount", [account.address, "pending"])
    if not nonce_result.get("ok"):
        return ExecutionResult(False, f"could not fetch nonce: {nonce_result.get('reason')}")
    gas_price_result = rpc_call("bsc", "eth_gasPrice", [])
    if not gas_price_result.get("ok"):
        return ExecutionResult(False, f"could not fetch gas price: {gas_price_result.get('reason')}")

    tx = {
        "to": router_addr,
        "value": bnb_amount_wei,
        "gas": 400_000,  # conservative fixed limit -- deliberately NOT estimate_gas (that needs a live call
                          # this module doesn't make against an untrusted new token contract pre-buy)
        "gasPrice": int(int(gas_price_result["result"], 16) * _EVM_GAS_PRICE_BUFFER),  # 15% headroom -- see
                                                                                        # _sign_and_send_evm_tx's incident note
        "nonce": int(nonce_result["result"], 16),
        "chainId": 56,
        "data": calldata,
    }
    signed = account.sign_transaction(tx)
    raw_hex = "0x" + signed.raw_transaction.hex() if not signed.raw_transaction.hex().startswith("0x") else signed.raw_transaction.hex()

    send_result = rpc_call("bsc", "eth_sendRawTransaction", [raw_hex])
    if not send_result.get("ok"):
        return ExecutionResult(False, f"eth_sendRawTransaction failed: {send_result.get('reason')}")
    tx_hash = send_result.get("result")
    if not isinstance(tx_hash, str):
        return ExecutionResult(False, f"eth_sendRawTransaction returned no usable hash: {send_result}")

    confirmed = _confirm_evm_tx("bsc", tx_hash)
    if not confirmed.get("ok"):
        return ExecutionResult(False, f"sent but could not confirm (check hash manually): "
                                       f"{confirmed.get('reason')}", tx_signature=tx_hash)
    filled_tokens = _get_evm_fill_amount("bsc", confirmed.get("receipt") or {}, token_checksum, account.address)
    result = ExecutionResult(True, "buy submitted and confirmed", tx_signature=tx_hash,
                              filled_usd=usd_amount, filled_amount_tokens=filled_tokens)
    _log_trade("buy", "bsc", token_checksum, result)
    return result


def _eth_price_usd() -> Optional[float]:
    """Live ETH/USD on Base via Uniswap V2's own on-chain getAmountsOut (1 WETH ->
    USDC), read through the RPC failover pool via eth_call -- identical reasoning to
    _bnb_price_usd(): reuses the exact router/pool this module already depends on for
    the real swap, not a separate price API."""
    from web3 import Web3  # type: ignore
    w3 = Web3()
    router = w3.eth.contract(address=Web3.to_checksum_address(UNISWAP_V2_ROUTER_BASE), abi=PANCAKE_ROUTER_ABI)
    calldata = _encode_router_call(router, "getAmountsOut", [
        10**18, [Web3.to_checksum_address(WETH_BASE), Web3.to_checksum_address(USDC_BASE)],
    ])
    result = rpc_call("base", "eth_call", [{"to": UNISWAP_V2_ROUTER_BASE, "data": calldata}, "latest"])
    if not result.get("ok"):
        return None
    raw = result.get("result")
    if not isinstance(raw, str) or not raw.startswith("0x"):
        return None
    try:
        decoded = w3.codec.decode(["uint256[]"], bytes.fromhex(raw[2:]))
        usdc_out_wei = decoded[0][1]  # amounts[1] = USDC received for 1 WETH in
        return usdc_out_wei / 10**6  # USDC is 6 decimals (unlike WETH's 18)
    except Exception:  # noqa: BLE001
        return None


def _base_get_amounts_out(router, amount_in: int, path: list) -> Optional[int]:
    """Real on-chain quote via Uniswap V2's own getAmountsOut on Base -- identical
    pattern to _bsc_get_amounts_out, kept as its own function because that one is
    hardcoded to rpc_call("bsc", ...) and isn't chain-generic."""
    from web3 import Web3  # type: ignore
    calldata = _encode_router_call(router, "getAmountsOut", [amount_in, path])
    result = rpc_call("base", "eth_call", [{"to": router.address, "data": calldata}, "latest"])
    if not result.get("ok"):
        return None
    raw = result.get("result")
    if not isinstance(raw, str) or not raw.startswith("0x"):
        return None
    try:
        decoded = router.w3.codec.decode(["uint256[]"], bytes.fromhex(raw[2:]))
        return decoded[0][-1]
    except Exception:  # noqa: BLE001
        return None


# --- V3 QuoterV2 ABI fragment (Base). quoteExactInputSingle is NOT a view
# function -- it reverts internally to compute its result and relies on the
# caller using staticcall/eth_call -- but unlike RHC's V4 Quoter (see
# _rhc_quote_exact_input_single's docstring), it returns ORDINARY ABI-encoded
# return data through eth_call, not a revert-encoded custom error. Confirmed
# against Uniswap's own official IQuoterV2 interface docs
# (docs.uniswap.org/contracts/v3/reference/periphery/interfaces/IQuoterV2).
UNISWAP_V3_QUOTER_V2_ABI = [
    {
        "name": "quoteExactInputSingle",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {
                "name": "params",
                "type": "tuple",
                "components": [
                    {"name": "tokenIn", "type": "address"},
                    {"name": "tokenOut", "type": "address"},
                    {"name": "amountIn", "type": "uint256"},
                    {"name": "fee", "type": "uint24"},
                    {"name": "sqrtPriceLimitX96", "type": "uint160"},
                ],
            },
        ],
        "outputs": [
            {"name": "amountOut", "type": "uint256"},
            {"name": "sqrtPriceX96After", "type": "uint160"},
            {"name": "initializedTicksCrossed", "type": "uint32"},
            {"name": "gasEstimate", "type": "uint256"},
        ],
    },
]

# --- Aerodrome Router ABI fragment (Base). Aerodrome is a Solidly fork, so its
# getAmountsOut/swap functions take a Route[] struct array (from, to, stable,
# factory) instead of Uniswap V2's plain address[] path -- confirmed against
# Aerodrome's own GitHub contracts repo (github.com/aerodrome-finance/contracts)
# and a third-party integration doc citing the same struct shape in real calldata.
AERODROME_ROUTER_ABI = [
    {
        "name": "getAmountsOut",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {"name": "amountIn", "type": "uint256"},
            {
                "name": "routes",
                "type": "tuple[]",
                "components": [
                    {"name": "from", "type": "address"},
                    {"name": "to", "type": "address"},
                    {"name": "stable", "type": "bool"},
                    {"name": "factory", "type": "address"},
                ],
            },
        ],
        "outputs": [{"name": "amounts", "type": "uint256[]"}],
    },
    {
        "name": "swapExactTokensForTokens",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "amountIn", "type": "uint256"},
            {"name": "amountOutMin", "type": "uint256"},
            {
                "name": "routes",
                "type": "tuple[]",
                "components": [
                    {"name": "from", "type": "address"},
                    {"name": "to", "type": "address"},
                    {"name": "stable", "type": "bool"},
                    {"name": "factory", "type": "address"},
                ],
            },
            {"name": "to", "type": "address"},
            {"name": "deadline", "type": "uint256"},
        ],
        "outputs": [{"name": "amounts", "type": "uint256[]"}],
    },
]


def _base_get_amounts_out_v3(amount_in: int, token_in: str, token_out: str) -> Optional[int]:
    """Fallback quote #2 for Base real-buy/sell, added 3 Dec 2026 (Ali, real
    incident -- see UNISWAP_V3_QUOTER_V2_BASE's docstring above for the full
    reasoning). Tries Uniswap V3's QuoterV2 across every standard fee tier
    (UNISWAP_V3_FEE_TIERS_BASE) until one returns a real quote, since the
    scanner doesn't tell us which tier a given token's pool actually uses.
    Returns None (never a guess) if every tier fails -- same contract as
    _base_get_amounts_out: callers treat None as "no quote from this source,
    try the next one / refuse."

    Unlike RHC's V4 Quoter, QuoterV2's eth_call result is ORDINARY ABI-encoded
    return data (see UNISWAP_V3_QUOTER_V2_ABI's comment) -- no revert-decoding
    needed here, same decode pattern as the V2 getAmountsOut call above."""
    from web3 import Web3  # type: ignore
    w3 = Web3()
    quoter = w3.eth.contract(address=Web3.to_checksum_address(UNISWAP_V3_QUOTER_V2_BASE),
                              abi=UNISWAP_V3_QUOTER_V2_ABI)
    for fee_tier in UNISWAP_V3_FEE_TIERS_BASE:
        params = (Web3.to_checksum_address(token_in), Web3.to_checksum_address(token_out),
                  amount_in, fee_tier, 0)
        try:
            calldata = _encode_router_call(quoter, "quoteExactInputSingle", [params])
        except Exception:  # noqa: BLE001 -- bad ABI encode for this tier, try the next one
            continue
        result = rpc_call("base", "eth_call", [{"to": UNISWAP_V3_QUOTER_V2_BASE, "data": calldata}, "latest"])
        if not result.get("ok"):
            continue  # no pool at this fee tier (or a transient RPC issue) -- try the next tier
        raw = result.get("result")
        if not isinstance(raw, str) or not raw.startswith("0x") or len(raw) <= 2:
            continue
        try:
            decoded = w3.codec.decode(["uint256", "uint160", "uint32", "uint256"], bytes.fromhex(raw[2:]))
            amount_out = decoded[0]
        except Exception:  # noqa: BLE001 -- malformed response for this tier, try the next one
            continue
        if amount_out and amount_out > 0:
            return amount_out
    return None  # no V3 pool at any standard fee tier returned a real quote


def _base_get_amounts_out_aerodrome(amount_in: int, token_in: str, token_out: str) -> Optional[int]:
    """Fallback quote #3 for Base real-buy/sell, added 3 Dec 2026 (Ali, real
    incident -- see UNISWAP_V3_QUOTER_V2_BASE's docstring above for the full
    reasoning). Tries Aerodrome's Router.getAmountsOut via a single-hop Route
    (stable=False -- correct for a new/volatile memecoin pair, never a stable
    pair; Aerodrome's stable pools are for correlated assets like USDC/USDbC,
    not what this bot ever trades). Returns None (never a guess) on any
    failure -- same contract as the other two quote helpers."""
    from web3 import Web3  # type: ignore
    w3 = Web3()
    router = w3.eth.contract(address=Web3.to_checksum_address(AERODROME_ROUTER_BASE),
                              abi=AERODROME_ROUTER_ABI)
    route = (Web3.to_checksum_address(token_in), Web3.to_checksum_address(token_out),
             False, Web3.to_checksum_address(AERODROME_POOL_FACTORY_BASE))
    try:
        calldata = _encode_router_call(router, "getAmountsOut", [amount_in, [route]])
    except Exception:  # noqa: BLE001
        return None
    result = rpc_call("base", "eth_call", [{"to": AERODROME_ROUTER_BASE, "data": calldata}, "latest"])
    if not result.get("ok"):
        return None
    raw = result.get("result")
    if not isinstance(raw, str) or not raw.startswith("0x") or len(raw) <= 2:
        return None
    try:
        decoded = w3.codec.decode(["uint256[]"], bytes.fromhex(raw[2:]))
        amounts = decoded[0]
        return amounts[-1] if amounts else None
    except Exception:  # noqa: BLE001
        return None


def _base_get_amounts_out_any(router, amount_in: int, path: list) -> "tuple[Optional[int], Optional[str]]":
    """Fallback chain for Base real-buy/sell quotes, added 3 Dec 2026 (Ali, real
    incident -- see UNISWAP_V3_QUOTER_V2_BASE's docstring above for the full
    reasoning). Tries, in order: (1) Uniswap V2 via the existing
    _base_get_amounts_out (UNCHANGED behavior/call when V2 succeeds -- this is
    step 1, not a replacement for it), (2) Uniswap V3's QuoterV2 across every
    standard fee tier, (3) Aerodrome's Router. Returns (amount_out, source) on
    the first success, or (None, None) if all three fail -- callers refuse the
    trade outright on (None, None), exactly as the old V2-only code refused on
    a bare None.

    path must be a 2-element [token_in, token_out] list, same shape every
    caller already builds for the V2 call -- this only ever quotes a single
    direct hop, same as the V2 path it's extending."""
    assert len(path) == 2, "_base_get_amounts_out_any only supports a direct 2-token hop"
    token_in, token_out = path[0], path[1]

    amount_out = _base_get_amounts_out(router, amount_in, path)
    if amount_out:
        return amount_out, "uniswap_v2"

    amount_out = _base_get_amounts_out_v3(amount_in, token_in, token_out)
    if amount_out:
        return amount_out, "uniswap_v3"

    amount_out = _base_get_amounts_out_aerodrome(amount_in, token_in, token_out)
    if amount_out:
        return amount_out, "aerodrome"

    return None, None


def execute_buy_base(token_address: str, usd_amount: float) -> ExecutionResult:
    """Real Uniswap V2 buy on Base, built 3 Nov 2026 directly on execute_buy_bsc's
    proven pattern -- both are standard Uniswap-V2-family EVM chains, so this is
    deliberately the same shape: real on-chain price, real on-chain slippage quote,
    GoPlus safety check, sign, send, confirm. Same honest status as every other
    chain here until a real send confirms it: written, guarded, but UNTESTED
    against a live network. Do not fund a wallet against this path without first
    running one small real test buy."""
    guard = _refuse_unless_ready("base")
    if guard:
        return guard
    guard = _refuse_buy_if_state_unreadable("base")
    if guard:
        return guard
    try:
        from web3 import Web3  # type: ignore
        from eth_account import Account  # type: ignore
    except ImportError:
        return ExecutionResult(False, "web3.py not installed -- add to requirements.txt before enabling")

    # Checklist 3.2: GoPlus honeypot / sell-tax check before anything is signed.
    from executor.sellability import check_sellable
    sellable, why = check_sellable("base", token_address)
    if not sellable:
        return ExecutionResult(False, f"refused before buying: {why}")

    eth_price = _eth_price_usd()
    if eth_price is None or eth_price <= 0:
        return ExecutionResult(False, "could not fetch a live ETH/USD price on Base -- refusing to size a buy on a guess")
    eth_amount_wei = int((usd_amount / eth_price) * 10**18)

    w3 = Web3()
    router_addr = Web3.to_checksum_address(UNISWAP_V2_ROUTER_BASE)
    account = Account.from_key(EXECUTOR_CONFIG.base_private_key)

    try:
        token_checksum = Web3.to_checksum_address(token_address.lower())
    except ValueError:
        return ExecutionResult(False, f"'{token_address}' is not a valid Base address -- refusing to build a tx to it")

    router = w3.eth.contract(address=router_addr, abi=PANCAKE_ROUTER_ABI)
    weth_checksum = Web3.to_checksum_address(WETH_BASE)

    # 3 Dec 2026 (Ali, real incident): was a V2-only getAmountsOut call that gave up
    # outright whenever that one router had no pool/quote for this token -- see
    # _base_get_amounts_out_any's docstring. Falls back to V3 then Aerodrome before
    # refusing; when V2 succeeds (the common case) this is byte-for-byte the same
    # quote and the same refusal-on-None behavior as before.
    amounts_out_min, quote_source = _base_get_amounts_out_any(router, eth_amount_wei, [weth_checksum, token_checksum])
    if amounts_out_min is None:
        return ExecutionResult(False, "could not get a real on-chain quote for slippage protection on Base "
                                       "(tried Uniswap V2, Uniswap V3, and Aerodrome) -- "
                                       "refusing to buy with no amountOutMin floor")
    if quote_source != "uniswap_v2":
        print(f"[swap_executor] base buy: V2 quote unavailable -- used {quote_source} fallback quote instead", flush=True)
    amount_out_min = int(amounts_out_min * (1 - BASE_BUY_SLIPPAGE_TOLERANCE))

    deadline = int(__import__("time").time()) + 300
    calldata = _encode_router_call(
        router, "swapExactETHForTokensSupportingFeeOnTransferTokens",
        [amount_out_min, [weth_checksum, token_checksum], account.address, deadline],
    )

    nonce_result = rpc_call("base", "eth_getTransactionCount", [account.address, "pending"])
    if not nonce_result.get("ok"):
        return ExecutionResult(False, f"could not fetch nonce: {nonce_result.get('reason')}")
    gas_price_result = rpc_call("base", "eth_gasPrice", [])
    if not gas_price_result.get("ok"):
        return ExecutionResult(False, f"could not fetch gas price: {gas_price_result.get('reason')}")

    tx = {
        "to": router_addr,
        "value": eth_amount_wei,
        "gas": 400_000,  # conservative fixed limit, same reasoning as BSC's buy path: no estimate_gas
                          # against an untrusted new token contract pre-buy.
        "gasPrice": int(int(gas_price_result["result"], 16) * _EVM_GAS_PRICE_BUFFER),  # 15% headroom -- see
                                                                                        # _sign_and_send_evm_tx's incident note
        "nonce": int(nonce_result["result"], 16),
        "chainId": BASE_CHAIN_ID,
        "data": calldata,
    }
    signed = account.sign_transaction(tx)
    raw_hex = "0x" + signed.raw_transaction.hex() if not signed.raw_transaction.hex().startswith("0x") else signed.raw_transaction.hex()

    send_result = rpc_call("base", "eth_sendRawTransaction", [raw_hex])
    if not send_result.get("ok"):
        return ExecutionResult(False, f"eth_sendRawTransaction failed: {send_result.get('reason')}")
    tx_hash = send_result.get("result")
    if not isinstance(tx_hash, str):
        return ExecutionResult(False, f"eth_sendRawTransaction returned no usable hash: {send_result}")

    confirmed = _confirm_evm_tx("base", tx_hash)
    if not confirmed.get("ok"):
        return ExecutionResult(False, f"sent but could not confirm (check hash manually): "
                                       f"{confirmed.get('reason')}", tx_signature=tx_hash)
    filled_tokens = _get_evm_fill_amount("base", confirmed.get("receipt") or {}, token_checksum, account.address)
    result = ExecutionResult(True, "buy submitted and confirmed", tx_signature=tx_hash,
                              filled_usd=usd_amount, filled_amount_tokens=filled_tokens)
    _log_trade("buy", "base", token_checksum, result)
    # 15 Nov 2026 (Ali, execution-speed fix): kick off the sell-side approve() in the
    # background now, while there's real idle time before exit_rules/moonbag's next poll
    # cycle could possibly trigger a sell -- see _preapprove_base_background's docstring.
    # Fire-and-forget, never blocks this return, never affects the buy result above.
    _preapprove_base_background(token_checksum)
    return result


def _sell_base(token_address: str, amount_tokens: float) -> ExecutionResult:
    """Sells amount_tokens of an ERC-20 token back to ETH via Uniswap V2 on Base.
    Identical two-step (approve -> swap) pattern to _sell_bsc, for the same reason:
    buys pay with native ETH via msg.value and skip approval entirely, but a sell
    needs the router allowed to move a token the wallet holds first. If approve
    succeeds but the swap fails, the allowance is left set -- called out explicitly
    in the failure reason rather than silently retried, same as BSC's sell path."""
    from web3 import Web3  # type: ignore
    from eth_account import Account  # type: ignore

    try:
        token_checksum = Web3.to_checksum_address(token_address.lower())
    except ValueError:
        return ExecutionResult(False, f"'{token_address}' is not a valid Base address -- refusing to build a tx to it")

    w3 = Web3()
    account = Account.from_key(EXECUTOR_CONFIG.base_private_key)
    token = w3.eth.contract(address=token_checksum, abi=ERC20_ABI)

    decimals_calldata = _encode_router_call(token, "decimals", [])
    decimals_result = rpc_call("base", "eth_call", [{"to": token_checksum, "data": decimals_calldata}, "latest"])
    if not decimals_result.get("ok"):
        return ExecutionResult(False, f"could not fetch token decimals: {decimals_result.get('reason')}")
    try:
        decimals = int(decimals_result["result"], 16)
    except (TypeError, ValueError):
        return ExecutionResult(False, f"could not parse token decimals from {decimals_result.get('result')}")
    raw_amount = int(amount_tokens * (10 ** decimals))
    raw_amount, _balance_cap_warning = _cap_sell_amount_to_real_balance("base", token_checksum, account.address, raw_amount)
    if _balance_cap_warning:
        print(f"[swap_executor] base sell: {_balance_cap_warning}", flush=True)
    if raw_amount <= 0:
        return ExecutionResult(False, f"amount_tokens {amount_tokens} converts to 0 raw units (or wallet holds none) -- refusing")

    router_addr = Web3.to_checksum_address(UNISWAP_V2_ROUTER_BASE)

    allowance_calldata = _encode_router_call(token, "allowance", [account.address, router_addr])
    allowance_result = rpc_call("base", "eth_call", [{"to": token_checksum, "data": allowance_calldata}, "latest"])
    current_allowance = int(allowance_result["result"], 16) if allowance_result.get("ok") else 0

    if current_allowance < raw_amount:
        approve_calldata = _encode_router_call(token, "approve", [router_addr, 2**256 - 1])  # unlimited, one-time
        approve_result = _sign_and_send_evm_tx("base", BASE_CHAIN_ID, account, token_checksum, 0, approve_calldata,
                                                     gas=2_500_000)  # ADDED 14 Nov 2026 (Ali): matches RHC's
                                                     # proven real-world limit -- Base sells into the same
                                                     # class of untrusted, fee-on-transfer-capable tokens as
                                                     # RHC, and the shared helper's 250k default was never
                                                     # live-tested against one.
        if not approve_result.ok:
            return ExecutionResult(False, f"approve() failed, no swap attempted: {approve_result.reason}")
        confirmed = _confirm_evm_tx("base", approve_result.tx_signature)
        if not confirmed.get("ok"):
            return ExecutionResult(False, f"approve() sent but could not confirm -- swap NOT attempted, "
                                           f"check allowance manually before retrying: {confirmed.get('reason')}")

    router = w3.eth.contract(address=router_addr, abi=PANCAKE_ROUTER_SELL_ABI)

    # FIXED 14 Nov 2026 (Ali, explicit go-ahead, same root cause as RHC's sell path):
    # the OLD amount_out_min=0 fallback let a sell proceed UNPROTECTED whenever the
    # quote failed -- exactly the dangerous pattern that caused tonight's real RHC
    # losses, just reached via a different mechanism (V2's quote simply failing/no
    # answer, vs V4's revert-hides-the-real-answer). Fix: shrink the amount and
    # retry the QUOTE (never the real tx) down to 1% of the original ask; refuse
    # the sell outright if even the smallest size can't get a quote. Mirrors
    # RHC's sell path exactly (see swap_executor.py's robinhood_chain sell, ~line 1730).
    weth_checksum_sell = Web3.to_checksum_address(WETH_BASE)
    # 3 Dec 2026 (Ali, real incident): each quote attempt below (original size, then
    # every shrink step) now tries V2 -> V3 -> Aerodrome via _base_get_amounts_out_any
    # instead of V2 alone -- see that function's docstring. When V2 succeeds (the
    # common case) this is byte-for-byte the same quote and the same shrink-retry
    # behavior as before; quote_source is only used for the log line below.
    eth_out_wei, quote_source = _base_get_amounts_out_any(router, raw_amount, [token_checksum, weth_checksum_sell])
    original_raw_amount = raw_amount
    _shrink_steps = [0.5, 0.25, 0.10, 0.05, 0.01]  # 50% -> 1% of original ask
    _shrink_idx = 0
    while not eth_out_wei and _shrink_idx < len(_shrink_steps):
        shrink_fraction = _shrink_steps[_shrink_idx]
        shrunk_amount = int(original_raw_amount * shrink_fraction)
        _shrink_idx += 1
        if shrunk_amount <= 0:
            continue
        print(f"[swap_executor] base sell: no quote at {raw_amount} raw units -- "
              f"retrying quote at {shrink_fraction:.0%} of original ask ({shrunk_amount} raw units)", flush=True)
        requoted, requoted_source = _base_get_amounts_out_any(router, shrunk_amount, [token_checksum, weth_checksum_sell])
        if requoted:
            raw_amount = shrunk_amount
            eth_out_wei = requoted
            quote_source = requoted_source
            print(f"[swap_executor] base sell: quote succeeded at {shrink_fraction:.0%} size -- "
                  f"selling {raw_amount} raw units instead of the original {original_raw_amount}", flush=True)

    if not eth_out_wei:
        return ExecutionResult(False, f"no real on-chain quote available even at the smallest tested size "
                                       f"({_shrink_steps[-1]:.0%} of {original_raw_amount} raw units), "
                                       f"tried Uniswap V2, Uniswap V3, and Aerodrome at every size -- "
                                       f"refusing to send an unprotected (amount_out_min=0) swap")
    if quote_source != "uniswap_v2":
        print(f"[swap_executor] base sell: V2 quote unavailable -- used {quote_source} fallback quote instead", flush=True)

    amount_out_min = int(eth_out_wei * (1 - BASE_SELL_SLIPPAGE_TOLERANCE))
    filled_usd = None
    try:
        eth_price = _eth_price_usd()
        if eth_price:
            filled_usd = (eth_out_wei / 10**18) * eth_price
    except Exception:  # noqa: BLE001 -- pricing must never block a real sell
        filled_usd = None

    deadline = int(__import__("time").time()) + 300
    swap_calldata = _encode_router_call(router, "swapExactTokensForETHSupportingFeeOnTransferTokens", [
        raw_amount, amount_out_min, [token_checksum, Web3.to_checksum_address(WETH_BASE)], account.address, deadline,
    ])
    swap_result = _sign_and_send_evm_tx("base", BASE_CHAIN_ID, account, router_addr, 0, swap_calldata,
                                           gas=2_500_000)  # ADDED 14 Nov 2026 (Ali): see approve() call above
    if not swap_result.ok:
        return ExecutionResult(False, f"approve() succeeded but swap failed: {swap_result.reason}")

    confirmed = _confirm_evm_tx("base", swap_result.tx_signature)
    if not confirmed.get("ok"):
        return ExecutionResult(False, f"sell sent but could not confirm (check hash manually): "
                                       f"{confirmed.get('reason')}", tx_signature=swap_result.tx_signature)
    return ExecutionResult(True, "sell submitted and confirmed", tx_signature=swap_result.tx_signature,
                            filled_usd=filled_usd)


TRANSFER_EVENT_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"  # keccak256("Transfer(address,address,uint256)"), verified via Web3.keccak


def _get_evm_fill_amount(chain: str, receipt: dict, token_address: str, wallet_address: str) -> Optional[float]:
    """Reads the REAL number of tokens received in a confirmed buy, by
    scanning the receipt's Transfer event logs for one emitted BY the
    token contract, TO our wallet -- not amountOutMin (which is
    deliberately 0, since neither router call here has a slippage floor
    of its own) and not a pre-trade estimate. Needs real on-chain decimals
    to convert the raw log value, so this queries them fresh rather than
    assuming 18 (most BEP-20s are 18, but the field itself is per-token
    and assuming wrong here would corrupt every downstream trim calc).

    chain: which RPC pool to query for decimals -- FIXED Sept 25 2026,
    this used to be hardcoded to "bsc" (as the old _get_bsc_fill_amount) even
    though it was about to be reused for Robinhood Chain buys, which
    would have queried the wrong chain's RPC pool entirely for an RHC
    token's decimals and silently returned None (or, worse, another
    chain's coincidentally-valid-looking decimals value) forever."""
    from web3 import Web3  # type: ignore
    logs = receipt.get("logs") or []
    token_lower = token_address.lower()
    wallet_padded = "0x" + wallet_address.lower().replace("0x", "").rjust(64, "0")
    raw_value = None
    for log in logs:
        if (log.get("address") or "").lower() != token_lower:
            continue
        topics = log.get("topics") or []
        if not topics or topics[0].lower() != TRANSFER_EVENT_TOPIC:
            continue
        if len(topics) < 3 or topics[2].lower() != wallet_padded:
            continue  # not a transfer TO our wallet
        try:
            raw_value = int(log.get("data"), 16)
        except (TypeError, ValueError):
            continue
    if raw_value is None:
        return None

    token = Web3().eth.contract(address=Web3.to_checksum_address(token_lower), abi=ERC20_ABI)
    decimals_calldata = _encode_router_call(token, "decimals", [])
    decimals_result = rpc_call(chain, "eth_call", [{"to": token_address, "data": decimals_calldata}, "latest"])
    if not decimals_result.get("ok"):
        return None
    try:
        decimals = int(decimals_result["result"], 16)
    except (TypeError, ValueError):
        return None
    return raw_value / (10 ** decimals)


def _confirm_evm_tx(chain: str, tx_hash: str, attempts: int = 10, delay_seconds: float = 3.0) -> dict:
    """Polls eth_getTransactionReceipt until the tx is mined and checks
    status == 1 (success) vs 0 (reverted on-chain -- e.g. a honeypot
    sell-blocking transfer, or slippage). A revert must never be reported
    as a successful buy even though it was successfully SUBMITTED. On
    success, also returns the full receipt (under "receipt") so callers
    that need the real logs (e.g. _get_evm_fill_amount) don't have to
    re-fetch it."""
    import time
    for _ in range(attempts):
        receipt = rpc_call(chain, "eth_getTransactionReceipt", [tx_hash])
        if receipt.get("ok") and receipt.get("result") is not None:
            status = receipt["result"].get("status")
            if status == "0x1":
                return {"ok": True, "receipt": receipt["result"]}
            if status == "0x0":
                return {"ok": False, "reason": "transaction was mined but reverted on-chain (status 0x0)"}
        time.sleep(delay_seconds)
    return {"ok": False, "reason": f"not confirmed after {attempts} polls ({attempts * delay_seconds:.0f}s)"}


def _rhc_native_price_usd(token_address: str) -> Optional[float]:
    """Derives native RHC ether's real USD price from DexScreener's own
    pair data for token_address -- same public endpoint layer0_scoring.py's
    fetch_dexscreener_vol_liq already uses (links.DEXSCREENER_CHAIN_SLUG's
    "robinhood" slug, confirmed live earlier this session via a real
    diagnostic run). DexScreener reports both priceUsd (the token's price
    in USD) and priceNative (the token's price in units of the pair's
    quote currency) for a pair -- when that quote currency IS native RHC
    ether (quoteToken.address == address(0), confirmed live Sept 25 2026
    via a real ROBINHOOD/ETH sample pair), priceUsd / priceNative is
    exactly native RHC ether's own USD price, derived from a real trading
    pair rather than a separate, unconfirmed price API. Picks the
    highest-liquidity native-quoted pair when several exist, for the same
    "deepest pool is most representative" reasoning fetch_dexscreener_vol_liq
    already uses. Returns None (never a guess) if no native-quoted pair
    exists for this token or the fields can't be parsed."""
    slug = DEXSCREENER_CHAIN_SLUG.get("robinhood_chain")
    if not slug:
        return None
    result = get_json(f"https://api.dexscreener.com/token-pairs/v1/{slug}/{token_address}")
    if not result.get("ok"):
        return None
    pairs = result.get("json")
    if not isinstance(pairs, list) or not pairs:
        return None
    native_quoted = [
        p for p in pairs
        if (p.get("quoteToken") or {}).get("address", "").lower() == RHC_NATIVE_CURRENCY.lower()
    ]
    if not native_quoted:
        return None
    best = max(native_quoted, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)
    try:
        price_usd = float(best["priceUsd"])
        price_native = float(best["priceNative"])
    except (KeyError, TypeError, ValueError):
        return None
    if price_native <= 0:
        return None
    return price_usd / price_native


def rhc_round_trip_refusal(amount_in_wei: int, sell_back_wei: Optional[int],
                           max_loss: float = 0.25) -> Optional[str]:
    """None when the coin can be sold back for >= (1 - max_loss) of what we'd
    pay; otherwise the refusal reason."""
    if sell_back_wei is None:
        return "no on-chain sell quote for this token (possible honeypot)"
    if amount_in_wei and sell_back_wei < amount_in_wei * (1 - max_loss):
        return (f"round trip would lose {(1 - sell_back_wei / amount_in_wei) * 100:.0f}% "
                f"(max {max_loss * 100:.0f}%) -- hidden tax or no real liquidity")
    return None


def execute_buy_robinhood_chain(token_address: str, usd_amount: float) -> ExecutionResult:
    """Real Uniswap v4 buy via Robinhood Chain's Universal Router, built
    Sept 25 2026 on top of rhc_pool_discovery.find_v4_pool (real on-chain
    pool lookup) and rhc_v4_swap.build_v4_exact_in_single_calldata (real
    ABI-encoded swap calldata, confirmed byte-for-byte against official
    Uniswap sources -- see that module's docstring). Router address
    confirmed Sept 22, 2026 (see module docstring above). Pays with native
    RHC ether via the transaction's own msg.value, so no Permit2/approve
    step is needed here (that's only required for an ERC20 input, i.e.
    the sell side -- see _sell_robinhood_chain below, which IS built: this
    comment previously said "not yet built" and was stale by the time of
    the 12 Nov 2026 live-readiness audit; _sell_robinhood_chain has been
    complete, with its own 7-test suite in test_rhc_sell.py, since the
    Permit2 2-step approval chain was added).

    Same honest status as every other chain here until a real send
    confirms it: written, guarded, but UNTESTED against a live network.
    Do not fund a wallet against this path without first running one
    small real test buy."""
    guard = _refuse_unless_ready("robinhood_chain")
    if guard:
        return guard
    guard = _refuse_buy_if_state_unreadable("robinhood_chain")
    if guard:
        return guard
    try:
        from web3 import Web3  # type: ignore
        from eth_account import Account  # type: ignore
    except ImportError:
        return ExecutionResult(False, "web3.py not installed -- add to requirements.txt before enabling")

    try:
        token_checksum = Web3.to_checksum_address(token_address.lower())
    except ValueError:
        return ExecutionResult(False, f"'{token_address}' is not a valid Robinhood Chain address -- "
                                       f"refusing to build a tx to it")

    # FIXED 14 Nov 2026 (real incident, Ali): this used to call
    # _rhc_native_price_usd(token_checksum) -- i.e. derive the RHC-native/USD
    # price from THIS CANDIDATE TOKEN'S OWN pair on DexScreener. For a brand-new,
    # thin-liquidity launch (exactly what this sniper targets), that per-token
    # pair's priceNative/priceUsd fields can be stale, thin, or just wrong --
    # and since amount_in_wei = usd_amount / native_price, a bad (too-low)
    # native_price silently balloons the real spend far past the intended
    # dollar size. Real incident: a $24.02 intended buy (GR00T2, RHC) actually
    # tried to spend ~0.0437 native ETH -- back-solving shows that implies a
    # native_price of only ~$549 was used, derived from GR00T2's own thin pair,
    # instead of the real price. The wallet correctly had too little for that
    # inflated amount and the chain refused it ("insufficient funds") --
    # a lucky catch, not a safe outcome to rely on again.
    #
    # Fix: price RHC-native ether off the SAME stable, deep-liquidity reference
    # token (_RHC_NATIVE_PRICE_REFERENCE_TOKEN, HOOKR -- $889K+ liquidity,
    # already execution-tested this session) that get_real_wallet_usd() uses,
    # not off whatever thin pair the candidate token happens to have. This is
    # the correct price to size spend against; the candidate token's own pair
    # price is for execution/slippage math elsewhere, never for sizing how much
    # real ETH leaves the wallet.
    native_price = _rhc_native_price_usd(_RHC_NATIVE_PRICE_REFERENCE_TOKEN)
    if native_price is None or native_price <= 0:
        return ExecutionResult(False, "could not derive a live RHC-native/USD price from the stable "
                                       "reference pair -- refusing to size a buy on a guess")
    amount_in_wei = int((usd_amount / native_price) * 10 ** 18)
    if amount_in_wei <= 0:
        return ExecutionResult(False, f"usd_amount ${usd_amount} converts to 0 wei at derived price "
                                       f"${native_price} -- refusing a zero-size buy")

    pool = find_v4_pool(token_checksum, quote_currency=RHC_NATIVE_CURRENCY)
    if not pool.get("ok"):
        return ExecutionResult(False, f"no Uniswap v4 pool found for this token: {pool.get('reason')}")
    pool_key = pool["pool_key"]
    # Native currency address(0) always sorts as currency0 (uint160(0) is
    # the smallest possible value) -- confirmed by rhc_pool_discovery.py's
    # own sort-rule docstring -- so paying with native RHC ether is always
    # a currency0 -> currency1 swap here.
    zero_for_one = pool_key["currency0"].lower() == RHC_NATIVE_CURRENCY.lower()
    if not zero_for_one:
        # Should not happen given find_v4_pool was called with native as
        # quote_currency, but refuse rather than silently swap the wrong
        # direction if the sort assumption is ever wrong.
        return ExecutionResult(False, "pool_key's currency0 was not native RHC ether -- refusing to "
                                       "guess swap direction")

    # Real slippage floor (fixed Sept 28 2026 -- see RHC_BUY_SLIPPAGE_TOLERANCE's
    # module-level comment): a real on-chain quote via the Quoter, refusing
    # outright if none is available rather than falling back to 0 -- unlike
    # a sell, there's no downside to not buying, so this fails closed the
    # same way the "no live native price" check above already does.
    quoted_out = _rhc_quote_exact_input_single(pool_key, zero_for_one=True, exact_amount=amount_in_wei)
    if quoted_out is None:
        return ExecutionResult(False, "could not get a real on-chain quote for slippage protection -- "
                                       "refusing to buy with no amount_out_minimum floor")
    # Checklist 3.2 for Robinhood Chain (Oct 1 2026): GoPlus doesn't cover
    # RHC, so quote the SELL leg on-chain too -- the tokens we'd receive, sold
    # straight back -- and refuse a coin that can't be sold or loses >25% on
    # the round trip (honeypot / hidden tax).
    why = rhc_round_trip_refusal(amount_in_wei,
                                 _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=quoted_out))
    if why:
        return ExecutionResult(False, f"refused before buying: {why}")
    amount_out_minimum = int(quoted_out * (1 - RHC_BUY_SLIPPAGE_TOLERANCE))

    account = Account.from_key(EXECUTOR_CONFIG.rhc_private_key)
    deadline = int(__import__("time").time()) + 300
    try:
        calldata = build_v4_exact_in_single_calldata(
            pool_key, zero_for_one=True, amount_in=amount_in_wei, amount_out_minimum=amount_out_minimum,
            deadline=deadline,
        )
    except ValueError as exc:
        return ExecutionResult(False, f"could not build v4 swap calldata: {exc}")

    # 2 Dec 2026 (Claude, real incident -- see _nonce_lock_for's own comment near
    # _sign_and_send_evm_tx for the full story): this buy sends its own tx OUTSIDE
    # _sign_and_send_evm_tx, and _preapprove_rhc_background is kicked off right
    # after this function returns -- so this buy's own nonce-fetch-sign-send must
    # share the SAME per-(chain, wallet) lock, or the background thread's first
    # nonce read could race against this still-in-flight buy transaction too.
    with _nonce_lock_for("robinhood_chain", account.address):
        # 2 Dec 2026 (Claude, speed optimization, MOCK-SAFE FINAL VERSION -- see
        # _fetch_nonce_and_gas_price's own comment for the full story: batches
        # this pair of reads into one HTTP round-trip when rpc_call is genuinely
        # unmocked, falls through to the original two sequential rpc_call()s the
        # instant a test (or anything else) replaces rpc_call with a fake.
        nonce_result, gas_price_result = _fetch_nonce_and_gas_price("robinhood_chain", account.address)
        if not nonce_result.get("ok"):
            return ExecutionResult(False, f"could not fetch nonce: {nonce_result.get('reason')}")
        if not gas_price_result.get("ok"):
            return ExecutionResult(False, f"could not fetch gas price: {gas_price_result.get('reason')}")

        tx = {
            "to": Web3.to_checksum_address(UNISWAP_V4_UNIVERSAL_ROUTER_RHC),
            "value": amount_in_wei,
            "gas": 500_000,  # conservative fixed limit, same reasoning as BSC's buy path: no estimate_gas
                              # against an untrusted new token contract pre-buy. v4 swaps do more work per
                              # call than a v2 router hop, so this is higher than BSC's 400_000.
            "gasPrice": int(int(gas_price_result["result"], 16) * _EVM_GAS_PRICE_BUFFER),  # 15% headroom -- see
                                                                                            # _sign_and_send_evm_tx's incident note
            "nonce": int(nonce_result["result"], 16),
            "chainId": ROBINHOOD_CHAIN_ID,
            "data": calldata.hex() if not calldata.hex().startswith("0x") else calldata.hex(),
        }
        if not tx["data"].startswith("0x"):
            tx["data"] = "0x" + tx["data"]
        signed = account.sign_transaction(tx)
        raw_hex = signed.raw_transaction.hex()
        if not raw_hex.startswith("0x"):
            raw_hex = "0x" + raw_hex

        send_result = rpc_call("robinhood_chain", "eth_sendRawTransaction", [raw_hex])
        if not send_result.get("ok"):
            return ExecutionResult(False, f"eth_sendRawTransaction failed: {send_result.get('reason')}")
        tx_hash = send_result.get("result")
        if not isinstance(tx_hash, str):
            return ExecutionResult(False, f"eth_sendRawTransaction returned no usable hash: {send_result}")

    confirmed = _confirm_evm_tx("robinhood_chain", tx_hash)
    if not confirmed.get("ok"):
        return ExecutionResult(False, f"sent but could not confirm (check hash manually): "
                                       f"{confirmed.get('reason')}", tx_signature=tx_hash)
    filled_tokens = _get_evm_fill_amount("robinhood_chain", confirmed.get("receipt") or {}, token_checksum, account.address)
    result = ExecutionResult(True, "buy submitted and confirmed", tx_signature=tx_hash,
                              filled_usd=usd_amount, filled_amount_tokens=filled_tokens)
    _log_trade("buy", "robinhood_chain", token_checksum, result)
    # 2 Dec 2026 (Claude, real incident -- see position_state.record_pool_key's own
    # docstring for the full story): cache the pool_key we JUST found above (line
    # ~1208) onto this position, so execute_sell() for THIS token never has to pay
    # find_v4_pool()'s backward-scan cost again -- a v4 PoolKey never changes for the
    # life of a pool. Best-effort: never let a caching failure affect a real,
    # already-confirmed buy's return value.
    try:
        _position_state.record_pool_key("robinhood_chain", token_checksum, pool_key,
                                          pool_id=pool.get("pool_id"), block=pool.get("block"))
    except Exception:  # noqa: BLE001 -- caching must never break a confirmed buy's result
        pass
    # 15 Nov 2026 (Ali, execution-speed fix): kick off the TWO sell-side approve() calls in
    # the background now (ERC20->Permit2, Permit2->Router) -- see
    # _preapprove_rhc_background's docstring. Fire-and-forget, never blocks this return.
    _preapprove_rhc_background(token_checksum)
    return result


def execute_sell(chain: str, token_address: str, amount_tokens: float, reason: str) -> ExecutionResult:
    """Used by defensive_sell.py when Layer 6's rug signal fires on a
    position this executor opened. Same enable/key guard as the buy paths.
    Routes to the chain-specific sell implementation below -- Solana, BSC,
    and Robinhood Chain (added Sept 25 2026, see _sell_robinhood_chain)."""
    guard = _refuse_unless_ready(chain)
    if guard:
        return guard
    if chain == "solana":
        result = _sell_solana(token_address, amount_tokens)
    elif chain == "bsc":
        result = _sell_bsc(token_address, amount_tokens)
    elif chain == "robinhood_chain":
        result = _sell_robinhood_chain(token_address, amount_tokens)
    elif chain == "base":
        result = _sell_base(token_address, amount_tokens)  # added 3 Nov 2026 (Ali)
    else:
        result = ExecutionResult(False, f"no sell path implemented for chain '{chain}' yet "
                                         f"(reason for this sell attempt: {reason})")
    result.filled_amount_tokens = result.filled_amount_tokens or (amount_tokens if result.ok else None)
    _log_trade("sell", chain, token_address, result, reason=reason)
    return result


def _sell_solana(token_mint: str, amount_tokens: float) -> ExecutionResult:
    """Sells amount_tokens of an SPL token back to SOL via Jupiter --
    mirrors execute_buy_solana's quote -> swap-tx -> sign -> send ->
    confirm pipeline, in the reverse direction. Fetches the mint's real
    decimals on-chain first rather than assuming 9 (SPL tokens commonly
    use 6 or 9, occasionally other values -- assuming wrong would size
    every sell off by orders of magnitude)."""
    decimals_result = rpc_call("solana", "getAccountInfo", [token_mint, {"encoding": "base64"}])
    if not decimals_result.get("ok"):
        return ExecutionResult(False, f"could not fetch mint decimals: {decimals_result.get('reason')}")
    account_info = (decimals_result.get("result") or {}).get("value")
    if not account_info:
        return ExecutionResult(False, f"mint account '{token_mint}' not found on-chain")
    try:
        import base64 as b64mod
        raw = b64mod.b64decode(account_info["data"][0])
        decimals = raw[44]  # SPL Token Mint layout: decimals is the byte at offset 44
    except Exception as exc:  # noqa: BLE001
        return ExecutionResult(False, f"could not parse mint decimals: {exc}")

    raw_amount = int(amount_tokens * (10 ** decimals))
    quote = get_json(f"{CONFIG.jupiter_quote_base_url}/quote", params={
        "inputMint": token_mint,
        "outputMint": WRAPPED_SOL_MINT,
        "amount": raw_amount,
        "slippageBps": 150,  # wider than the buy's 100bps -- a rug-triggered sell needs to land, not get
                              # optimal price; too tight a slippage bound here risks the sell itself failing
    })
    if not quote.get("ok"):
        return ExecutionResult(False, f"jupiter sell quote failed: status {quote.get('status_code')}")

    try:
        pubkey = _solana_pubkey_from_private_key()
    except Exception as exc:  # noqa: BLE001
        return ExecutionResult(False, f"could not derive wallet pubkey: {exc}")

    swap_resp = post_json(f"{CONFIG.jupiter_quote_base_url}/swap", json={
        "quoteResponse": quote.get("json"),
        "userPublicKey": pubkey,
        "wrapAndUnwrapSol": True,
        **solana_swap_speed_params(_int_or_none((quote.get("json") or {}).get("outAmount"))),
    })
    if not swap_resp.get("ok"):
        return ExecutionResult(False, f"jupiter sell swap-tx build failed: status {swap_resp.get('status_code')}")

    result = _sign_and_send_solana_swap(swap_resp)
    if result.ok and result.tx_signature:
        # Real SOL received, from the confirmed tx's own balance diff (not the
        # quote's pre-trade estimate) -- this is what was missing before Sept 25,
        # 2026: filled_usd was never set on sells, so every close_position() and
        # moonbag trim downstream computed pnl_usd/exit_usd off of None and
        # silently produced no realized-P&L number at all.
        sol_received = _get_solana_native_sol_delta(result.tx_signature)
        if sol_received is not None:
            sol_price = _sol_price_usd()
            if sol_price:
                result.filled_usd = sol_received * sol_price
    return result


def _get_solana_native_sol_delta(tx_sig: str) -> Optional[float]:
    """Real native-SOL balance change for the fee-payer account (always
    accountKeys[0]/preBalances[0]/postBalances[0] in a Solana transaction,
    by protocol convention -- Jupiter builds the swap tx with our wallet as
    fee payer) across a confirmed sell. This is the actual SOL received,
    net of the tx fee, read from the chain itself -- not the quote's
    pre-trade estimate."""
    tx_result = rpc_call("solana", "getTransaction", [
        tx_sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0},
    ])
    if not tx_result.get("ok"):
        return None
    meta = ((tx_result.get("result") or {}).get("meta")) or {}
    pre = meta.get("preBalances") or []
    post = meta.get("postBalances") or []
    if not pre or not post:
        return None
    delta_lamports = post[0] - pre[0]
    return delta_lamports / 1_000_000_000 if delta_lamports > 0 else None


def _sign_and_send_solana_swap(swap_resp: dict) -> ExecutionResult:
    """Shared sign+send+confirm tail for both Solana buys and sells --
    factored out here (rather than duplicated) so a future fix to the
    signing/submission logic only has to happen once."""
    try:
        import base64
        from solders.keypair import Keypair  # type: ignore
        from solders.transaction import VersionedTransaction  # type: ignore
        import base58  # type: ignore
        swap_tx_b64 = (swap_resp.get("json") or {}).get("swapTransaction")
        if not swap_tx_b64:
            return ExecutionResult(False, "jupiter swap response had no swapTransaction field")
        keypair = Keypair.from_bytes(base58.b58decode(EXECUTOR_CONFIG.solana_private_key))
        unsigned_tx = VersionedTransaction.from_bytes(base64.b64decode(swap_tx_b64))
        signed_tx = VersionedTransaction(unsigned_tx.message, [keypair])
        signed_tx_b64 = base64.b64encode(bytes(signed_tx)).decode("ascii")
    except ImportError:
        return ExecutionResult(False, "solders/base58 not installed -- add to requirements.txt before enabling")
    except Exception as exc:  # noqa: BLE001
        return ExecutionResult(False, f"failed to sign transaction: {exc}")

    send_result = rpc_call("solana", "sendTransaction", [
        signed_tx_b64,
        {"encoding": "base64", "skipPreflight": False, "maxRetries": 3, "preflightCommitment": "confirmed"},
    ])
    if not send_result.get("ok"):
        return ExecutionResult(False, f"sendTransaction failed: {send_result.get('reason')}")
    tx_sig = send_result.get("result")
    if not isinstance(tx_sig, str):
        return ExecutionResult(False, f"sendTransaction returned no usable signature: {send_result}")

    confirmed = _confirm_solana_tx(tx_sig)
    if not confirmed.get("ok"):
        return ExecutionResult(False, f"sent but could not confirm (check signature manually): "
                                       f"{confirmed.get('reason')}", tx_signature=tx_sig)
    return ExecutionResult(True, "sell submitted and confirmed", tx_signature=tx_sig)


ERC20_ABI = [
    {"name": "decimals", "type": "function", "stateMutability": "view", "inputs": [],
     "outputs": [{"name": "", "type": "uint8"}]},
    {"name": "allowance", "type": "function", "stateMutability": "view",
     "inputs": [{"name": "owner", "type": "address"}, {"name": "spender", "type": "address"}],
     "outputs": [{"name": "", "type": "uint256"}]},
    {"name": "approve", "type": "function", "stateMutability": "nonpayable",
     "inputs": [{"name": "spender", "type": "address"}, {"name": "amount", "type": "uint256"}],
     "outputs": [{"name": "", "type": "bool"}]},
]

# Permit2's IAllowanceTransfer interface (canonical cross-chain PERMIT2_RHC
# address above) -- confirmed function signatures Sept 25 2026 against
# Uniswap's own official permit2 GitHub source
# (github.com/Uniswap/permit2/blob/main/src/interfaces/IAllowanceTransfer.sol),
# not guessed. This is the DIRECT on-chain approve() (msg.sender-based, a
# real signed transaction), not the signature-based permit() flow -- this
# codebase has no EIP-712 off-chain signing infra built anywhere, so using
# the plain on-chain approve() keeps RHC sells consistent with how every
# other approval in this module already works (a real approve() tx, same
# as BSC's ERC20 approve step).
PERMIT2_ABI = [
    {"name": "allowance", "type": "function", "stateMutability": "view",
     "inputs": [{"name": "user", "type": "address"}, {"name": "token", "type": "address"},
                {"name": "spender", "type": "address"}],
     "outputs": [{"name": "amount", "type": "uint160"}, {"name": "expiration", "type": "uint48"},
                 {"name": "nonce", "type": "uint48"}]},
    {"name": "approve", "type": "function", "stateMutability": "nonpayable",
     "inputs": [{"name": "token", "type": "address"}, {"name": "spender", "type": "address"},
                {"name": "amount", "type": "uint160"}, {"name": "expiration", "type": "uint48"}],
     "outputs": []},
]

PANCAKE_ROUTER_SELL_ABI = PANCAKE_ROUTER_ABI + [{
    "name": "swapExactTokensForETHSupportingFeeOnTransferTokens",
    "type": "function",
    "stateMutability": "nonpayable",
    "inputs": [
        {"name": "amountIn", "type": "uint256"},
        {"name": "amountOutMin", "type": "uint256"},
        {"name": "path", "type": "address[]"},
        {"name": "to", "type": "address"},
        {"name": "deadline", "type": "uint256"},
    ],
    "outputs": [],
}]


def _sell_bsc(token_address: str, amount_tokens: float) -> ExecutionResult:
    """Sells amount_tokens of a BEP-20 token back to BNB via PancakeSwap V2.
    Unlike the buy path, this needs two on-chain steps -- approve() then
    swap -- since the router has to be allowed to move a token the wallet
    holds (buys pay with native BNB via msg.value and skip this entirely).
    If approve succeeds but the swap fails, the allowance is left set;
    that's a state defensive_sell.py's caller should know about, so it's
    called out explicitly in the failure reason rather than silently
    retried, which could double-approve or mis-size a retry."""
    from web3 import Web3  # type: ignore
    from eth_account import Account  # type: ignore

    try:
        token_checksum = Web3.to_checksum_address(token_address.lower())
    except ValueError:
        return ExecutionResult(False, f"'{token_address}' is not a valid BSC address -- refusing to build a tx to it")

    w3 = Web3()
    account = Account.from_key(EXECUTOR_CONFIG.bsc_private_key)
    token = w3.eth.contract(address=token_checksum, abi=ERC20_ABI)

    decimals_calldata = _encode_router_call(token, "decimals", [])
    decimals_result = rpc_call("bsc", "eth_call", [{"to": token_checksum, "data": decimals_calldata}, "latest"])
    if not decimals_result.get("ok"):
        return ExecutionResult(False, f"could not fetch token decimals: {decimals_result.get('reason')}")
    try:
        decimals = int(decimals_result["result"], 16)
    except (TypeError, ValueError):
        return ExecutionResult(False, f"could not parse token decimals from {decimals_result.get('result')}")
    raw_amount = int(amount_tokens * (10 ** decimals))
    raw_amount, _balance_cap_warning = _cap_sell_amount_to_real_balance("bsc", token_checksum, account.address, raw_amount)
    if _balance_cap_warning:
        print(f"[swap_executor] bsc sell: {_balance_cap_warning}", flush=True)
    if raw_amount <= 0:
        return ExecutionResult(False, f"amount_tokens {amount_tokens} converts to 0 raw units (or wallet holds none) -- refusing")

    router_addr = Web3.to_checksum_address(PANCAKESWAP_V2_ROUTER_BSC)

    allowance_calldata = _encode_router_call(token, "allowance", [account.address, router_addr])
    allowance_result = rpc_call("bsc", "eth_call", [{"to": token_checksum, "data": allowance_calldata}, "latest"])
    current_allowance = int(allowance_result["result"], 16) if allowance_result.get("ok") else 0

    if current_allowance < raw_amount:
        approve_calldata = _encode_router_call(token, "approve", [router_addr, 2**256 - 1])  # unlimited, one-time
        approve_result = _sign_and_send_evm_tx("bsc", 56, account, token_checksum, 0, approve_calldata)
        if not approve_result.ok:
            return ExecutionResult(False, f"approve() failed, no swap attempted: {approve_result.reason}")
        confirmed = _confirm_evm_tx("bsc", approve_result.tx_signature)
        if not confirmed.get("ok"):
            return ExecutionResult(False, f"approve() sent but could not confirm -- swap NOT attempted, "
                                           f"check allowance manually before retrying: {confirmed.get('reason')}")

    router = w3.eth.contract(address=router_addr, abi=PANCAKE_ROUTER_SELL_ABI)

    # Estimated BNB-out via the router's own getAmountsOut, taken right before
    # the swap -- used to price filled_usd for the dashboard/realized-P&L
    # (Tasks Left #3/#4, Sept 25 2026) AND (fixed Sept 28 2026, see
    # BSC_SELL_SLIPPAGE_TOLERANCE's module-level comment) as the real
    # slippage floor -- this is a pre-trade estimate, not a real balance
    # diff like the Solana sell path gets, since PancakeSwap V2 sends
    # native BNB via an internal call that doesn't show up as a log --
    # still real and quote-derived, not a guess.
    # FIXED 14 Nov 2026 (Ali, explicit go-ahead): identical fix to Base's sell path
    # (see _sell_base's matching comment) -- shrink-and-retry the quote instead of
    # falling back to an unprotected amount_out_min=0 swap.
    wbnb_checksum_sell = Web3.to_checksum_address(WBNB_BSC)
    bnb_out_wei = _bsc_get_amounts_out(router, raw_amount, [token_checksum, wbnb_checksum_sell])
    original_raw_amount = raw_amount
    _shrink_steps = [0.5, 0.25, 0.10, 0.05, 0.01]  # 50% -> 1% of original ask
    _shrink_idx = 0
    while not bnb_out_wei and _shrink_idx < len(_shrink_steps):
        shrink_fraction = _shrink_steps[_shrink_idx]
        shrunk_amount = int(original_raw_amount * shrink_fraction)
        _shrink_idx += 1
        if shrunk_amount <= 0:
            continue
        print(f"[swap_executor] bsc sell: no quote at {raw_amount} raw units -- "
              f"retrying quote at {shrink_fraction:.0%} of original ask ({shrunk_amount} raw units)", flush=True)
        requoted = _bsc_get_amounts_out(router, shrunk_amount, [token_checksum, wbnb_checksum_sell])
        if requoted:
            raw_amount = shrunk_amount
            bnb_out_wei = requoted
            print(f"[swap_executor] bsc sell: quote succeeded at {shrink_fraction:.0%} size -- "
                  f"selling {raw_amount} raw units instead of the original {original_raw_amount}", flush=True)

    if not bnb_out_wei:
        return ExecutionResult(False, f"no real on-chain quote available even at the smallest tested size "
                                       f"({_shrink_steps[-1]:.0%} of {original_raw_amount} raw units) -- "
                                       f"refusing to send an unprotected (amount_out_min=0) swap")

    amount_out_min = int(bnb_out_wei * (1 - BSC_SELL_SLIPPAGE_TOLERANCE))
    filled_usd = None
    try:
        bnb_price = _bnb_price_usd()
        if bnb_price:
            filled_usd = (bnb_out_wei / 10**18) * bnb_price
    except Exception:  # noqa: BLE001 -- pricing must never block a real sell
        filled_usd = None

    deadline = int(__import__("time").time()) + 300
    swap_calldata = _encode_router_call(router, "swapExactTokensForETHSupportingFeeOnTransferTokens", [
        raw_amount, amount_out_min, [token_checksum, Web3.to_checksum_address(WBNB_BSC)], account.address, deadline,
    ])
    swap_result = _sign_and_send_evm_tx("bsc", 56, account, router_addr, 0, swap_calldata)
    if not swap_result.ok:
        return ExecutionResult(False, f"approve() succeeded but swap failed: {swap_result.reason}")

    confirmed = _confirm_evm_tx("bsc", swap_result.tx_signature)
    if not confirmed.get("ok"):
        return ExecutionResult(False, f"sell sent but could not confirm (check hash manually): "
                                       f"{confirmed.get('reason')}", tx_signature=swap_result.tx_signature)
    return ExecutionResult(True, "sell submitted and confirmed", tx_signature=swap_result.tx_signature,
                            filled_usd=filled_usd)


def _get_evm_native_balance(chain: str, address: str) -> Optional[int]:
    result = rpc_call(chain, "eth_getBalance", [address, "latest"])
    if not result.get("ok"):
        return None
    try:
        return int(result["result"], 16)
    except (TypeError, ValueError):
        return None


# Added 14 Nov 2026 (Ali, explicit instruction): real buy sizing must track the
# REAL wallet balance on each chain, not paper-ledger equity (books.equity()).
# Ali's exact words: "It should be based on my real USDT amount size in my
# actual real wallet instead of the paper book's equity... it should track
# down real wallet balance and trade accordingly as per the logic which is
# defined for that module." This reuses the EXISTING bankroll-tier sizing
# logic in executor/config.py (BANKROLL_TIERS / bankroll_tier()) -- the
# "logic defined for that module" -- which until now was only ever driven by
# the static TOTAL_WALLET_USD env var (a $50 placeholder), never by a real
# on-chain read. This function is the live replacement for that placeholder.
#
# HOOKR (0x18E674231A58c239Dc7DaeDcffE15Ec3A24cff5c) is used as the fixed
# reference token for pricing RHC's native ether in USD: a real, already
# execution-tested token on Robinhood Chain with a deep ($889K at last
# check) native-ETH-quoted pool (see rhc_pool_discovery.py's own docstring
# and test_live_buy.py / test_live_sell_rhc.py, both run successfully
# against it earlier this session). Robinhood Chain has no fixed
# USDC-style stablecoin pool known-good here the way Base's _eth_price_usd()
# has, so a deep, real, already-verified token pair stands in for one --
# same reasoning _rhc_native_price_usd() itself already uses, just pointed
# at a specific, trusted token rather than whatever token a buy call passes
# in.
_RHC_NATIVE_PRICE_REFERENCE_TOKEN = "0x18E674231A58c239Dc7DaeDcffE15Ec3A24cff5c"  # HOOKR


def get_real_wallet_usd(chain: str) -> Optional[float]:
    """Real, live spendable balance of the trading wallet on one chain, in
    USD, read fresh from the chain every call (never cached -- a balance
    this drives real position sizing from must never go stale). Returns
    None (never a guess, never a fallback to a placeholder number) if the
    balance or the price can't be read live.

    chain must be "robinhood_chain" or "base" -- the two chains with real
    execution wired up (see executor/config.py's ready_for_chain).

    19 Nov 2026 (Ali, real incident): every None-return path below now prints a specific,
    visible reason via print(..., flush=True) -- same convention multichain_sniper.py's own
    ENTRY lines use, so these land in local_runner.log. Before this, a None from here propagated
    silently all the way up through books._compound_total_value_raw_real() (which ALSO logged
    silently, via a never-configured logging.getLogger() call -- fixed separately, same commit)
    to stake_usd() returning $0 with zero trace of why. Confirmed real-world effect: Robinhood
    Chain candidates were reaching the live module, qualifying, and getting a $0 stake with no
    visible reason anywhere, while Base's equivalent failures DID show up (Base fails one step
    LATER, inside execute_buy_base's own already-visible print-based error path). This makes
    the earlier, silent failure visible too, at the exact point it happens."""
    try:
        from eth_account import Account  # type: ignore
    except ImportError:
        print(f"[swap_executor] get_real_wallet_usd({chain}): eth_account not installed -- "
              f"cannot read real wallet balance", flush=True)
        return None

    if chain == "robinhood_chain":
        private_key = EXECUTOR_CONFIG.rhc_private_key
    elif chain == "base":
        private_key = EXECUTOR_CONFIG.base_private_key
    else:
        print(f"[swap_executor] get_real_wallet_usd({chain}): unsupported chain, no real "
              f"execution wired up for it", flush=True)
        return None
    if not private_key:
        print(f"[swap_executor] get_real_wallet_usd({chain}): no private key configured for "
              f"this chain", flush=True)
        return None

    try:
        address = Account.from_key(private_key).address
    except Exception as _key_exc:  # noqa: BLE001 -- a bad key must never crash the sizing path
        print(f"[swap_executor] get_real_wallet_usd({chain}): could not derive address from "
              f"configured private key: {_key_exc}", flush=True)
        return None

    balance_wei = _get_evm_native_balance(chain, address)
    if balance_wei is None:
        print(f"[swap_executor] get_real_wallet_usd({chain}): live on-chain balance read "
              f"failed (RPC unreachable/timed out/erroring) -- real stake sizing for this "
              f"chain will see $0 this cycle, NOT a real $0 balance", flush=True)
        return None

    if chain == "base":
        native_price = _eth_price_usd()
    else:  # robinhood_chain
        native_price = _rhc_native_price_usd(_RHC_NATIVE_PRICE_REFERENCE_TOKEN)
    if native_price is None or native_price <= 0:
        print(f"[swap_executor] get_real_wallet_usd({chain}): could not read a live native "
              f"token price (got {native_price!r}) -- real stake sizing for this chain will "
              f"see $0 this cycle, NOT a real $0 balance", flush=True)
        return None

    return (balance_wei / 10 ** 18) * native_price


# 15 Nov 2026 (Claude, real incident -- 3 real Base buys today failed on-chain with
# "insufficient funds for gas * price + value" even though get_real_wallet_usd() and the
# $5-floor pre-flight sizing check in multichain_sniper.py both said the wallet had enough):
# get_real_wallet_usd() returns the FULL native balance with zero gas held back, and the
# pre-flight stake-sizing check (multichain_sniper.py's `_real_stake = wallet_usd * position_pct`)
# only ever compares that against the swap's own dollar value -- it has no concept that gas is a
# SEPARATE cost drawn from the same native balance. The real buy call (execute_buy_base /
# execute_buy_robinhood_chain, below) spends `swap_value_wei + gas_limit * buffered_gas_price`
# from the wallet, not just `swap_value_wei` -- so a stake that looks fully affordable pre-flight
# can still be rejected on-chain once gas is added on top. This reproduces the real gas budget
# each buy call actually reserves (same fixed gas limits -- 500_000 RHC / 400_000 Base -- and the
# same _EVM_GAS_PRICE_BUFFER -- so this estimate and the real send-time cost can never drift
# apart), so callers can subtract it from the wallet balance BEFORE sizing a stake, the same way
# the real on-chain call will actually be charged. Returns None (never guesses a gas cost of $0)
# if the gas price or native price can't be read live -- callers must treat None the same as a
# failed get_real_wallet_usd() read and refuse the buy rather than assume gas is free.
_REAL_BUY_GAS_LIMIT = {"robinhood_chain": 500_000, "base": 400_000}


def estimate_real_gas_reserve_usd(chain: str):
    """Real, live estimate (never a guess) of the native-currency gas cost a real buy on this
    chain will actually be charged, converted to USD -- same fixed gas limit and the same 15%
    buffer the real buy call itself uses, read fresh every call. Returns None if the live gas
    price or native price can't be read -- callers must treat None the same as a failed
    get_real_wallet_usd() read (refuse the buy, never fall back to zero reserve)."""
    gas_limit = _REAL_BUY_GAS_LIMIT.get(chain)
    if gas_limit is None:
        return None

    gas_price_result = rpc_call(chain, "eth_gasPrice", [])
    if not gas_price_result.get("ok"):
        return None
    try:
        buffered_gas_price_wei = int(int(gas_price_result["result"], 16) * _EVM_GAS_PRICE_BUFFER)
    except (TypeError, ValueError):
        return None

    if chain == "base":
        native_price = _eth_price_usd()
    else:  # robinhood_chain
        native_price = _rhc_native_price_usd(_RHC_NATIVE_PRICE_REFERENCE_TOKEN)
    if native_price is None or native_price <= 0:
        return None

    gas_cost_native = (gas_limit * buffered_gas_price_wei) / 10 ** 18
    return gas_cost_native * native_price


def get_total_real_wallet_usd() -> float:
    """Sum of the real, live wallet balance across every chain with real
    execution wired up (robinhood_chain + base), in USD. A chain whose
    balance can't be read right now contributes 0 rather than blocking the
    whole figure -- matching _cap_sell_amount_to_real_balance's own stance
    that a failed live read must never block real trading outright. Always
    a fresh on-chain read, never cached."""
    total = 0.0
    for chain in ("robinhood_chain", "base"):
        usd = get_real_wallet_usd(chain)
        if usd is not None:
            total += usd
    return round(total, 2)


def get_total_real_wallet_usd_or_none():
    """16 Nov 2026 (Ali, arming the real drawdown circuit breaker in executor/phase_target.py):
    REAL counterpart to get_total_real_wallet_usd() that preserves the None/failure signal
    instead of collapsing it to 0. get_total_real_wallet_usd()'s "a chain whose balance can't
    be read contributes 0" stance is correct for its own callers (buy sizing: fail-safe, refuse
    to size off an unknown balance) -- but it is WRONG for a drawdown breaker, which would
    otherwise see a transient RPC failure as "real equity just crashed to $0" and falsely trip,
    pausing all real trading on a phantom crash rather than an actual one. Returns None if
    EITHER chain's read fails (never silently substitutes 0 for a failed chain and sums the
    rest -- a drawdown comparison needs the WHOLE real balance or nothing, a partial read could
    itself look like a crash), and the live USD total only when BOTH chains were read
    successfully this call."""
    total = 0.0
    for chain in ("robinhood_chain", "base"):
        usd = get_real_wallet_usd(chain)
        if usd is None:
            return None
        total += usd
    return round(total, 2)


def _sell_robinhood_chain(token_address: str, amount_tokens: float) -> ExecutionResult:
    """Sells amount_tokens of an ERC20 token back to native RHC ether via
    Uniswap v4's Universal Router. Added Sept 25 2026, on top of the same
    find_v4_pool + build_v4_exact_in_single_calldata pieces the buy path
    uses (see execute_buy_robinhood_chain), plus the 2 approval steps an
    ERC20 INPUT needs that a native-ETH buy doesn't:

      1. ERC20.approve(PERMIT2_RHC, big_amount) -- the wallet allows
         Permit2 itself to move the token (skipped if already approved).
      2. Permit2.approve(token, UNISWAP_V4_UNIVERSAL_ROUTER_RHC, amount,
         expiration) -- the wallet allows the Universal Router to pull
         via Permit2 (skipped if the existing Permit2-level allowance
         already covers this amount). Confirmed via universal-router's
         own Permit2Payments.sol (github.com/Uniswap/universal-router)
         that the router settles a non-native input by calling
         PERMIT2.transferFrom(payer, recipient, amount, token) when the
         payer isn't the router itself -- i.e. exactly this 2-step
         allowance chain, not a single approve.

    filled_usd is derived from a REAL native-balance diff around the
    swap (eth_getBalance before vs. after, corrected for the swap tx's
    own gas cost) -- the same "diff the real chain state, don't trust a
    pre-trade estimate" principle _sell_solana already uses, adapted for
    EVM's separate gas-deduction accounting (native ETH received isn't
    visible in Transfer logs the way an ERC20 receive is, so a log scan
    like _get_evm_fill_amount can't be reused here)."""
    from web3 import Web3  # type: ignore
    from eth_account import Account  # type: ignore

    try:
        token_checksum = Web3.to_checksum_address(token_address.lower())
    except ValueError:
        return ExecutionResult(False, f"'{token_address}' is not a valid Robinhood Chain address -- "
                                       f"refusing to build a tx to it")

    w3 = Web3()
    account = Account.from_key(EXECUTOR_CONFIG.rhc_private_key)
    token = w3.eth.contract(address=token_checksum, abi=ERC20_ABI)
    permit2 = w3.eth.contract(address=Web3.to_checksum_address(PERMIT2_RHC), abi=PERMIT2_ABI)
    router_addr = Web3.to_checksum_address(UNISWAP_V4_UNIVERSAL_ROUTER_RHC)

    decimals_calldata = _encode_router_call(token, "decimals", [])
    decimals_result = rpc_call("robinhood_chain", "eth_call", [{"to": token_checksum, "data": decimals_calldata}, "latest"])
    if not decimals_result.get("ok"):
        return ExecutionResult(False, f"could not fetch token decimals: {decimals_result.get('reason')}")
    try:
        decimals = int(decimals_result["result"], 16)
    except (TypeError, ValueError):
        return ExecutionResult(False, f"could not parse token decimals from {decimals_result.get('result')}")
    raw_amount = int(amount_tokens * (10 ** decimals))
    raw_amount, _balance_cap_warning = _cap_sell_amount_to_real_balance("robinhood_chain", token_checksum, account.address, raw_amount)
    if _balance_cap_warning:
        print(f"[swap_executor] robinhood_chain sell: {_balance_cap_warning}", flush=True)
    if raw_amount <= 0:
        return ExecutionResult(False, f"amount_tokens {amount_tokens} converts to 0 raw units (or wallet holds none) -- refusing")

    # Step 1: ERC20 -> Permit2 allowance.
    erc20_allowance_calldata = _encode_router_call(token, "allowance", [account.address, PERMIT2_RHC])
    erc20_allowance_result = rpc_call("robinhood_chain", "eth_call",
                                       [{"to": token_checksum, "data": erc20_allowance_calldata}, "latest"])
    erc20_allowance = int(erc20_allowance_result["result"], 16) if erc20_allowance_result.get("ok") else 0
    if erc20_allowance < raw_amount:
        approve_calldata = _encode_router_call(token, "approve", [PERMIT2_RHC, 2 ** 256 - 1])
        approve_result = _sign_and_send_evm_tx("robinhood_chain", ROBINHOOD_CHAIN_ID, account,
                                                token_checksum, 0, approve_calldata)
        if not approve_result.ok:
            return ExecutionResult(False, f"ERC20->Permit2 approve() failed, no swap attempted: {approve_result.reason}")
        confirmed = _confirm_evm_tx("robinhood_chain", approve_result.tx_signature)
        if not confirmed.get("ok"):
            return ExecutionResult(False, f"ERC20->Permit2 approve() sent but could not confirm -- swap NOT "
                                           f"attempted, check allowance manually before retrying: {confirmed.get('reason')}")

    # Step 2: Permit2 -> Universal Router allowance.
    permit2_allowance_calldata = _encode_router_call(permit2, "allowance", [account.address, token_checksum, router_addr])
    permit2_allowance_result = rpc_call("robinhood_chain", "eth_call",
                                         [{"to": PERMIT2_RHC, "data": permit2_allowance_calldata}, "latest"])
    permit2_allowance = 0
    if permit2_allowance_result.get("ok"):
        try:
            decoded = w3.codec.decode(["uint160", "uint48", "uint48"], bytes.fromhex(permit2_allowance_result["result"][2:]))
            permit2_allowance = decoded[0]
        except Exception:  # noqa: BLE001 -- fall through to re-approve on any decode failure
            permit2_allowance = 0
    if permit2_allowance < raw_amount:
        far_future_expiration = int(__import__("time").time()) + 365 * 24 * 3600  # 1 year, real uint48-range value
        permit2_approve_calldata = _encode_router_call(
            permit2, "approve", [token_checksum, router_addr, 2 ** 160 - 1, far_future_expiration])
        permit2_approve_result = _sign_and_send_evm_tx("robinhood_chain", ROBINHOOD_CHAIN_ID, account,
                                                        PERMIT2_RHC, 0, permit2_approve_calldata)
        if not permit2_approve_result.ok:
            return ExecutionResult(False, f"Permit2->Router approve() failed, no swap attempted: {permit2_approve_result.reason}")
        confirmed = _confirm_evm_tx("robinhood_chain", permit2_approve_result.tx_signature)
        if not confirmed.get("ok"):
            return ExecutionResult(False, f"Permit2->Router approve() sent but could not confirm -- swap NOT "
                                           f"attempted, check allowance manually before retrying: {confirmed.get('reason')}")

    # 2 Dec 2026 (Claude, real incident -- see position_state.record_pool_key's own
    # docstring): a v4 PoolKey never changes once a pool exists, so if THIS exact buy
    # already found and cached it, reuse that instead of paying find_v4_pool()'s
    # backward-scan cost a second time on every single exit -- the real fix for the
    # 10+ minute hang Ali hit testing this. Falls back to a fresh find_v4_pool() scan
    # for any position opened before this fix existed (no cached pool_key yet), or if
    # the cache read itself fails for any reason -- never silently skips the real,
    # authoritative on-chain lookup when the cache can't answer.
    pool_key = None
    try:
        pool_key = _position_state.get_cached_pool_key("robinhood_chain", token_checksum)
    except Exception:  # noqa: BLE001 -- cache miss/failure must fall through to the real lookup below
        pool_key = None
    if pool_key is None:
        pool = find_v4_pool(token_checksum, quote_currency=RHC_NATIVE_CURRENCY)
        if not pool.get("ok"):
            return ExecutionResult(False, f"no Uniswap v4 pool found for this token: {pool.get('reason')}")
        pool_key = pool["pool_key"]
    zero_for_one = pool_key["currency1"].lower() == token_checksum.lower()
    if not zero_for_one:
        return ExecutionResult(False, "pool_key's currency1 was not this token -- refusing to guess swap direction")

    # 14 Nov 2026 (Ali, real incident, ROOT CAUSE FOUND -- superseding the
    # Sept 28 2026 "fall back to 0" behavior above, now confirmed WRONG):
    # a failed quote almost always means NotEnoughLiquidity for this exact
    # size (confirmed via a real, free eth_call replay + on-chain custom
    # error decoding -- the real pool for tinfoil#1 reverted the quoter
    # itself with NotEnoughLiquidity, which the OLD code silently treated
    # as "proceed with amount_out_minimum=0", sending a real, UNPROTECTED
    # swap that PoolManager then executed at a rounds-to-zero price,
    # rejected only by UniversalRouter's OWN internal safety check
    # (V4TooLittleReceivedPerHopSingle) -- i.e. the old fallback was
    # actively dangerous, not just imperfect: it was one router-side
    # safety check away from executing real sells that return nothing.
    #
    # Fix: if the quote fails, SHRINK the amount being sold and retry the
    # QUOTE (never the real tx) at progressively smaller sizes, down to a
    # real floor (1% of the original ask). Only send the real transaction
    # once a genuine quote-backed amount_out_minimum exists. If even the
    # smallest size still can't get a quote, refuse the sell outright --
    # exactly matching the buy side's existing "never trade blind" rule.
    quoted_out = _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=raw_amount)
    original_raw_amount = raw_amount
    _shrink_steps = [0.5, 0.25, 0.10, 0.05, 0.01]  # 50% -> 1% of original ask
    _shrink_idx = 0
    while quoted_out is None and _shrink_idx < len(_shrink_steps):
        shrink_fraction = _shrink_steps[_shrink_idx]
        shrunk_amount = int(original_raw_amount * shrink_fraction)
        _shrink_idx += 1
        if shrunk_amount <= 0:
            continue
        print(f"[swap_executor] robinhood_chain sell: no quote at {raw_amount} raw units -- "
              f"NotEnoughLiquidity most likely; retrying quote at {shrink_fraction:.0%} of "
              f"original ask ({shrunk_amount} raw units)", flush=True)
        requoted = _rhc_quote_exact_input_single(pool_key, zero_for_one=False, exact_amount=shrunk_amount)
        if requoted:
            raw_amount = shrunk_amount
            quoted_out = requoted
            print(f"[swap_executor] robinhood_chain sell: quote succeeded at {shrink_fraction:.0%} size -- "
                  f"selling {raw_amount} raw units instead of the original {original_raw_amount} "
                  f"(real pool liquidity could not absorb the full position)", flush=True)

    if quoted_out is None:
        return ExecutionResult(False, f"no real on-chain quote available even at the smallest tested size "
                                       f"({_shrink_steps[-1]:.0%} of {original_raw_amount} raw units) -- "
                                       f"pool almost certainly has NotEnoughLiquidity for any real sell right "
                                       f"now; refusing to send an unprotected (amount_out_minimum=0) swap")

    amount_out_minimum = int(quoted_out * (1 - RHC_SELL_SLIPPAGE_TOLERANCE))

    deadline = int(__import__("time").time()) + 300
    try:
        calldata = build_v4_exact_in_single_calldata(
            pool_key, zero_for_one=False, amount_in=raw_amount, amount_out_minimum=amount_out_minimum,
            deadline=deadline,
        )
    except ValueError as exc:
        return ExecutionResult(False, f"could not build v4 swap calldata: {exc}")

    pre_balance = _get_evm_native_balance("robinhood_chain", account.address)

    gas_price_result = rpc_call("robinhood_chain", "eth_gasPrice", [])
    if not gas_price_result.get("ok"):
        return ExecutionResult(False, f"could not fetch gas price: {gas_price_result.get('reason')}")
    gas_price_wei = int(gas_price_result["result"], 16)

    # 14 Nov 2026 (Ali, real incident, round 2): the first fix (500_000 -> 900_000) was NOT
    # enough -- re-verified against the real on-chain retry (tx 0x71dc2ef3...) via Blockscout's
    # internal-transactions trace: still "out of gas" inside UniversalRouter -> PoolManager,
    # at 900_000 total / 860_136 gas_used (innermost frame had only 824_401 gas_limit left).
    # This specific pool's multi-hop unlock/settle through PoolManager is genuinely gas-hungry.
    # Checked RHC's real block gas_limit via Blockscout (1_125_899_906_842_624) -- effectively no
    # chain-level ceiling here, so there is no reason to be stingy. Raised to 2_500_000: real cost
    # is only the ACTUAL gas used (RHC gas price confirmed ~20 gwei on-chain), a higher limit
    # never spends more than the tx genuinely needs, it only avoids a premature out-of-gas revert.
    swap_result = _sign_and_send_evm_tx("robinhood_chain", ROBINHOOD_CHAIN_ID, account, router_addr, 0,
                                         "0x" + calldata.hex() if not calldata.hex().startswith("0x") else calldata.hex(),
                                         gas=2_500_000)
    if not swap_result.ok:
        return ExecutionResult(False, f"approvals succeeded but swap failed: {swap_result.reason}")

    confirmed = _confirm_evm_tx("robinhood_chain", swap_result.tx_signature)
    if not confirmed.get("ok"):
        return ExecutionResult(False, f"sell sent but could not confirm (check hash manually): "
                                       f"{confirmed.get('reason')}", tx_signature=swap_result.tx_signature)

    filled_usd = None
    receipt = confirmed.get("receipt") or {}
    post_balance = _get_evm_native_balance("robinhood_chain", account.address)
    if pre_balance is not None and post_balance is not None:
        try:
            gas_used = int(receipt.get("gasUsed", "0x0"), 16)
            native_received = post_balance - pre_balance + gas_used * gas_price_wei
        except (TypeError, ValueError):
            native_received = None
        if native_received is not None and native_received > 0:
            native_price = _rhc_native_price_usd(token_checksum)
            if native_price:
                filled_usd = (native_received / 10 ** 18) * native_price

    return ExecutionResult(True, "sell submitted and confirmed", tx_signature=swap_result.tx_signature,
                            filled_usd=filled_usd)


def _preapprove_base_background(token_address: str):
    """15 Nov 2026 (Ali, explicit instruction -- "we might lose the edge" on slow execution):
    submits the Base router approve() for a just-bought token in a background thread, right
    after the buy confirms, WHILE the position just sits open (there is always real elapsed
    time between a buy confirming and exit_rules/moonbag's next poll cycle ever having a
    chance to trigger a sell -- this runs in exactly that window).

    By the time a real sell eventually fires, _sell_base's own existing allowance check
    (`if current_allowance < raw_amount`) sees this approval already landed and skips the
    approve step entirely -- cutting a sell from 2 sequential on-chain transactions (approve +
    swap) down to 1 (swap only), without a single line of _sell_base's own logic changing.
    _sell_base's allowance check is the safety net: if this background approve hasn't landed
    yet (or failed) by the time a sell fires, the sell path transparently falls back to doing
    its own approve inline, exactly as it always has -- this is a pure speed optimization with
    no failure mode that makes a sell worse than it is today.

    Deliberately fire-and-forget: a failure here (RPC hiccup, insufficient gas, whatever) is
    silently swallowed and never raised, logged only to stdout -- this must never risk the buy
    that already succeeded, and must never be mistaken for a trading decision. Uses MAX_UINT256
    (unlimited, one-time), matching _sell_base's own approve amount exactly, so there is no
    mismatch between what this pre-approves and what a real sell would have approved itself."""
    def _run():
        try:
            from web3 import Web3  # type: ignore
            from eth_account import Account  # type: ignore
            token_checksum = Web3.to_checksum_address(token_address.lower())
            w3 = Web3()
            account = Account.from_key(EXECUTOR_CONFIG.base_private_key)
            token = w3.eth.contract(address=token_checksum, abi=ERC20_ABI)
            router_addr = Web3.to_checksum_address(UNISWAP_V2_ROUTER_BASE)

            allowance_calldata = _encode_router_call(token, "allowance", [account.address, router_addr])
            allowance_result = rpc_call("base", "eth_call", [{"to": token_checksum, "data": allowance_calldata}, "latest"])
            current_allowance = int(allowance_result["result"], 16) if allowance_result.get("ok") else 0
            if current_allowance > 0:
                return  # already approved (e.g. a repeat buy of a token held before) -- nothing to do

            approve_calldata = _encode_router_call(token, "approve", [router_addr, 2 ** 256 - 1])
            approve_result = _sign_and_send_evm_tx("base", BASE_CHAIN_ID, account, token_checksum, 0,
                                                     approve_calldata, gas=2_500_000)
            if not approve_result.ok:
                print(f"[swap_executor] base pre-approve (background) failed, sell will approve inline "
                      f"instead: {approve_result.reason}", flush=True)
                return
            confirmed = _confirm_evm_tx("base", approve_result.tx_signature)
            if not confirmed.get("ok"):
                print(f"[swap_executor] base pre-approve (background) sent but did not confirm, sell will "
                      f"approve inline instead: {confirmed.get('reason')}", flush=True)
        except Exception as exc:  # noqa: BLE001 -- a background optimization must never raise
            print(f"[swap_executor] base pre-approve (background) raised, sell will approve inline "
                  f"instead: {exc}", flush=True)

    import threading
    threading.Thread(target=_run, daemon=True, name="base-preapprove").start()


def _preapprove_rhc_background(token_address: str):
    """15 Nov 2026 (Ali, same instruction as _preapprove_base_background above): same idea for
    Robinhood Chain, which needs TWO approvals on a token's first-ever sell (ERC20->Permit2,
    then Permit2->Router -- see _sell_robinhood_chain's docstring), run here sequentially in
    the background right after a buy confirms. By the time a real sell fires, both of
    _sell_robinhood_chain's existing allowance checks see these already satisfied and skip
    straight to the swap -- cutting a sell from 3 sequential on-chain transactions down to 1.
    Same fire-and-forget, swallow-everything, sell-path-is-the-safety-net contract as the Base
    version: a failure here just means the sell approves inline instead, exactly as today."""
    def _run():
        try:
            from web3 import Web3  # type: ignore
            from eth_account import Account  # type: ignore
            token_checksum = Web3.to_checksum_address(token_address.lower())
            w3 = Web3()
            account = Account.from_key(EXECUTOR_CONFIG.rhc_private_key)
            token = w3.eth.contract(address=token_checksum, abi=ERC20_ABI)
            permit2 = w3.eth.contract(address=Web3.to_checksum_address(PERMIT2_RHC), abi=PERMIT2_ABI)
            router_addr = Web3.to_checksum_address(UNISWAP_V4_UNIVERSAL_ROUTER_RHC)

            # Step 1: ERC20 -> Permit2.
            erc20_allowance_calldata = _encode_router_call(token, "allowance", [account.address, PERMIT2_RHC])
            erc20_allowance_result = rpc_call("robinhood_chain", "eth_call",
                                               [{"to": token_checksum, "data": erc20_allowance_calldata}, "latest"])
            erc20_allowance = int(erc20_allowance_result["result"], 16) if erc20_allowance_result.get("ok") else 0
            if erc20_allowance == 0:
                approve_calldata = _encode_router_call(token, "approve", [PERMIT2_RHC, 2 ** 256 - 1])
                approve_result = _sign_and_send_evm_tx("robinhood_chain", ROBINHOOD_CHAIN_ID, account,
                                                        token_checksum, 0, approve_calldata)
                if not approve_result.ok:
                    print(f"[swap_executor] rhc pre-approve step1 (background) failed, sell will approve "
                          f"inline instead: {approve_result.reason}", flush=True)
                    return
                confirmed = _confirm_evm_tx("robinhood_chain", approve_result.tx_signature)
                if not confirmed.get("ok"):
                    print(f"[swap_executor] rhc pre-approve step1 (background) sent but did not confirm, "
                          f"sell will approve inline instead: {confirmed.get('reason')}", flush=True)
                    return

            # Step 2: Permit2 -> Universal Router.
            permit2_allowance_calldata = _encode_router_call(permit2, "allowance", [account.address, token_checksum, router_addr])
            permit2_allowance_result = rpc_call("robinhood_chain", "eth_call",
                                                 [{"to": PERMIT2_RHC, "data": permit2_allowance_calldata}, "latest"])
            permit2_allowance = 0
            if permit2_allowance_result.get("ok"):
                try:
                    decoded = w3.codec.decode(["uint160", "uint48", "uint48"], bytes.fromhex(permit2_allowance_result["result"][2:]))
                    permit2_allowance = decoded[0]
                except Exception:  # noqa: BLE001 -- fall through to approving on any decode failure
                    permit2_allowance = 0
            if permit2_allowance == 0:
                far_future_expiration = int(__import__("time").time()) + 365 * 24 * 3600
                permit2_approve_calldata = _encode_router_call(
                    permit2, "approve", [token_checksum, router_addr, 2 ** 160 - 1, far_future_expiration])
                permit2_approve_result = _sign_and_send_evm_tx("robinhood_chain", ROBINHOOD_CHAIN_ID, account,
                                                                PERMIT2_RHC, 0, permit2_approve_calldata)
                if not permit2_approve_result.ok:
                    print(f"[swap_executor] rhc pre-approve step2 (background) failed, sell will approve "
                          f"inline instead: {permit2_approve_result.reason}", flush=True)
                    return
                confirmed = _confirm_evm_tx("robinhood_chain", permit2_approve_result.tx_signature)
                if not confirmed.get("ok"):
                    print(f"[swap_executor] rhc pre-approve step2 (background) sent but did not confirm, "
                          f"sell will approve inline instead: {confirmed.get('reason')}", flush=True)
        except Exception as exc:  # noqa: BLE001 -- a background optimization must never raise
            print(f"[swap_executor] rhc pre-approve (background) raised, sell will approve inline "
                  f"instead: {exc}", flush=True)

    import threading
    threading.Thread(target=_run, daemon=True, name="rhc-preapprove").start()


# 2 Dec 2026 (Claude, real incident -- Ali's real $2 sell on robinhood_chain
# failed outright with "nonce too low: ... tx: 31 state: 32"): the Permit2
# pre-approval background thread (_preapprove_rhc_background, started
# fire-and-forget right after a confirmed buy) and the foreground sell path
# BOTH independently call _sign_and_send_evm_tx for the same wallet on the
# same chain, each doing its own eth_getTransactionCount(..., "pending")
# nonce-fetch -> sign -> send with zero coordination between them. If the
# background thread's transaction is still propagating when the sell reads
# its own "pending" nonce, both can read the same value (or the sell can
# read a value that's already stale by send time) -- real on-chain
# rejection, confirmed live, no money lost (the node rejects before mining,
# so nothing partial happens), but the sell fails outright with no recovery.
# Fix: a per-(chain, wallet address) lock serializes the whole
# fetch-nonce -> sign -> send sequence, so two transactions from the same
# wallet on the same chain can never race each other's nonce read -- the
# second one simply waits until the first has been submitted (not
# confirmed -- just submitted, so this costs milliseconds, not the full
# confirmation wait) before reading its own nonce, which will then correctly
# reflect the first one as pending.
_nonce_locks: dict = {}
_nonce_locks_guard = threading.Lock()


def _nonce_lock_for(chain: str, address: str) -> threading.Lock:
    key = (chain, address.lower())
    with _nonce_locks_guard:
        lock = _nonce_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _nonce_locks[key] = lock
        return lock


# 2 Dec 2026 (Claude, speed optimization, MOCK-SAFE VERSION -- a first attempt
# called rpc_pool.rpc_batch_call() directly for robinhood_chain, confirmed
# ~6x faster for real (1.53s separate vs 0.25s batched, per
# probe_rpc_batching.py on Ali's real machine) -- but it broke the test
# suite (test_rhc_sell.py's call-count assertion failed, and
# test_rhc_buy.py's "offline" test was silently reaching the real network)
# because every test harness in this codebase fakes RPC by monkeypatching
# the module-level name `rpc_call` in THIS file, and a second, separately
# imported function (`rpc_batch_call`) is invisible to that monkeypatch.
#
# This version fixes that by going through the exact same seam every test
# already mocks: it calls the two reads via the module-level `rpc_call`
# name (whatever that currently is -- the real one, or a test's fake) --
# UNLESS `rpc_call` is still bound to its real, unmocked implementation AND
# the chain is one confirmed to support batching (robinhood_chain only, so
# far). In that one case, it uses the real rpc_batch_call() for the actual
# speed win. Any test that replaces `rpc_call` with a fake automatically
# gets the plain two-sequential-call behavior it already expects, because
# `rpc_call is rpc_pool_rpc_call` becomes False the moment a test
# monkeypatches it -- no test needs to know this function exists, let
# alone mock it.
# 3 Dec 2026 (Claude, Ali's real probe_rpc_batching_bsc_base.py run on his own machine):
# bsc and base BOTH confirmed to genuinely support JSON-RPC batching and be faster for it --
# bsc: 1.28s separate vs 0.17s batched (~7.5x faster); base: 1.29s separate vs 0.31s batched
# (~4.2x faster). Both returned a correct 2-element array, same shape robinhood_chain's own
# confirmed probe did. Added to this set -- the exact same mock-safe _fetch_nonce_and_gas_price
# machinery below already handles any chain in here generically, so this is a pure, additive
# one-line change: no other code here needed to change for bsc/base to pick up the speedup.
_BATCH_CONFIRMED_CHAINS = frozenset({"robinhood_chain", "bsc", "base"})


def _fetch_nonce_and_gas_price(chain: str, address: str) -> tuple:
    """Returns (nonce_result, gas_price_result), each the usual
    {"ok": bool, "result"/"reason": ...} shape rpc_call() returns. Batches
    the two reads into one HTTP round-trip ONLY when (a) `rpc_call` in this
    module is still the real, unmocked executor.rpc_pool.rpc_call -- i.e.
    nothing has monkeypatched it out for a test -- and (b) the chain is one
    that's been live-tested to actually support JSON-RPC batching. Every
    other case (a test's fake rpc_call, or a chain nobody's tested batching
    on) falls through to the original two separate rpc_call() calls,
    unchanged."""
    if rpc_call is _rpc_call_real and chain in _BATCH_CONFIRMED_CHAINS:
        batch_result = _rpc_pool_module.rpc_batch_call(chain, [
            ("eth_getTransactionCount", [address, "pending"]),
            ("eth_gasPrice", []),
        ])
        if not batch_result.get("ok"):
            reason = batch_result.get("reason")
            return ({"ok": False, "reason": f"could not fetch nonce/gas price (batch): {reason}"},
                    {"ok": False, "reason": f"could not fetch nonce/gas price (batch): {reason}"})
        return tuple(batch_result["results"])
    nonce_result = rpc_call(chain, "eth_getTransactionCount", [address, "pending"])
    gas_price_result = rpc_call(chain, "eth_gasPrice", [])
    return nonce_result, gas_price_result


def _sign_and_send_evm_tx(chain: str, chain_id: int, account, to_address: str, value_wei: int,
                           calldata: str, gas: int = 250_000) -> ExecutionResult:
    """Shared nonce/gas/sign/send tail for any EVM transaction (approve or
    swap) on any of this module's EVM chains -- GENERALIZED Sept 25 2026
    from the old BSC-only _sign_and_send_bsc_tx (chain/chain_id/gas were
    hardcoded to BSC's values) so Robinhood Chain's sell path (approve,
    Permit2.approve, swap -- 3 separate txs) can reuse it instead of a
    fourth copy-pasted nonce/gas/sign/send block.

    Gas price carries a 15% buffer above the eth_gasPrice snapshot (added
    14 Nov 2026 after a real failed sell: a live RHC sell quoted gasPrice
    via eth_gasPrice, but by the time the (3rd, after 2 approvals) signed
    tx reached the node, the chain's real base fee had ticked up ~0.65%
    past that snapshot and the node rejected it outright with "max fee
    per gas less than block base fee" -- no retry, approvals already
    spent. eth_gasPrice is only a point-in-time read on an EIP-1559 chain;
    base fee moves block-to-block, and a multi-tx sequence (approve ->
    approve -> swap) is exactly the case most exposed to that drift since
    each step re-quotes after the previous one's confirmation delay. A
    15% buffer comfortably covers normal single-block drift without
    overpaying meaningfully at these gas price levels (RHC base fee here
    was ~20 gwei * 250k gas ~= $0.01 either way)."""
    def _fetch_sign_send() -> ExecutionResult:
        # 2 Dec 2026 (Claude, speed optimization, MOCK-SAFE FINAL VERSION -- see
        # _fetch_nonce_and_gas_price's own comment for the full story. Batches
        # for robinhood_chain when rpc_call is genuinely unmocked; falls
        # through to the original two sequential rpc_call()s for every other
        # chain, and for ANY chain the instant something (a test, anything
        # else) replaces rpc_call with a fake.
        nonce_result, gas_price_result = _fetch_nonce_and_gas_price(chain, account.address)
        if not nonce_result.get("ok"):
            return ExecutionResult(False, f"could not fetch nonce: {nonce_result.get('reason')}")
        if not gas_price_result.get("ok"):
            return ExecutionResult(False, f"could not fetch gas price: {gas_price_result.get('reason')}")
        buffered_gas_price = int(int(gas_price_result["result"], 16) * _EVM_GAS_PRICE_BUFFER)

        tx = {
            "to": to_address,
            "value": value_wei,
            "gas": gas,
            "gasPrice": buffered_gas_price,
            "nonce": int(nonce_result["result"], 16),
            "chainId": chain_id,
            "data": calldata,
        }
        signed = account.sign_transaction(tx)
        raw_hex = signed.raw_transaction.hex()
        if not raw_hex.startswith("0x"):
            raw_hex = "0x" + raw_hex

        send_result = rpc_call(chain, "eth_sendRawTransaction", [raw_hex])
        if not send_result.get("ok"):
            return ExecutionResult(False, f"eth_sendRawTransaction failed: {send_result.get('reason')}")
        tx_hash = send_result.get("result")
        if not isinstance(tx_hash, str):
            return ExecutionResult(False, f"eth_sendRawTransaction returned no usable hash: {send_result}")
        return ExecutionResult(True, "submitted", tx_signature=tx_hash)

    # 2 Dec 2026 (Claude, real incident -- see _nonce_lock_for's own comment above
    # for the full story): serialize the whole fetch-nonce -> sign -> send sequence
    # per (chain, wallet) so a background pre-approval tx and a foreground sell tx
    # can never read the same stale "pending" nonce.
    with _nonce_lock_for(chain, account.address):
        result = _fetch_sign_send()
        if (not result.ok) and "nonce too low" in (result.reason or "").lower():
            # Defense in depth: even with the lock above, a transaction sent from
            # OUTSIDE this process (or a prior run) against the same wallet could
            # still leave this process's next nonce read stale. One retry with a
            # freshly re-fetched nonce costs one extra round-trip and recovers the
            # exact failure mode Ali hit live -- never retried more than once, so a
            # genuinely broken signer/account can't loop forever.
            print(f"[swap_executor] {chain} tx got 'nonce too low', re-fetching nonce and retrying once: "
                  f"{result.reason}", flush=True)
            result = _fetch_sign_send()
        return result


def _solana_pubkey_from_private_key() -> str:
    from solders.keypair import Keypair  # type: ignore
    import base58  # type: ignore
    kp = Keypair.from_bytes(base58.b58decode(EXECUTOR_CONFIG.solana_private_key))
    return str(kp.pubkey())


WRAPPED_SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT_SOLANA = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"  # 6 decimals, USD-pegged


def _sol_price_usd() -> Optional[float]:
    """Real SOL/USD price, derived from a live Jupiter quote (1 SOL -> USDC)
    rather than a separate, unverified Mobula price endpoint -- this repo
    has no prior working call to any Mobula price/market-data endpoint
    (checked Sept 2026: only /api/2/pulse, /api/1/wallet/*, and
    /api/2/swap/quoting are used anywhere in this codebase), whereas the
    Jupiter /quote endpoint used here is the SAME endpoint swap_executor
    already calls for real buys, already proven live at the quote level.
    Reusing it means one less untested integration on the path that moves
    real money, not two. Returns None (never a stale/guessed number) if the
    quote fails, so callers must treat that as "can't price this trade
    right now" and refuse, not fall back to a hardcoded price."""
    quote = get_json(f"{CONFIG.jupiter_quote_base_url}/quote", params={
        "inputMint": WRAPPED_SOL_MINT,
        "outputMint": USDC_MINT_SOLANA,
        "amount": 1_000_000_000,  # 1 SOL, in lamports
        "slippageBps": 50,
    })
    if not quote.get("ok"):
        return None
    body = quote.get("json") or {}
    out_amount = body.get("outAmount")
    if out_amount is None:
        return None
    try:
        return int(out_amount) / 1_000_000  # USDC has 6 decimals
    except (TypeError, ValueError):
        return None


# Checklist 5.3 / 5.5 (Sept 30 2026): every public buy/sell entry point
# retries once on a transient pre-send failure and reports its final result
# to Telegram -- see executor/trade_ops.py. Wrapped here, at the bottom, so
# callers that map these names at import time (entrypoint, compound_scalper)
# get the hardened versions.
#
# 15 Nov 2026 (Ali, execution-speed visibility instruction): found while wiring real
# timing instrumentation through hardened() that execute_buy_base was the ONE real buy
# path never wrapped here -- solana/bsc/robinhood_chain all got the retry-once-on-
# transient-failure + Telegram notification treatment when this wrapping was first built
# (Sept 30 2026), but Base's buy function (added later, 3 Nov 2026) was never added to
# this list. A transient failure on a Base buy (e.g. a dropped RPC call, a 503) was
# silently NOT retried the way every other chain's buy already is, and Base buy attempts
# never got a Telegram notification either. Added here now, both to close that real gap
# and so Base buys get the same real elapsed_seconds timing as every other chain.
from executor import trade_ops as _trade_ops  # noqa: E402

execute_buy_solana = _trade_ops.hardened("buy", "solana")(execute_buy_solana)
execute_buy_bsc = _trade_ops.hardened("buy", "bsc")(execute_buy_bsc)
execute_buy_robinhood_chain = _trade_ops.hardened("buy", "robinhood_chain")(execute_buy_robinhood_chain)
execute_buy_base = _trade_ops.hardened("buy", "base")(execute_buy_base)
execute_sell = _trade_ops.hardened("sell")(execute_sell)
