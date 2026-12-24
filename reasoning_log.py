"""16 Dec 2026 (Ali, explicit request): a per-trade REASONING LOG so every candidate and every
opened/closed position records exactly which signals triggered the decision and why -- separate
from logs/candidate_eval.jsonl (that file already exists, is read by other real pattern-analysis
work, and its row shape must not change) and separate from logs/rhc_young_weak_conf_rejected.jsonl
(same reason). This is a NEW, additive-only file: logs/trade_reasons.jsonl.

LOGGING ONLY. This module makes no entry/exit decision and is never imported by anything that
reads trade_reasons.jsonl back into a live decision -- every function here is write-only, same
convention _log_candidate_eval() in multichain_sniper.py already uses. Every public function is
wrapped in try/except so a failure here can NEVER raise into or break the real scan/buy/sell loop
(same convention as _log_candidate_eval() and the rhc-gate-reject logger already in that file).

Row kinds (one JSON object per line, newline-delimited, same jsonl convention as every other log
in logs/):
  {"kind": "eval", ...}   -- one row per candidate the scanner looked at, ENTER or SKIP, with
                             every signal value, its threshold (where one exists), which filters
                             passed/failed, and a plain-English one-line reason.
  {"kind": "open", ...}   -- one row the moment a position actually opens (paper or real-mirrored),
                             carrying the same reasoning that led to ENTER, plus an "id" that the
                             matching CLOSE row will reuse so open/close can be joined later.
  {"kind": "close", ...}  -- one row the moment that same position closes, same "id", carrying the
                             exit reason, result in both % and $, and the hold time in seconds.

Also guarded against pytest contamination exactly like _log_candidate_eval(): running the test
suite must never write synthetic/fixture rows into this real log.
"""
import json
import os
import time
from typing import Optional

_LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "trade_reasons.jsonl")


def _guarded() -> bool:
    # Same guard _log_candidate_eval() uses in multichain_sniper.py -- never let a pytest run
    # (this file's own test suite included) write synthetic rows into the real log.
    return bool(os.environ.get("PYTEST_CURRENT_TEST"))


def _write(rec: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_LOG_PATH), exist_ok=True)
        with open(_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:  # noqa: BLE001 -- logging must never break the real scan/decision loop
        pass


def log_eval(chain: str, addr: str, symbol: Optional[str], decision: str, reason: str,
             signals: Optional[dict] = None, thresholds: Optional[dict] = None,
             filters: Optional[dict] = None, lanes: Optional[list] = None,
             now: Optional[float] = None) -> None:
    """One row per candidate the scanner evaluated. decision is "ENTER" or "SKIP".
    signals: the real signal values read for this candidate (mcap, liq, buys5, etc).
    thresholds: the real threshold each signal was checked against, where one applies.
    filters: {filter_name: True/False} -- which named filters passed vs failed.
    reason: a short, plain-English, one-line explanation a human can read without the code."""
    if _guarded():
        return
    try:
        _write({
            "kind": "eval",
            "ts": now if now is not None else time.time(),
            "chain": chain,
            "addr": addr,
            "symbol": symbol,
            "decision": decision,
            "reason": reason,
            "signals": signals or {},
            "thresholds": thresholds or {},
            "filters": filters or {},
            "lanes": lanes or [],
        })
    except Exception:  # noqa: BLE001
        pass


def log_open(pos_id: str, chain: str, token: str, module: Optional[str], symbol: Optional[str],
             usd: float, entry_mcap: float, signal: Optional[str], confirmations: Optional[list],
             reason: str, now: Optional[float] = None,
             liquidity_usd: Optional[float] = None, volume_usd: Optional[float] = None) -> None:
    """One row the instant a position opens (paper or real-mirrored). pos_id must be the same id
    the matching log_close() call uses, so open/close can be joined afterwards.

    25 Dec 2026 (Ali, explicit request): added liquidity_usd and volume_usd, both optional and
    defaulting to None. Root cause this fixes: solana's entry code (worker_early_watch.py) fetches
    live liquidity_usd and 5-min volume at the exact moment it decides to open a position, but
    neither value was ever passed into this log -- so no later analysis could ever test whether
    liquidity or volume at entry predicts a win, which is exactly the kind of pattern-search Ali
    asked for on solana. Optional/default-None so every existing caller (base, robinhood_chain via
    executor/paper_ledger.py, and any other caller that doesn't have this data) keeps working with
    zero behavior change -- this is a logging-only addition, no entry/exit decision is touched."""
    if _guarded():
        return
    try:
        _write({
            "kind": "open",
            "ts": now if now is not None else time.time(),
            "id": pos_id,
            "chain": chain,
            "token": token,
            "symbol": symbol,
            "module": module,
            "usd": usd,
            "entry_mcap": entry_mcap,
            "signal": signal,
            "confirmations": confirmations or [],
            "reason": reason,
            "liquidity_usd": liquidity_usd,
            "volume_usd": volume_usd,
        })
    except Exception:  # noqa: BLE001
        pass


def log_close(pos_id: str, chain: str, token: str, module: Optional[str], exit_type: str,
              close_reason: str, pnl_usd: float, pnl_pct: float, opened_ts: Optional[float],
              now: Optional[float] = None) -> None:
    """One row the instant that same position closes. pos_id must match the log_open() call for
    this position. hold_seconds is computed here from opened_ts so no caller has to do the math."""
    if _guarded():
        return
    try:
        closed_ts = now if now is not None else time.time()
        hold_seconds = round(closed_ts - opened_ts, 1) if opened_ts else None
        _write({
            "kind": "close",
            "ts": closed_ts,
            "id": pos_id,
            "chain": chain,
            "token": token,
            "module": module,
            "exit_type": exit_type,
            "close_reason": close_reason,
            "pnl_usd": pnl_usd,
            "pnl_pct": pnl_pct,
            "hold_seconds": hold_seconds,
            "win": bool(pnl_usd > 0),
        })
    except Exception:  # noqa: BLE001
        pass
