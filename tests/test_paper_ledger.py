"""Phase 2 paper-trading ledger (Sept 30 2026)."""
import pytest

import state
import executor.paper_ledger as pl
import executor.entrypoint as entrypoint

T0 = 1_790_700_000.0


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "LOCAL_STATE_FILE", str(tmp_path / "s.json"))
    # mechanics tests pin the rule values; defaults are tested separately
    monkeypatch.setenv("STOP_LOSS_PCT", "0.25")
    monkeypatch.setenv("TRAIL_GIVEBACK_PCT", "0.35")
    monkeypatch.setenv("EXECUTION_ENABLED", "false")
    yield


def snap(mcap, liq=50_000):
    return lambda chain, token: {"mcap_usd": mcap, "liquidity_usd": liq}


def test_classify_signal():
    assert pl.classify_stage1_signal("A", None, 0, 0.8) == "score_band_A"
    assert pl.classify_stage1_signal("B", None, 0, 0.2) is None           # coverage gate
    assert pl.classify_stage1_signal("C", "good", 0) == "deployer_trusted"
    assert pl.classify_stage1_signal("D", None, 3) == "wallet_convergence"
    assert pl.classify_stage1_signal("C", None, 0) is None


def test_open_dedupe_and_chain_filter():
    assert pl.open_paper("solana", "M", "stage1", "score_band_A", 30, 100_000, now=T0)
    assert pl.open_paper("solana", "M", "stage1", "score_band_A", 30, 100_000, now=T0) is None
    assert pl.open_paper("base", "X", "stage1", "score_band_A", 30, 100_000, now=T0)   # Base: paper-tracked
    assert pl.open_paper("ethereum", "Y", "stage1", "score_band_A", 30, 100_000, now=T0) is None


def test_stop_loss_trade_is_a_loss():
    pl.open_paper("solana", "M", "stage1", "score_band_B", 30, 100_000, now=T0)
    pl.manage(snap(70_000), now=T0 + 60)
    sb = pl.scoreboard()
    assert sb["overall"]["n"] == 1 and sb["overall"]["wins"] == 0
    assert sb["by_exit_type"]["stop_loss"]["n"] == 1
    assert sb["recent"][0]["pnl_pct"] < -25


def test_nopop_uses_scan_price_not_confirm_fresh_entry_when_available():
    """2 Dec 2026 (Ali: "investigate thoroughly, run the A/B test") -- confirmed via replay
    against 83 real historical closes that the 29 Nov 2026 confirm-fresh-entry fix
    (shadow_compound_sim_v3.py / executor/compound_scalper.py) moved the no-pop yardstick:
    entry_mcap became the freshest, often already-elevated price at the moment of opening,
    so a coin that genuinely moved 20-80% (vs. the earlier scan-time price that actually
    triggered the entry) could still read as "never popped" if that move happened before
    the confirm-fresh snapshot was taken. This position opens with entry_mcap=110_000 (the
    confirm-fresh price) but entry_scan_mcap=70_000 (the earlier scan-time price that fired
    the signal) -- mcap then moves to 90_000, which is only 0.818x of entry_mcap (would
    read as no-pop) but 1.286x of entry_scan_mcap (a real pop, correctly exempted)."""
    pl.open_paper("solana", "SCANPOP", "early_compound", "early_compound", 100, 70_000,
                  now=T0, strategy="early", exit_profile="compound")
    book = pl._open()
    pos = book["early_compound:solana:SCANPOP"]
    assert pos["entry_mcap"] == 70_000
    pos["entry_mcap"] = 110_000          # simulate the confirm-fresh re-fetch raising entry
    pos["peak_mcap"] = 110_000
    pos["entry_scan_mcap"] = 70_000      # the earlier scan-time price that triggered entry
    state.set_value(pl.OPEN_KEY, book)

    pl.manage(snap(90_000), now=T0 + 100)   # age 1.67min > no_pop_min 1.5; mult=90k/110k=0.818 (no-pop by old logic)

    sb = pl.scoreboard()
    assert sb["overall"]["n"] == 0, "position must still be OPEN -- the fair scan-price mult (1.286x) clears 1.05x, so no-pop must NOT fire"
    book2 = pl._open()
    assert "early_compound:solana:SCANPOP" in book2, "position should still be open, not closed as a no-pop stop_loss"


def test_nopop_still_fires_normally_when_no_entry_scan_mcap_present():
    """Companion test: every REAL early-lane position (opened via multichain_sniper.py's
    open_paper(), which never sets entry_scan_mcap -- confirmed, that field only exists on
    shadow_compound_sim_v3.py's own separate candidate pipeline) must see NO CHANGE in
    behavior from this fix. Same setup as test_stop_loss_trade_is_a_loss's no-pop cousin,
    but explicitly proving the no-pop path still fires when entry_scan_mcap is absent."""
    pl.open_paper("solana", "REALDEAD", "early_compound", "early_compound", 100, 70_000,
                  now=T0, strategy="early", exit_profile="compound")
    book = pl._open()
    assert "entry_scan_mcap" not in book["early_compound:solana:REALDEAD"]

    pl.manage(snap(71_000), now=T0 + 100)   # age 1.67min > 1.5; mult=71k/70k=1.014 < 1.05 -- genuine no-pop

    sb = pl.scoreboard()
    assert sb["overall"]["n"] == 1
    assert sb["by_exit_type"]["stop_loss"]["n"] == 1
    rows = [r for r in pl._closed() if r["id"] == "early_compound:solana:REALDEAD"]
    assert len(rows) == 1
    assert "no pop after" in rows[0]["close_reason"]


def test_breakeven_lock_then_stop_is_a_win():
    pl.open_paper("solana", "M", "stage1", "score_band_A", 30, 100_000, now=T0)
    pl.manage(snap(160_000), now=T0 + 60)       # lock
    pl.manage(snap(70_000), now=T0 + 120)       # stopped out
    r = pl.scoreboard()["recent"][0]
    assert r["pnl_usd"] > 0                      # stake already recovered -> locked win


def test_rug_written_off_as_full_loss():
    """28 Oct 2026: a position that is NEVER priced from entry now uses the short never-priced
    window (see test_never_priced_since_entry_writes_off_fast), not the long original one --
    this test moved to using that short window for its timing to stay correct."""
    pl.open_paper("solana", "M", "stage1", "score_band_A", 30, 100_000, now=T0)
    for i in range(int(pl.NEVER_PRICED_CYCLES_BEFORE_WRITE_OFF)):
        pl.manage(lambda c, t: None, now=T0 + 20 * (i + 1))
    assert pl.scoreboard()["open_count"] == 1          # a few misses in under 2 min is a hiccup, not a rug
    pl.manage(lambda c, t: None, now=T0 + 20 + pl.NEVER_PRICED_MINUTES_BEFORE_WRITE_OFF * 60 + 1)
    r = pl.scoreboard()["recent"][0]
    assert r["exit_type"] == "written_off" and r["pnl_pct"] == -100.0


def test_never_priced_since_entry_writes_off_fast(monkeypatch):
    """28 Oct 2026 (Ali): robinhood_chain trades were dying at 96% post-restart, ALL with
    last_mcap=None -- never priced even once, yet held for the full 8-min grace period meant
    for a position that WAS pricing fine and then had a brief hiccup. A pool the price source
    never indexes at all is a different, worse situation and should give up far sooner."""
    monkeypatch.setattr(pl, "STATS_SINCE_TS", T0 - 1)
    pl.open_paper("robinhood_chain", "NEW", "early_sprint", "early_sprint", 30, 100_000,
                  now=T0, strategy="early", exit_profile="sprint", module="sprint")
    for i in range(int(pl.NEVER_PRICED_CYCLES_BEFORE_WRITE_OFF)):
        pl.manage(lambda c, t: None, now=T0 + 20 * (i + 1))
    # still within the short never-priced cycle count but not yet the short minute threshold
    assert pl.scoreboard()["open_count"] == 1
    pl.manage(lambda c, t: None,
              now=T0 + 20 + pl.NEVER_PRICED_MINUTES_BEFORE_WRITE_OFF * 60 + 1)
    rows = [r for r in pl._closed() if r["id"] == "early_sprint:robinhood_chain:NEW"]
    assert len(rows) == 1
    r = rows[0]
    assert r["exit_type"] == "written_off"
    assert "never priceable" in r["close_reason"]
    assert r["pnl_pct"] == -100.0


def test_priced_then_goes_dark_keeps_the_longer_grace_period(monkeypatch):
    """Contrast case: a position that DID get priced at least once, then loses its feed, is a
    data hiccup, not dead-on-arrival -- it must keep the full (longer) original grace period,
    not the new short never-priced one."""
    monkeypatch.setattr(pl, "STATS_SINCE_TS", T0 - 1)
    pl.open_paper("robinhood_chain", "WAS_LIVE", "early_sprint", "early_sprint", 30, 100_000,
                  now=T0, strategy="early", exit_profile="sprint", module="sprint")
    pl.manage(snap(100_000), now=T0 + 60)       # priced successfully once
    assert pl.scoreboard()["open_count"] == 1
    # now the feed goes dark -- tick through several cycles past the SHORT never-priced window;
    # must still be open because this position has a real last_mcap and should use the longer
    # grace period, not the short one
    base = T0 + 60
    for i in range(int(pl.UNPRICEABLE_CYCLES_BEFORE_WRITE_OFF)):
        pl.manage(lambda c, t: None, now=base + (pl.NEVER_PRICED_MINUTES_BEFORE_WRITE_OFF * 60) + i + 1)
    assert pl.scoreboard()["open_count"] == 1          # not written off yet -- longer grace applies
    # now wait past the full original long grace period, measured from when it actually went
    # dark (unpriced_since), not from the last successful price -- should finally write off
    unpriced_since = pl._open()["early_sprint:robinhood_chain:WAS_LIVE"]["unpriced_since"]
    pl.manage(lambda c, t: None, now=unpriced_since + pl.UNPRICEABLE_MINUTES_BEFORE_WRITE_OFF * 60 + 30)
    rows = [r for r in pl._closed() if r["id"] == "early_sprint:robinhood_chain:WAS_LIVE"]
    assert len(rows) == 1
    r = rows[0]
    assert r["exit_type"] == "written_off"
    assert "delisted/rugged" in r["close_reason"]


def test_feed_outage_write_off_attempts_real_sell_first_and_uses_real_proceeds(monkeypatch):
    """1 Dec 2026 (Ali: "what happens to a REAL $1,000 stake in a feed outage -- I dont want
    it just vanishing, I want minimum damage, no manual approval, no open-ended wait"): a real
    (live_ok=True) robinhood_chain/base position that was priced once and then lost its feed must
    NOT be silently written off at $0 proceeds the way a never-priced/dead-on-arrival coin is --
    it must attempt one real sell via swap_executor.execute_sell() first (the exact same path
    every normal stop-loss exit already uses), and book whatever REAL proceeds that sell returns.
    This is the minimum-damage path: the DEX pool's own live quote at that moment is the true
    floor the market can offer, which a dashboard going blind cannot change."""
    pl.open_paper("robinhood_chain", "REALCOIN", "early_sprint", "early_sprint", 1000.0, 100_000,
                  now=T0, strategy="early", exit_profile="sprint", module="sprint", live=True)
    book = pl._open()
    pos = book["early_sprint:robinhood_chain:REALCOIN"]
    pos["live_ok"] = True
    pos["live_amount_tokens_original"] = 500_000.0
    pos["live_amount_tokens"] = 500_000.0
    state.set_value(pl.OPEN_KEY, book)

    class _FakeOkResult:
        ok = True
        reason = "sold via fake router quote"
        filled_usd = 410.0          # a real, honest, worse-than-entry price -- not zero, not a guess
        filled_amount_tokens = 500_000.0

    def _fake_execute_sell(chain, token, amount_tokens, reason):
        assert chain == "robinhood_chain" and token == "REALCOIN"
        assert amount_tokens == 500_000.0
        return _FakeOkResult()

    import executor.swap_executor as swap_executor
    monkeypatch.setattr(swap_executor, "execute_sell", _fake_execute_sell)

    pl.manage(snap(100_000), now=T0 + 60)        # priced successfully once
    base = T0 + 60
    for i in range(int(pl.UNPRICEABLE_CYCLES_BEFORE_WRITE_OFF)):
        pl.manage(lambda c, t: None, now=base + i + 1)
    unpriced_since = pl._open()["early_sprint:robinhood_chain:REALCOIN"]["unpriced_since"]
    pl.manage(lambda c, t: None, now=unpriced_since + pl.UNPRICEABLE_MINUTES_BEFORE_WRITE_OFF * 60 + 30)

    rows = [r for r in pl._closed() if r["id"] == "early_sprint:robinhood_chain:REALCOIN"]
    assert len(rows) == 1
    r = rows[0]
    assert r["exit_type"] == "feed_outage_real_sell"
    assert r["proceeds_usd"] == pytest.approx(410.0)
    assert r["pnl_usd"] == pytest.approx(410.0 - 1000.0)          # real, honest loss -- not -1000.0
    assert r["pnl_usd"] != pytest.approx(-1000.0), "must not be a blind 100% write-off"


def test_feed_outage_write_off_falls_back_to_written_off_when_real_sell_fails(monkeypatch):
    """Companion to the test above: when the pool genuinely has no route/liquidity left (a hard
    fact from the chain, not a slow API), the real sell attempt fails and this MUST still close
    the position (never leave it open forever) -- but tagged distinctly from both a normal
    write-off and a successful feed-outage sell, so the two failure modes are never confused in
    the data again."""
    pl.open_paper("robinhood_chain", "DEADCOIN", "early_sprint", "early_sprint", 500.0, 100_000,
                  now=T0, strategy="early", exit_profile="sprint", module="sprint", live=True)
    book = pl._open()
    pos = book["early_sprint:robinhood_chain:DEADCOIN"]
    pos["live_ok"] = True
    pos["live_amount_tokens_original"] = 250_000.0
    pos["live_amount_tokens"] = 250_000.0
    state.set_value(pl.OPEN_KEY, book)

    class _FakeFailResult:
        ok = False
        reason = "no route: pool has zero liquidity"
        filled_usd = None
        filled_amount_tokens = None

    def _fake_execute_sell(chain, token, amount_tokens, reason):
        return _FakeFailResult()

    import executor.swap_executor as swap_executor
    monkeypatch.setattr(swap_executor, "execute_sell", _fake_execute_sell)

    pl.manage(snap(100_000), now=T0 + 60)
    base = T0 + 60
    for i in range(int(pl.UNPRICEABLE_CYCLES_BEFORE_WRITE_OFF)):
        pl.manage(lambda c, t: None, now=base + i + 1)
    unpriced_since = pl._open()["early_sprint:robinhood_chain:DEADCOIN"]["unpriced_since"]
    pl.manage(lambda c, t: None, now=unpriced_since + pl.UNPRICEABLE_MINUTES_BEFORE_WRITE_OFF * 60 + 30)

    rows = [r for r in pl._closed() if r["id"] == "early_sprint:robinhood_chain:DEADCOIN"]
    assert len(rows) == 1
    r = rows[0]
    assert r["exit_type"] == "sell_attempt_failed_pool_dead"
    assert "pool confirmed dead" in r["close_reason"]
    assert r["pnl_usd"] == pytest.approx(-500.0)      # still a full loss -- but now HONESTLY labeled


def test_moonbag_rung_and_trailing():
    pl.open_paper("solana", "M", "stage1", "score_band_A", 30, 100_000, now=T0)
    pl.manage(snap(160_000), now=T0 + 60)       # breakeven lock
    pl.manage(snap(320_000), now=T0 + 120)      # 3x rung (scaled)
    pl.manage(snap(190_000), now=T0 + 180)      # trailing: >35% off 3.2x peak
    r = pl.scoreboard()["recent"][0]
    assert r["exit_type"] == "trailing_stop" and r["pnl_usd"] > 0
    sb = pl.scoreboard()
    assert sb["runners"]["riding"] == 1 and sb["overall"]["n"] == 1   # runner rides on, trade scored
    pl.manage(snap(700_000), now=T0 + 240)      # runner survives the dip and runs to 7x
    pl.manage(snap(300_000), now=T0 + 300)      # -57% from 7x: still riding (deep trail = 75%)
    assert pl.scoreboard()["runners"]["riding"] == 1
    pl.manage(snap(150_000), now=T0 + 360)      # -79% from peak: runner trail exits
    sb = pl.scoreboard()
    assert sb["runners"]["riding"] == 0 and sb["runners"]["n"] == 1 and sb["runners"]["best_multiple"] == 7.0
    assert sb["overall"]["n"] == 1              # runner not double-counted in the win rate


def test_signal_gate_blocks_losing_signal(monkeypatch):
    monkeypatch.setenv("MIN_TRADES_FOR_VERDICT", "3")
    for i in range(3):
        pl.open_paper("solana", f"L{i}", "stage1", "score_band_B", 30, 100_000, now=T0)
    pl.manage(snap(60_000), now=T0 + 60)
    ok, why = pl.signal_allowed("score_band_B")
    assert ok is False and "below" in why
    assert pl.signal_allowed("score_band_A")[0] is True  # no data yet -> allowed


def test_entrypoint_opens_paper_even_when_budget_blocks(monkeypatch):
    import executor.triggers as triggers
    monkeypatch.setattr(triggers.position_state, "stage_committed_usd", lambda stage: 10_000.0)
    r = entrypoint.handle_stage1_candidate("solana", "PB", "A", None, 0, 100_000, signal_coverage=0.9)
    assert r["fired"] is False and "budget" in r["reason"]
    assert pl.scoreboard()["open_count"] == 1


def test_entrypoint_gate_blocks_real_but_keeps_paper(monkeypatch):
    monkeypatch.setattr(pl, "signal_allowed", lambda s: (False, "bad record"))
    r = entrypoint.handle_stage1_candidate("solana", "PG", "A", None, 0, 100_000, signal_coverage=0.9)
    assert r["fired"] is False and "paper-record gate" in r["reason"]
    assert pl.scoreboard()["open_count"] == 1


def test_batch_pricing_one_call_per_chain():
    for i in range(5):
        pl.open_paper("solana", f"B{i}", "stage1", "score_band_A", 30, 100_000, now=T0)
    calls = []

    def batch(chain, tokens):
        calls.append((chain, len(tokens)))
        return {t: {"marketCap": 40_000, "liquidity": {"usd": 50_000}} for t in tokens}
    pl.manage(now=T0 + 60, batch_fn=batch)
    assert calls == [("solana", 5)]
    assert pl.scoreboard()["overall"]["n"] == 5        # all stopped out at -60%


def test_paper_entry_sanity_rebase():
    pl.open_paper("solana", "B", "stage1", "score_band_B", 30, 6_300, now=T0)
    pl.manage(snap(20_000_000), now=T0 + 60)          # 3,173x in a minute = data mismatch
    pos = pl._open()["stage1:solana:B"]
    assert pos["entry_mcap"] == 20_000_000 and pos["entry_mcap_original"] == 6_300
    assert pl.scoreboard()["overall"]["n"] == 0       # no fake win booked


def test_entry_rebase_rejects_near_zero_garbled_read():
    """27 Oct 2026 fix: a REAL incident -- the entry-sanity rebase used to trust whatever the new
    live read was, with no floor on it being plausible. One core1 trade had its real ~$59,303 entry
    rebased onto a garbled $0.04 read, turning a $10.76 stake into a fictional $10,152,470 'win' once
    any real price came back in against that near-zero base. A bad read is worse than keeping the
    original entry -- the rebase must now refuse an implausibly-tiny proposed entry_mcap, so the
    position is priced/exited against its REAL entry instead (here: correctly stopped out for a
    bounded, real loss of the stake -- not a fabricated multi-million-dollar 'win')."""
    pl.open_paper("solana", "GARBLE", "early_core1", "early_core1", 10.76, 59_303.35,
                  strategy="early", exit_profile="core1", module="core1", now=T0)
    pl.manage(snap(0.04), now=T0 + 60)          # the garbled near-zero read
    rows = pl.module_rows("core1", include_runners=True)
    assert rows, "position should have closed (correctly stopped out against its real entry)"
    # the bug produced pnl_usd = +10,152,470.17 on a $10.76 stake -- any bounded, real-scale
    # loss or win here proves the rebase guard held; a multi-digit-thousand swing proves it didn't.
    assert -10.76 <= rows[0]["pnl_usd"] <= 100, f"pnl_usd={rows[0]['pnl_usd']} -- rebase guard failed"
    assert rows[0]["pnl_usd"] < 0 and rows[0]["win"] is False


def test_pre_fix_trades_excluded_from_stats(monkeypatch):
    pl.open_paper("solana", "OLD", "stage1", "score_band_B", 30, 100_000, now=T0)
    pl.manage(snap(40_000), now=T0 + 60)                    # a loss, opened "before the fix"
    assert pl.scoreboard()["overall"]["n"] == 1
    monkeypatch.setattr(pl, "STATS_SINCE_TS", T0 + 1)
    assert pl.scoreboard()["overall"]["n"] == 0             # excluded from win rate
    assert len(pl._closed_raw()) == 1                        # but kept for history


def test_liquidity_collapse_never_books_fake_profit():
    """Oct 13 2026: a drained pool with a glitched huge mcap read booked +$505 on a $30 stake."""
    pl.open_paper("solana", "TOKX", "early_sprint", "early_sprint", 30.0, 23_000, strategy="early",
                  exit_profile="sprint", module="sprint", now=T0)
    pl.manage(snapshot_fn=snap(460_000, liq=0), now=T0 + 120)
    rows = pl.module_rows("sprint", include_runners=True)
    assert rows and rows[0]["pnl_usd"] < 0 and rows[0]["close_reason"].startswith("liquidity")

def test_sell_caps_impossible_mult_instead_of_booking_fake_millions():
    """23 Dec 2026 (Ali, 'fix all' -- real-data bug found via reasons_summary.py's solana
    section): 3 real closes in logs/trade_reasons.jsonl showed pnl_usd in the millions off
    $14-91 stakes (e.g. $27.01 -> $4,637,251.46 pnl_usd, a 171,686x 'return' on a 13.9s hold).
    Root cause: _sell()'s mult = mcap / entry_mcap had no upper bound once
    price_sanity.accept_dict() eventually accepted a persistent feed-glitch jump as real (its
    own MAX_SKIPS=3 rule is designed to do exactly that for a genuine run). MAX_SELL_MULT
    (1000x) is set far above the single biggest legitimate historical win (204.6x) and far
    below these corrupted rows, so a feed glitch is now clamped instead of booking an
    impossible paper 'win'."""
    pos = {"id": "test:corrupted", "usd": 27.01, "entry_mcap": 4194.0, "remaining": 1.0,
           "cost_pct": 0.0, "proceeds_usd": 0.0, "events": []}
    bad_mcap = 4194.0 * 171_686.47   # reproduces the real corrupted read, scaled off the real stake
    pl._sell(pos, 1.0, bad_mcap, "test glitch", T0)
    assert pos["proceeds_usd"] <= pos["usd"] * pl.MAX_SELL_MULT + 1e-6
    assert pos["proceeds_usd"] == pytest.approx(27.01 * 1000.0, rel=1e-6)


def test_sell_does_not_clip_a_legitimate_large_win():
    """Companion to the cap test above: the single biggest real historical win (204.6x) must
    pass through MAX_SELL_MULT completely untouched -- the cap exists for feed-glitch payouts
    far beyond anything real, never for a genuine moonshot."""
    pos = {"id": "test:legit", "usd": 100.0, "entry_mcap": 1000.0, "remaining": 1.0,
           "cost_pct": 0.0, "proceeds_usd": 0.0, "events": []}
    legit_mcap = 1000.0 * 204.6
    pl._sell(pos, 1.0, legit_mcap, "test legit", T0)
    assert pos["proceeds_usd"] == pytest.approx(100.0 * 204.6, rel=1e-6)


def test_legacy_paper_traders_retired_by_default(monkeypatch):
    monkeypatch.setenv("LEGACY_PAPER_ENABLED", "false")
    assert pl.open_paper("solana", "TOKL", "stage1", "score_band_A", 25.0, 50_000, strategy="scalper") is None
    assert pl.open_paper("solana", "TOKE", "early_sprint", "early_sprint", 25.0, 50_000, strategy="early",
                         exit_profile="sprint", module="sprint") is not None


def test_early_no_pop_exits_fast_before_hard_stop():
    """28 Oct 2026 (Ali): full-history solana analysis -- 55.1% of stop_loss losses ($3,829 of
    $5,924 total) never moved above 1.05x even once before eventually crashing to the -65% hard
    stop at a median 89 seconds. A coin showing zero upward movement past EARLY_NO_POP_MIN minutes
    should be cut there instead of riding the full distance to the hard stop."""
    T0 = 1_790_700_000.0
    pl.open_paper("solana", "NOPOP", "early_sprint", "early_sprint", 30, 100_000,
                  now=T0, strategy="early", exit_profile="sprint", module="sprint")
    # flat at 1.02x, past the default 1.5-minute no-pop window
    pl.manage(snap(102_000), now=T0 + 100)
    rows = [r for r in pl._closed_raw() if r["id"] == "early_sprint:solana:NOPOP"]
    assert len(rows) == 1
    r = rows[0]
    assert r["exit_type"] == "stop_loss"
    assert "no pop" in r["close_reason"]
    # cut at ~1.02x, not ridden down to the -65% hard stop
    assert r["pnl_pct"] > -50.0


def test_early_no_pop_does_not_fire_on_a_real_early_mover():
    """Contrast: a coin that DOES pop above the no-pop threshold early must not be cut by this
    rule -- it should keep riding per the normal ladder/trailing-stop logic."""
    T0 = 1_790_700_000.0
    pl.open_paper("solana", "POPPED", "early_sprint", "early_sprint", 30, 100_000,
                  now=T0, strategy="early", exit_profile="sprint", module="sprint")
    pl.manage(snap(150_000), now=T0 + 100)
    assert "early_sprint:solana:POPPED" in pl._open()


def test_early_no_pop_does_not_fire_before_the_window_elapses():
    """Contrast: a coin still flat but UNDER the no-pop minutes threshold hasn't had enough time
    to judge yet -- must not be cut prematurely."""
    T0 = 1_790_700_000.0
    pl.open_paper("solana", "TOOSOON", "early_sprint", "early_sprint", 30, 100_000,
                  now=T0, strategy="early", exit_profile="sprint", module="sprint")
    pl.manage(snap(100_500), now=T0 + 30)   # only 30s in, well under the 1.5-min window
    assert "early_sprint:solana:TOOSOON" in pl._open()
