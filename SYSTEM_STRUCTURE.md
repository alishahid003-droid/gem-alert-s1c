# S1c system structure (20 Oct 2026)

One page mapping every module Ali named to what actually exists in the code today, what filters it,
and how a coin moves from "found" to "in a book." Grounded in `layers/modules.py` (the single registry
every part of the system already reads from) and `layers/router.py` (the one place that decides which
book a coin lands in, so nothing gets picked twice).

## The shape: FINDERS feed BOOKS

A **finder** looks for coins and hands qualifying ones to the router. A **book** holds actual paper
(later: real) positions with their own balance, stake size and exit rules. A coin is only ever routed
to ONE book — the router (`layers/router.py`) is the single gate that decides which, based on how early
it is and how strong the evidence is, so the same coin never gets double-counted across modules.

```
FINDERS (find & qualify coins)              BOOKS (hold positions, have exits)
├─ Own Analysis (layer0/0b/0c/8/14/15/16)    ├─ Sprint 96h      ($100->$10K, most aggressive)
├─ Catalyst Radar (listing/news/launchpad)   ├─ Core 1          (10x-50x, first ~20min)
├─ Catalyst Revival / Virality (layer18)     ├─ Core 2          (100x+, first few minutes)
├─ Sniper/Insider Wallet Watch (layer19)     ├─ Compound        (2x-13x swings, daily profit)
├─ Dev Intel (per-coin, not a finder itself) ├─ Leaderboard Copy-Trading
└─ Fast lane (layer17 real-time launch)      ├─ Fomo Followers
                                              ├─ Fomo New Wallets
                                              ├─ Dev Launch Copy-Trading
                                              └─ Fast (sprint/core split by speed)
```

## Your named modules, mapped to what exists

| What you called it | Module id | What it actually is | Status |
|---|---|---|---|
| Our own filters / score | `own` | layer0/0b/0c score a coin on deployer quality, convergence, buyer quality, momentum. Passes get routed straight into Core1/Core2/Compound by `router.py`; only coins that fit nowhere sit on the Own Analysis watch-list. | Live |
| Copy-trading (leaderboard) | `leaderboard` | pump.fun / StonkFun leaderboard wallets + our own tracked list buying. Convergence (multiple tracked wallets in the same coin) escalates it. | Live |
| FOMO copy-trading | `fomo_followers` | Your Fomo follow-list's buys + their written theses. | Live |
| FOMO new-world trading | `fomo_new` | New high-balance, positive-PnL wallets not yet on your list — the coins THEY just bought. Starts once Fomo credits are live. | Live, gated on Fomo credits |
| Moonshot identification | `core1` / `core2` | Early-entry moonshot books. Core2 = first ~15 min, under $200K mcap, 100x+ claim. Core1 = up to 2h, under $1M mcap, 10x-50x claim. Entry comes from Own Analysis, Radar, or Layer 17's real-time launch screen. | Live |
| Compound aggression | `compound` | Daily-profit book: takes 2x-10x quickly, compounds daily. Widest intake — scalper, momentum lane, score bands, radar ladder pops, listing pops. | Live, but currently net-negative on paper (see exit-tuning note below) |
| Catalyst / virality side | `virality` (layer18, new) | Watches news/Trends/Reddit/HN + any influencer or Telegram feeds you add. Matches a trending name to a DORMANT coin (age >= 12h — this is what makes it different from the radar's news-jack, which only looks at brand-new coins). Flags HEADS-UP (named, hasn't moved) vs CONFIRMED (named + waking up). | Shadow-mode: alerts + logs outcomes, doesn't route into a book yet. 1 day of data so far — too early to trust. |
| Sniper / insider wallet detection | `sniper_wallet` (layer19, new) | A wallet with a *proven* track record of buying before a coin runs (built from our own graduation history by `wallet_edge_builder.py`, bots excluded) buys a brand-new coin early. | Shadow-mode. First pass tonight: 41 candidate wallets, but each only seen 5-11 times — needs several more nights of `wallet_edge_builder.py` before any wallet is trustworthy. |
| Dev launch copy-trading | `dev_list` | A developer from your elite/good list just launched. | Live |
| Dev intel | `dev_intel` | Not a finder — a per-coin overlay (dev holding %, wallet age, track record) shown on every alert/buy regardless of which finder found it. | Live |
| Fast lane | `fast` | Real-time launch entries (layer17), split by speed into fast_sprint (<=120s) and fast_core (<=20min), each with its own exit profile. | Live — this is also where most of today's paper-trade volume comes from. |

## How a coin actually moves through the system

1. A finder sees a coin (own-analysis score, radar catalyst, dev-list match, leaderboard wallet buy, etc.)
2. `router.py` looks at ONE thing per finder-type: how early is it, how big is the cap, how strong is the
   evidence (band A/B, moonshot_ok, etc.) — and returns exactly one lane: `core1`, `core2`, `compound`, or
   `watch` (fits nowhere, logged but not traded).
3. The book it lands in opens a paper position at that book's stake size, and manages it with its OWN
   exit rules (`executor/exit_rules.py` for the polling-layer books, `executor/paper_ledger.py`'s
   `EARLY_RULES` table for Layer 17 real-time entries — tightened today, see below).
4. Layer 18 and Layer 19 are deliberately NOT wired into the router yet — they alert and log outcomes
   only, so we can prove or kill them with real numbers before they're allowed to open a position.

## What's proven vs. what's still being tested (honest status, 20 Oct)

- **No edge found yet** in graduation-time features alone (998-coin study): every buy-the-graduation
  strategy tested came back below breakeven after costs.
- **Exit logic was losing money unnecessarily** — found and fixed today: a 90-minute "dead coin" flush
  was cut to 45 minutes (data showed coins were already worse off at 90min than 45min, every time), and
  the trailing-stop was giving back 64% of a peak on average vs. a configured 30-55% — tightened, though
  the root cause (price gaps between polls on thin coins) isn't fully solved.
- **Layer 18 (virality)** and **Layer 19 (sniper wallets)** are the two open, unproven leads. Both are
  running in shadow mode, logging real outcomes, specifically so we get an honest yes/no on each rather
  than a guess.

## What "finishing the structure" means from here

The architecture above is already how the code is organized — this document just makes it visible in one
place instead of spread across 15+ files. The real open work is not more modules; it's finishing the two
unproven ones (virality, sniper wallets) with enough real outcome data to trust or kill them, and getting
Compound/Fast back to a positive paper P&L before any of this touches real money.

---

# ADDENDUM: Shadow Sim / real-vs-paper / equity model / logging (24 Dec 2026)

Last updated: 24 Dec 2026. Update this file every time something structural changes --
new log file, new logging hook, new chain, new equity mechanism, renamed module. This file
exists so stats/structure questions never again require re-deriving the architecture from
scratch via grep.

## 1. Two separate trading systems in this repo -- do not confuse them

| | Shadow Sim | Real System |
|---|---|---|
| Entry script | `shadow_compound_sim_v3.py` | `multichain_sniper.py` + `executor/entrypoint.py` |
| Equity class | `_ShadowEquity` (in shadow_compound_sim_v3.py) | real wallet balance, tracked via `executor/position_state.py` |
| Trade ID prefix in trade_reasons.jsonl | `shadow:` | `real:` |
| `module` field in trade_reasons.jsonl | `shadow_compound` | whatever real module opened it (e.g. `multichain_sniper`) |
| Chains it trades | solana (paper-only, permanent) + base/robinhood_chain (paper, on REAL live prices) | base/robinhood_chain ONLY -- solana is permanently excluded from real execution by design (`_real_eligible` gate in multichain_sniper.py) |
| Is real money ever at risk | NO -- 100% paper, even the base/robinhood_chain side | YES on base/robinhood_chain; solana never |
| Own log file | `logs/shadow_compound_sim.jsonl` (every open/close, full detail) + `logs/shadow_compound_sim_stdout.log` (live human-readable stream) | `logs/trade_reasons.jsonl` close-side rows (`module` != shadow_compound) |

**CRITICAL, confirmed 23-24 Dec 2026**: every "real base/robinhood_chain trade" reported so far
in stats conversations has actually been SHADOW SIM trading paper money against real on-chain
prices -- confirmed by the `shadow:` ID prefix and `module: "shadow_compound"` tag. None of it
has been confirmed real-wallet spend. Always check the `id` prefix and `module` field before
calling something "real money."

## 2. Where each piece of data actually lives

- **Shadow sim opens+closes, full detail, every field** (entry_mcap, stake_usd, equity_after_open,
  drawdown_probe flag, etc): `logs/shadow_compound_sim.jsonl`. One JSON object per line, `event`
  field is `"open"` or `"close"`.
- **Shadow sim live human-readable stream** (what's printed to stdout as it runs, includes
  DRAWDOWN PROBE lines, stats-so-far lines, OPEN/CLOSE lines): `logs/shadow_compound_sim_stdout.log`
  (tail this for "what's happening right now").
- **trade_reasons.jsonl** (`logs/trade_reasons.jsonl`, grows large -- 169MB+/~200k lines as of
  23 Dec 2026, direct `reasons_summary.py` re-reads of the whole file can TIME OUT past this size,
  not yet fixed): the shared reasoning log, written via `reasoning_log.log_open()` /
  `reasoning_log.log_close()`, called from inside `executor/paper_ledger.py` and
  `executor/position_state.py`.
  - CONFIRMED BUG (24 Dec 2026, not yet fixed): shadow sim reuses `paper_ledger.py`'s `_close()`
    helper (imported at multiple call sites in shadow_compound_sim_v3.py), which DOES carry the
    `log_close()` hook -- so shadow sim's closes appear here. But shadow sim has NO equivalent
    open-side hook -- `log_open()` never fires for shadow sim's own opens. Result: 0 of 333 "open"
    kind rows in this file are base/robinhood_chain (all solana); but real base/robinhood_chain
    CLOSE rows exist (19 all-time as of 23 Dec 2026). To get shadow sim open-side data (stake size,
    entry_mcap, etc), read `logs/shadow_compound_sim.jsonl` instead -- it does log opens correctly.
  - This file is what `reasons_summary.py` reads and chain-splits (see section 4).
- **Real system's own position state** (if/when real-wallet trades exist): `executor/position_state.py`'s
  own state file + its own `reasoning_log` hooks (prefix `real:`).

## 3. Shadow sim's equity / sizing model (as of 24 Dec 2026)

- `_ShadowEquity` class, defined in `shadow_compound_sim_v3.py`. One paper-equity pool, completely
  separate from any real wallet balance.
- `START_EQUITY_USD = 115.0` (env override: `SHADOW_START_EQUITY_USD`) -- this is the seed; the
  ~$116-120 you see in stats is this plus/minus accumulated simulated realized PnL since last
  process restart (NOT since inception -- `_ShadowEquity` resets fresh every process restart,
  does not persist across restarts as of 24 Dec 2026 -- this is a known limitation, not yet
  addressed).
- **Normal sizing (Curve C)** -- `_curve_c_pct(eq)`, bands defined in `_CURVE_C_BANDS`:
  - $0 - $600: 25% of equity per trade
  - $600 - $5,000: 20%
  - $5,000 - $100,000: 10%
  - $100,000+: 5%
  - Capped further by `MAX_SHARE = 0.75` (75% of equity committed across all open positions at
    once) and by a liquidity-aware cap (`LIQUIDITY_STAKE_CAP_RATIO`, default 5% of pool liquidity).
  - Floor: `STAKE_FLOOR_USD = 15.0` -- a computed stake below this is skipped entirely (returns 0).
- **Drawdown-pause/probe recovery mechanism** -- ONLY engages once `peak_equity` has grown past
  `DRAWDOWN_GATE_MIN_PEAK_EQUITY_USD = 5000.0` (env override:
  `SHADOW_DRAWDOWN_GATE_MIN_PEAK_EQUITY_USD`). **Fixed 24 Dec 2026, Ali's explicit instruction**
  -- before this gate existed, the mechanism engaged from the very first dollar, which is why the
  system was observed running almost permanently in $5-6 probe mode at $116-120 equity instead of
  aggressive Curve-C sizing. Once the $5,000 gate IS unlocked:
  - `DRAWDOWN_PAUSE_PCT = 0.65` -- pauses normal trading once equity drops to 65% of its peak.
  - While paused AND zero positions open: `DRAWDOWN_PROBE_PCT = 0.05` (5% of equity) sized probe
    trade allowed, floored at `DRAWDOWN_PROBE_FLOOR_USD = 5.0`.
  - While paused AND something still open: fully paused, no new trades at all.
  - `DRAWDOWN_PROBE_MAX_CONSECUTIVE_LOSSES = 5` -- after 5 straight losing probes, probing hard-stops
    entirely (`probe_hard_stopped`) until manually reset via `reset_probe_hard_stop()`.
  - Resumes normal Curve-C sizing automatically once equity climbs back above the 65%-of-peak floor.
- `MIN_EQUITY_TO_TRADE = 5.0` -- below this, no trade of any kind (probe or normal).

## 4. reasons_summary.py (the stats script)

- Reads `logs/trade_reasons.jsonl`, chain-splits into 3 sections (fixed 23 Dec 2026):
  "REAL EXECUTION (base/robinhood_chain)", "SOLANA PATTERN TRACKING (paper only)", and
  "OTHER/UNEXPECTED CHAINS" (should normally be empty).
  CAUTION: despite the section title, "REAL EXECUTION" here currently means shadow-sim paper
  trades on real chains, NOT confirmed real-wallet spend -- see section 1's warning above. The
  section name should probably be revisited given this.
- Called automatically by `check_status.ps1` and therefore by every `restart_everything.bat` run.
- **KNOWN PERFORMANCE LIMITATION (confirmed 23-24 Dec 2026, not yet fixed)**: with
  `trade_reasons.jsonl` at 169MB+/~200k lines, a direct re-run of this script can time out
  (120s+) due to its in-memory-list approach (load everything, build dict of opens, re-scan).
  Workaround used so far: write targeted one-off streaming Python queries directly instead of
  running the full script. Needs a real fix (streaming join, or a lookback window) if the file
  keeps growing at this rate.

## 5. Real system's equivalent drawdown breaker (separate code, NOT touched by the 24 Dec fix)

`executor/phase_target.py` has its own, SEPARATE drawdown-pause design for the real-money system
(confirmed: not wired into any real caller as of 22 Dec 2026, per its own docstring admission).
This file was NOT modified by the 24 Dec 2026 shadow-sim $5,000-gate fix -- if the same
no-pause-until-grown behavior is wanted on the real system eventually, that is a separate,
explicit decision/change, not yet made.

## 6. Key real file paths (repo root: C:\\Users\\razas\\Downloads\\gem-alert-s1c_6)

- `shadow_compound_sim_v3.py` -- Shadow Sim entrypoint + `_ShadowEquity` equity/sizing model
- `multichain_sniper.py` -- real-system entrypoint, real/paper eligibility gate (`_real_eligible`)
- `executor/paper_ledger.py` -- shared `_sell()`/`_close()`/`_manage_early()`/`_cost_pct()` helpers,
  reused by BOTH the real paper-tracking book and Shadow Sim (confirmed import sites: lines 487,
  612, 762, 994 of shadow_compound_sim_v3.py as of 23 Dec 2026 -- line numbers will drift as the
  file changes, re-grep if needed)
- `executor/phase_target.py` -- real system's own (currently unwired) drawdown breaker
- `executor/position_state.py` -- real-wallet position tracking + its own reasoning-log hooks
- `executor/price_sanity.py` -- `accept_dict()` jump-filter (MAX_JUMP=4.0, MAX_SKIPS=3) that gates
  what counts as a "real" price move vs a feed glitch before it ever reaches `_sell()`
- `reasons_summary.py` -- stats script, see section 4
- `restart_everything.bat` / `check_status.ps1` -- restart + status-check flow
- `tests/test_shadow_compound_sim.py` -- tests for the 24 Dec 2026 $5,000-gate fix
