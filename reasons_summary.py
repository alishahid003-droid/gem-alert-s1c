"""16 Dec 2026 (Ali, explicit request): summary over logs/trade_reasons.jsonl -- win rate, average
result and sample size per reason tag / signal combination, with an explicit note wherever the
sample is under 30 trades. Read-only: never writes to trade_reasons.jsonl or any other log, never
makes a trading decision. Run as: python3 reasons_summary.py

22 Dec 2026 (Ali, explicit request): real execution (base/robinhood_chain) and solana pattern
tracking (paper-only, not real) were being summarized together in one undifferentiated report,
so solana rows -- including a known corrupted-PnL outlier -- were mixing into what looked like
one combined picture. Ali asked for these split into two clearly separated sections so they are
never confused again: "REAL EXECUTION (base/robinhood_chain)" and
"SOLANA PATTERN TRACKING (paper only, not real)". Any chain that is neither (should not happen,
but logged defensively) gets its own third "OTHER / UNEXPECTED CHAINS" section rather than being
silently dropped.
"""
import json
import os
import sys
from collections import defaultdict

_HERE = os.path.dirname(os.path.abspath(__file__))
_LOG_PATH = os.path.join(_HERE, "logs", "trade_reasons.jsonl")
MIN_SAMPLE = 30

REAL_CHAINS = ("base", "robinhood_chain")
SOLANA_CHAINS = ("solana",)


# 24 Dec 2026 (Ali: "why does this take forever / why does solana flood the screen" --
# root cause of the slow part: at 171MB/~201k lines, _load_rows() used to run
# json.loads() on EVERY line including ~201k "eval"/SKIP rows, to compute 3 summary
# counts that a cheap substring check can give just as correctly. Confirmed via direct
# measurement: full parse of all lines took 2m34s; eval/enter/skip rows are 201,229 of
# ~201,935 total lines (99.65%) and none of their fields are used anywhere except those
# 3 counts. Fixed: only fully json.loads() a line when it is an open/close row (706 of
# ~201,935 lines) -- eval rows are counted with a cheap string check, never parsed.
def _load_rows(path):
    """Returns (rows, eval_counts) where rows is the list of parsed open/close dicts
    (everything the rest of this script actually needs) and eval_counts is
    {"n_eval": int, "n_enter": int, "n_skip": int}, computed via a cheap substring
    check without ever parsing an eval row's full JSON."""
    rows = []
    n_eval = n_enter = n_skip = 0
    if not os.path.exists(path):
        return rows, {"n_eval": 0, "n_enter": 0, "n_skip": 0}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if '"kind": "eval"' in line:
                n_eval += 1
                if '"decision": "ENTER"' in line:
                    n_enter += 1
                elif '"decision": "SKIP"' in line:
                    n_skip += 1
                continue
            line = line.strip()
            if not line:
                continue
            if '"kind": "open"' not in line and '"kind": "close"' not in line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows, {"n_eval": n_eval, "n_enter": n_enter, "n_skip": n_skip}


def _join_open_close(rows):
    """Returns a list of dicts, one per closed trade, each carrying its OPEN row's
    confirmations/signal/module and its CLOSE row's pnl/exit_type/hold_seconds, joined on id."""
    opens = {}
    for r in rows:
        if r.get("kind") == "open" and r.get("id"):
            opens[r["id"]] = r
    joined = []
    for r in rows:
        if r.get("kind") != "close" or not r.get("id"):
            continue
        o = opens.get(r["id"])
        joined.append({
            "id": r["id"],
            "chain": r.get("chain"),
            "module": r.get("module"),
            "exit_type": r.get("exit_type"),
            "close_reason": r.get("close_reason"),
            "pnl_usd": r.get("pnl_usd"),
            "pnl_pct": r.get("pnl_pct"),
            "hold_seconds": r.get("hold_seconds"),
            "win": r.get("win"),
            "confirmations": tuple(sorted((o or {}).get("confirmations") or [])),
            "signal": (o or {}).get("signal"),
        })
    return joined


# 24 Dec 2026 (Ali, found live: reasons_summary.py combined total showed net=$9,527,963.37
# and avg_pnl=$25,681.84 -- real data confirmed these come from 3 known-historical corrupted
# rows (pre-dating the 23 Dec 2026 MAX_SELL_MULT fix in executor/paper_ledger.py, deliberately
# left un-rewritten in the raw log per standing policy on not rewriting history). Those 3 rows
# alone are pnl_usd=4,637,251.46 / 1,406,684.50 / 3,487,205.47 -- impossible outcomes from
# $14-91 stakes, already root-caused and already fixed going forward. This filter stops them
# (or anything like them) from silently distorting every stats report's averages/totals,
# without ever touching the raw trade_reasons.jsonl file itself.
STATS_SANITY_MAX_ABS_PNL_USD = 50_000.0  # far above the real historical max win (~$1,348 on the
# legitimate 204.6x multibagger), far below any corrupted row -- same reasoning as MAX_SELL_MULT.


def _stats(trades):
    n = len(trades)
    if n == 0:
        return {"n": 0, "win_rate": None, "avg_pnl_usd": None, "avg_pnl_pct": None, "net_pnl_usd": 0.0,
                "excluded_corrupted": 0}
    wins = sum(1 for t in trades if t.get("win"))
    sane_trades = []
    excluded = 0
    for t in trades:
        pnl = t.get("pnl_usd")
        if pnl is not None and abs(pnl) > STATS_SANITY_MAX_ABS_PNL_USD:
            excluded += 1
            continue
        sane_trades.append(t)
    pnl_usd_vals = [t["pnl_usd"] for t in sane_trades if t.get("pnl_usd") is not None]
    pnl_pct_vals = [t["pnl_pct"] for t in sane_trades if t.get("pnl_pct") is not None]
    return {
        "n": n,
        "win_rate": round(100.0 * wins / n, 1),
        "avg_pnl_usd": round(sum(pnl_usd_vals) / len(pnl_usd_vals), 2) if pnl_usd_vals else None,
        "avg_pnl_pct": round(sum(pnl_pct_vals) / len(pnl_pct_vals), 1) if pnl_pct_vals else None,
        "net_pnl_usd": round(sum(pnl_usd_vals), 2) if pnl_usd_vals else 0.0,
        "excluded_corrupted": excluded,
    }


def _print_group(title, grouped):
    print(f"\n{title}")
    print("-" * len(title))
    if not grouped:
        print("  (no closed trades yet)")
        return
    rows = []
    for key, trades in grouped.items():
        s = _stats(trades)
        rows.append((key, s))
    rows.sort(key=lambda kv: kv[1]["n"], reverse=True)
    for key, s in rows:
        flag = "  [SAMPLE TOO SMALL -- under 30 trades, do not trust this rate]" if s["n"] < MIN_SAMPLE else ""
        excl = f"  [{s['excluded_corrupted']} corrupted row(s) excluded from avg/net]" if s.get("excluded_corrupted") else ""
        print(f"  {key!s:<60} n={s['n']:<5} win_rate={s['win_rate']}%  "
              f"avg_pnl=${s['avg_pnl_usd']} ({s['avg_pnl_pct']}%)  net=${s['net_pnl_usd']}{flag}{excl}")


def _print_section(section_title, closed_trades):
    print("\n" + "=" * 72)
    print(f"  {section_title}")
    print("=" * 72)

    if not closed_trades:
        print("  (no closed trades yet in this section)")
        print("=" * 72)
        return

    if len(closed_trades) < MIN_SAMPLE:
        print(f"  NOTE: only {len(closed_trades)} closed trades in this section -- every rate "
              f"below is on a sample under the {MIN_SAMPLE}-trade floor. Treat every win rate as "
              f"provisional.")

    by_module = defaultdict(list)
    by_chain = defaultdict(list)
    by_signal = defaultdict(list)
    by_conf_combo = defaultdict(list)
    by_close_reason = defaultdict(list)
    for t in closed_trades:
        by_module[t.get("module") or "(unknown)"].append(t)
        by_chain[t.get("chain") or "(unknown)"].append(t)
        by_signal[t.get("signal") or "(unknown)"].append(t)
        combo = t["confirmations"] if t["confirmations"] else ("(none)",)
        by_conf_combo[combo].append(t)
        by_close_reason[t.get("close_reason") or "(unknown)"].append(t)

    _print_group("By module", by_module)
    _print_group("By chain", by_chain)
    _print_group("By signal", by_signal)
    _print_group("By confirmation combo", by_conf_combo)
    _print_group("By close reason", by_close_reason)

    overall = _stats(closed_trades)
    print("\nSection overall")
    print("---------------")
    print(f"  n={overall['n']}  win_rate={overall['win_rate']}%  "
          f"avg_pnl=${overall['avg_pnl_usd']} ({overall['avg_pnl_pct']}%)  net=${overall['net_pnl_usd']}")
    if overall["excluded_corrupted"]:
        print(f"  NOTE: {overall['excluded_corrupted']} known-corrupted historical row(s) "
              f"excluded from avg/net above (not deleted from the log, just excluded from "
              f"this stats view) -- pnl_usd magnitude over ${STATS_SANITY_MAX_ABS_PNL_USD:,.0f} "
              f"is treated as a pre-23-Dec-2026 price-feed-glitch artifact, not a real trade.")
    if overall["n"] < MIN_SAMPLE:
        print(f"  [SAMPLE TOO SMALL -- under {MIN_SAMPLE} trades, do not trust this rate]")
    print("=" * 72)


def _print_collapsed_summary(section_title, closed_trades):
    """24 Dec 2026 (Ali: solana's full close-reason breakdown -- hundreds of near-unique
    lines, since it has 16x more historical closes than real execution -- was drowning out
    the screen on every restart, even though solana is paper-only pattern tracking that
    is not finalized and has no identified winning filter yet. Real execution (the thing
    that actually matters every restart) was getting buried under it. This prints ONE
    compact overall line instead of the full by-module/by-chain/by-signal/by-combo/
    by-close-reason breakdown -- full detail is still one flag away (--full), nothing is
    hidden or deleted, it is just not the default view anymore."""
    print("\n" + "=" * 72)
    print(f"  {section_title}")
    print("=" * 72)
    if not closed_trades:
        print("  (no closed trades yet in this section)")
        print("=" * 72)
        return
    overall = _stats(closed_trades)
    print(f"  n={overall['n']}  win_rate={overall['win_rate']}%  "
          f"avg_pnl=${overall['avg_pnl_usd']} ({overall['avg_pnl_pct']}%)  net=${overall['net_pnl_usd']}")
    if overall["n"] < MIN_SAMPLE:
        print(f"  [SAMPLE TOO SMALL -- under {MIN_SAMPLE} trades, do not trust this rate]")
    if overall.get("excluded_corrupted"):
        print(f"  NOTE: {overall['excluded_corrupted']} known-corrupted historical row(s) "
              f"excluded from avg/net above.")
    print("  (full by-module/chain/signal/close-reason breakdown: run with --full)")
    print("=" * 72)


def main():
    show_full = "--full" in sys.argv[1:]
    rows, eval_counts = _load_rows(_LOG_PATH)
    n_eval, n_enter, n_skip = eval_counts["n_eval"], eval_counts["n_enter"], eval_counts["n_skip"]
    if not rows and n_eval == 0:
        print(f"No data yet in {_LOG_PATH} -- nothing to summarize.")
        return 0

    n_open = sum(1 for r in rows if r.get("kind") == "open")
    n_close = sum(1 for r in rows if r.get("kind") == "close")

    print("=" * 72)
    print("  TRADE REASONING LOG SUMMARY")
    print("=" * 72)
    print(f"  Source: {_LOG_PATH}")
    print(f"  Candidates evaluated: {n_eval}  (ENTER={n_enter}, SKIP={n_skip})")
    print(f"  Positions opened: {n_open}   Positions closed: {n_close}")
    if n_close < MIN_SAMPLE:
        print(f"  NOTE: only {n_close} closed trades logged so far -- every rate below is on a "
              f"sample under the {MIN_SAMPLE}-trade floor. Treat every win rate as provisional.")

    closed = _join_open_close(rows)

    real_closed = [t for t in closed if t.get("chain") in REAL_CHAINS]
    solana_closed = [t for t in closed if t.get("chain") in SOLANA_CHAINS]
    other_closed = [t for t in closed if t.get("chain") not in REAL_CHAINS and t.get("chain") not in SOLANA_CHAINS]

    _print_section("REAL EXECUTION (base/robinhood_chain) -- real money, real trades", real_closed)
    solana_title = "SOLANA PATTERN TRACKING (paper only, not real) -- never touches real equity"
    if show_full:
        _print_section(solana_title, solana_closed)
    else:
        _print_collapsed_summary(solana_title, solana_closed)
    if other_closed:
        _print_section("OTHER / UNEXPECTED CHAINS -- should not normally appear, check source", other_closed)

    overall = _stats(closed)
    print("\n" + "=" * 72)
    print("  COMBINED TOTAL (all chains, all sections above)")
    print("=" * 72)
    print(f"  n={overall['n']}  win_rate={overall['win_rate']}%  "
          f"avg_pnl=${overall['avg_pnl_usd']} ({overall['avg_pnl_pct']}%)  net=${overall['net_pnl_usd']}")
    if overall["n"] < MIN_SAMPLE:
        print(f"  [SAMPLE TOO SMALL -- under {MIN_SAMPLE} trades, do not trust this rate]")
    if overall["excluded_corrupted"]:
        print(f"  NOTE: {overall['excluded_corrupted']} known-corrupted historical row(s) "
              f"excluded from avg/net above -- see MAX_SELL_MULT / STATS_SANITY_MAX_ABS_PNL_USD "
              f"notes. Not deleted from the log, just excluded from this stats view.")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    sys.exit(main())
