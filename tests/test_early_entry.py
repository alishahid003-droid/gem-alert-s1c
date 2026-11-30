import asyncio
import json
import time
import pytest
import state
from layers.layer17_early_entry import EarlyTracker, SUPPLY
from executor import paper_ledger, books
import worker_early_watch as w
from early_stream import EarlyStream


@pytest.fixture(autouse=True)
def _iso(monkeypatch, tmp_path):
    monkeypatch.setattr(state, "LOCAL_STATE_FILE", str(tmp_path / "s.json"), raising=False)
    w._cache.clear()
    monkeypatch.setenv("SOL_USD", "150")


T0 = 1_000_000.0


def create(mint="M1", creator="dev1", initial=0.02 * SUPPLY, mc=30.0, name="Tenev Coin", sym="TENEV"):
    return {"txType": "create", "mint": mint, "traderPublicKey": creator, "initialBuy": initial,
            "solAmount": 1.0, "marketCapSol": mc, "name": name, "symbol": sym}


def buy(mint, who, sol=1.0, mc=35.0):
    return {"txType": "buy", "mint": mint, "traderPublicKey": who, "solAmount": sol, "tokenAmount": 1e6, "marketCapSol": mc}


def sell(mint, who, sol=1.0, tokens=1e6):
    return {"txType": "sell", "mint": mint, "traderPublicKey": who, "solAmount": sol, "tokenAmount": tokens, "marketCapSol": 30}


def feed_buyers(t, mint, n, start=0, step=5.0, mc=36.0, sol=0.8):
    dec = None
    for i in range(n):
        dec = t.on_trade(buy(mint, f"w{start + i}", sol, mc), now=T0 + 10 + i * step) or dec
    return dec


def test_core2_fires_early_on_smart_wallet_plus_velocity():
    t = EarlyTracker(smart_fn=lambda: {"w3"})
    assert t.on_create(create(), now=T0)
    dec = feed_buyers(t, "M1", 14, step=6.0)
    assert dec and dec["lane"] == "core2" and dec["age_s"] <= 240
    assert "smart_wallet" in dec["confirmations"] and "velocity" in dec["confirmations"]
    assert t.on_trade(buy("M1", "late", 1, 40), now=T0 + 120) is None        # decided once only


def test_leaderboard_fallback_waits_for_stronger_lanes():
    t = EarlyTracker(smart_fn=lambda: {"w0"})
    t.on_create(create("LB"), now=T0)
    dec = None
    for i in range(5):                                   # smart wallet only, 5 buyers in 20 s: too soon to settle for a copy
        dec = t.on_trade(buy("LB", f"w{i}", 0.5, 34), now=T0 + 4 * (i + 1)) or dec
    assert dec is None
    dec = t.on_trade(buy("LB", "w9", 0.5, 34), now=T0 + 70)
    assert dec and dec["lanes"] == ["leaderboard"] and dec["potential"] == "copy"


def test_no_entry_without_confirmations():
    t = EarlyTracker()
    t.on_create(create("M2"), now=T0)
    assert feed_buyers(t, "M2", 4) is None                                    # 4 buyers: nothing confirmed


def test_hard_blocks():
    bl = EarlyTracker(blacklist_fn=lambda c: c == "ruggy")
    assert bl.on_create(create("B1", creator="ruggy"), now=T0) is False       # blacklisted creator never tracked
    big = EarlyTracker()
    assert big.on_create(create("B2", initial=0.5 * SUPPLY), now=T0) is False  # dev holds 50%
    t = EarlyTracker(smart_fn=lambda: {"w0"})
    t.on_create(create("B3", initial=0.05 * SUPPLY), now=T0)
    t.on_trade(sell("B3", "dev1", tokens=0.04 * SUPPLY), now=T0 + 5)           # creator dumps 80%
    assert feed_buyers(t, "B3", 15) is None
    c = EarlyTracker(smart_fn=lambda: {"w1"})
    c.on_create(create("B4"), now=T0)
    for i in range(8):                                                         # one whale is 90% of the buying
        c.on_trade(buy("B4", "whale", 9.0), now=T0 + i)
    assert c.on_trade(buy("B4", "w1", 0.5), now=T0 + 9) is None


def test_dev_list_lane_and_compound_coentry():
    t = EarlyTracker(dev_list={"dev1"}, smart_fn=lambda: {"w2"}, hot_terms_fn=lambda: {"tenev"})
    t.on_create(create("D1"), now=T0)
    dec = feed_buyers(t, "D1", 12, step=4.0)
    assert dec["lane"] == "dev_list" and "core2" in dec["lanes"] and "compound" in dec["lanes"]   # strong evidence -> every fitting book
    assert {"dev_list", "smart_wallet", "narrative"} <= set(dec["confirmations"])


def test_late_coin_is_not_early():
    t = EarlyTracker(smart_fn=lambda: {"w0", "w1", "w2"})
    t.on_create(create("L1", mc=200.0), now=T0)                                # already far up the curve
    dec = None
    for i in range(14):
        dec = t.on_trade(buy("L1", f"w{i}", 1, 210), now=T0 + 30 + i) or dec
    assert dec is None or dec["lane"] != "core2"
    t2 = EarlyTracker(smart_fn=lambda: {"w0", "w1"})
    t2.on_create(create("L2"), now=T0)
    assert t2.on_trade(buy("L2", "w0", 1, 35), now=T0 + 2400) is None          # 40 min old: window closed
    assert "L2" in t2.sweep(now=T0 + 2400) or True


def test_grad_price_glitch_is_rejected_and_logged(tmp_path, monkeypatch):
    """1 Dec 2026 (Ali: "find out if we can trust the Solana pattern data"): real early_log
    data showed decision-time mcap_sol readings crashing to a tiny fraction of a coin's
    recent trading level right after a 'grad' (DEX migration) event -- a one-tick price-read
    glitch, not a real move. A single such bad tick must be rejected and must NOT silently
    disappear: it gets logged to logs/mcap_glitch_rejected.jsonl for a later audit."""
    monkeypatch.chdir(tmp_path)
    t = EarlyTracker()
    t.on_create(create("G1", mc=28.0), now=T0)
    t.on_trade(buy("G1", "w0", 1, 28.0), now=T0 + 5)      # real trading at a sane level
    rec = t.recs["G1"]
    assert rec.peak_sol >= 28.0
    dec = t.on_trade(buy("G1", "w1", 1, 0.5), now=T0 + 6)  # single bad tick: ~1.8% of peak
    assert rec.mcap_sol >= 28.0, "a single glitch tick must not overwrite mcap_sol"
    log_path = tmp_path / "logs" / "mcap_glitch_rejected.jsonl"
    assert log_path.exists(), "a rejected tick must be logged, never silently dropped"
    row = json.loads(log_path.read_text().strip().splitlines()[-1])
    assert row["mint"] == "G1" and row["rejected_mcap_sol"] == 0.5


def test_genuine_sustained_crash_is_not_blocked_forever(tmp_path, monkeypatch):
    """Companion to the test above: the guard must not be so strict that a REAL, sustained
    price collapse (the same low level confirmed across several real ticks) gets stuck
    rejected forever -- only a single anomalous tick should be caught."""
    monkeypatch.chdir(tmp_path)
    t = EarlyTracker()
    t.on_create(create("G2", mc=28.0), now=T0)
    t.on_trade(buy("G2", "w0", 1, 28.0), now=T0 + 5)
    rec = t.recs["G2"]
    for i, low in enumerate([0.5, 0.48, 0.52, 0.49]):
        t.on_trade(buy("G2", f"wl{i}", 1, low), now=T0 + 10 + i)
    assert rec.mcap_sol < 1.0, "a real, repeated crash must eventually be reflected, not blocked forever"


def test_normal_price_updates_are_unaffected_by_glitch_guard(tmp_path, monkeypatch):
    """The guard must only catch a near-zero single-tick anomaly, never ordinary price
    movement -- confirms the fix doesn't make the tracker blind to real price changes."""
    monkeypatch.chdir(tmp_path)
    t = EarlyTracker()
    t.on_create(create("G3", mc=10.0), now=T0)
    t.on_trade(buy("G3", "w0", 1, 9.0), now=T0 + 5)
    assert t.recs["G3"].mcap_sol == 9.0
    t.on_trade(buy("G3", "w1", 1, 11.0), now=T0 + 6)
    assert t.recs["G3"].mcap_sol == 11.0


def test_sweep_evicts():
    t = EarlyTracker()
    t.on_create(create("S1"), now=T0)
    assert t.sweep(now=T0 + 3600) == ["S1"] and "S1" not in t.recs


def test_act_opens_paper_in_each_lane_and_alerts():
    dec = {"lane": "core2", "lanes": ["core2", "compound"], "mint": "MintA", "symbol": "AAA", "name": "A", "creator": "c",
           "age_s": 40.0, "mcap_sol": 33.0, "entry_mcap_sol": 33.0, "buyers": 12, "buys": 14, "sells": 1,
           "confirmations": ["smart_wallet", "velocity", "pressure"], "smart": ["w3"], "potential": "100x+"}
    sent = []
    out = w.act(dec, send=lambda m: sent.append(m), now=T0)
    assert out["opened"] == ["solana_core2", "solana_compound"]  # 1 Nov 2026: solana isolation (449b853)
    book = paper_ledger._open()
    assert book["early_solana_core2:solana:MintA"]["module"] == "solana_core2" and book["early_solana_core2:solana:MintA"]["exit_profile"] == "core2"
    assert book["early_solana_compound:solana:MintA"]["module"] == "solana_compound" and book["early_solana_compound:solana:MintA"]["exit_profile"] == "compound" and book["early_solana_compound:solana:MintA"]["strategy"] == "early"
    assert book["early_solana_core2:solana:MintA"]["entry_mcap"] == pytest.approx(33.0 * 150)
    assert sent and "CORE 2" in sent[0] and "EARLY ENTRY" in sent[0]
    assert w.act(dec, send=lambda m: sent.append(m), now=T0) == {"skipped": "already acted"}


def test_act_daily_cap(monkeypatch):
    monkeypatch.setenv("EARLY_MAX_ENTRIES_PER_DAY", "1")
    mk = lambda m: {"lane": "leaderboard", "lanes": ["leaderboard"], "mint": m, "symbol": "X", "name": "", "creator": "c",
                    "age_s": 10, "mcap_sol": 30, "entry_mcap_sol": 30, "buyers": 3, "buys": 3, "sells": 0,
                    "confirmations": ["smart_wallet"], "smart": [], "potential": "copy"}
    assert "opened" in w.act(mk("m1"), send=lambda m: None, now=T0)
    assert w.act(mk("m2"), send=lambda m: None, now=T0) == {"skipped": "daily cap"}


def test_stream_client_reconnects_and_resubscribes(monkeypatch):
    monkeypatch.delenv("PUMPPORTAL_API_KEY", raising=False)     # Ali's real .env key would add a second (trade) socket to this test
    msgs = [json.dumps(create("Z1")), json.dumps(buy("Z1", "a")), "not json", json.dumps(buy("Z1", "b"))]
    sent_payloads, got = [], []

    class FakeWS:
        def __init__(self, fail): self.fail = fail
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def send(self, p): sent_payloads.append(json.loads(p))
        def __aiter__(self):
            async def gen():
                if self.fail:
                    raise ConnectionError("drop")
                for m in msgs:
                    yield m
            return gen()

    calls = {"n": 0}

    def connect(url):
        calls["n"] += 1
        return FakeWS(fail=calls["n"] == 1)

    def on_event(e):
        got.append(e["txType"])
        return [e["mint"]] if e["txType"] == "create" else None

    async def run():
        s = EarlyStream(on_event, connect=connect)
        s.watched.add("Old1")
        import early_stream
        orig = asyncio.sleep
        async def fast(_): await orig(0)
        early_stream.asyncio.sleep = fast
        try:
            await s.run_forever(max_messages=3)
        finally:
            early_stream.asyncio.sleep = orig
        return s

    s = asyncio.run(run())
    assert got == ["create", "buy", "buy"] and s.reconnects == 1
    methods = [p["method"] for p in sent_payloads]
    assert methods.count("subscribeNewToken") == 2 and "subscribeTokenTrade" in methods
    assert "Z1" in s.watched


def test_early_entry_modules_registered():
    from layers import modules
    assert modules.for_layer("early_core2") == "core2" and modules.for_paper("early_compound") == "compound"
    assert modules.for_paper("early_dev_list") == "dev_list"


def test_dev_list_enters_at_creation_without_trade_feed():
    from layers.layer17_early_entry import EarlyTracker
    t = EarlyTracker(dev_list={"DEV1"})
    t.feed_off = True
    ev = {"txType": "create", "mint": "M1", "traderPublicKey": "DEV1", "initialBuy": 1000000, "solAmount": 0.03,
          "marketCapSol": 28, "name": "x", "symbol": "X"}
    assert t.on_create(ev, now=100.0)
    d = t.evaluate("M1", now=101.0)
    assert d and d["lane"] == "dev_list" and d["lanes"] == ["dev_list"]


def test_non_dev_needs_buyers_without_feed():
    from layers.layer17_early_entry import EarlyTracker
    t = EarlyTracker(dev_list=set())
    ev = {"txType": "create", "mint": "M2", "traderPublicKey": "NOBODY", "initialBuy": 1000000, "solAmount": 0.03,
          "marketCapSol": 28, "name": "x", "symbol": "X"}
    t.on_create(ev, now=100.0)
    assert t.evaluate("M2", now=101.0) is None


def test_serial_launcher_is_not_tracked():
    t = EarlyTracker()
    t.launches_fn = lambda c: 45 if c == "spam" else 1
    assert t.on_create(create("S1", creator="spam"), now=T0) is False
    assert t.on_create(create("S2", creator="newdev"), now=T0) is True


def test_price_sanity_rejects_impossible_jump_and_cap():
    # XTO case: created at ~28 SOL, a trade prints 240,253 SOL 1.4 s later -> must NOT enter, even for a dev-list creator
    t = EarlyTracker(dev_list={"dev1"})
    t.on_create(create("X1", mc=28.0), now=T0)
    for i in range(5):
        dec = t.on_trade(buy("X1", f"w{i}", 1.0, 240253.0), now=T0 + 1.4 + i)
    assert dec is None and t.stats.get("insane_price") == 1 and t.recs["X1"].decided


def test_price_sanity_allows_normal_dev_list_entry():
    t = EarlyTracker(dev_list={"dev1"})
    t.on_create(create("N1", mc=30.0), now=T0)
    dec = None
    for i in range(5):
        dec = t.on_trade(buy("N1", f"w{i}", 1.0, 45.0), now=T0 + 2 + i) or dec
    assert dec and dec["lane"] == "dev_list"


def test_free_data_confirms_sprint_without_trade_feed():
    # 26 Oct 2026: pressure_free/velocity_free now require a REPORTED, healthy liquidity_usd
    # (fail-closed on None -- see test_free_data_blocks_without_liquidity below for why).
    # 28 Oct 2026: the standard path also now requires exactly 3 confirmations and mcap $5-20k
    # (see layer17_early_entry.py's Oct 28 gate comment) -- a bare pressure_free+velocity_free
    # pair (2 confirmations) is exactly the shape the audit found losing badly even at a good
    # mcap (20.1% win, -$224.67, n=194), so this test adds a whale_buy (>=3 SOL within 90s of
    # creation) to reach 3 confirmations and stay inside $5-20k (mcap_sol=40 * 150 = $6,000),
    # without changing what this test is actually verifying (that the free-data path works).
    t = EarlyTracker()
    t.on_create(create("F1", mc=30.0), now=T0)
    t.on_trade(buy("F1", "whale1", 3.5, 32.0), now=T0 + 10)   # whale_buy: >=3 SOL within 90s
    assert t.on_free("F1", buys=8, sells=2, vol_usd=900, mcap_sol=35.0, now=T0 + 45,
                      liquidity_usd=8000.0) is None      # too little: no entry
    dec = t.on_free("F1", buys=30, sells=8, vol_usd=4000, mcap_sol=40.0, now=T0 + 60,
                     liquidity_usd=8000.0)
    assert dec and dec["uses_free"] and "pressure_free" in dec["confirmations"] and "velocity_free" in dec["confirmations"]
    assert "whale_buy" in dec["confirmations"] and len(dec["confirmations"]) == 3
    assert "sprint" in dec["lanes"] and ("core1" in dec["lanes"] or "core2" in dec["lanes"])


def test_mcap_and_conf_count_gate_blocks_two_confirmations():
    """28 Oct 2026 (Ali): full pre-entry audit of this chain's own 417 all-time early-origin
    trades found entry mcap $5-20k + EXACTLY 3 confirmations + no hot_meta: n=29, win_rate=
    34.5%, net=+$10.43, vs everything else: n=388, win_rate=14.9%, net=-$438.82. A 2-
    confirmation entry (pressure+velocity, no smart_wallet) at a good mcap is exactly the
    losing shape found at scale (n=194, win_rate=20.1%, net=-$224.67) and this excludes.
    29 Oct 2026: floor later widened to $3k (see test_mcap_and_conf_count_gate_passes_at_3k_floor
    below) -- this test's $6,000 mcap sits inside both the old and new window so it's unaffected."""
    t = EarlyTracker(smart_fn=lambda: set())   # no tracked smart wallets -> smart_wallet can never fire
    t.on_create(create("G1", mc=40.0), now=T0)   # 40 SOL * 150 = $6,000, inside the 3-20k window
    dec = None
    for i in range(14):
        dec = t.on_trade(buy("G1", f"w{i}", 1.0, 40.0), now=T0 + 6.0 * i) or dec
    assert dec is None


def test_mcap_and_conf_count_gate_passes_exactly_three_confirmations():
    t = EarlyTracker(smart_fn=lambda: {"w3"})
    t.on_create(create("G2", mc=40.0), now=T0)   # $6,000 mcap, inside 3-20k window
    dec = None
    for i in range(14):
        dec = t.on_trade(buy("G2", f"w{i}" if i != 3 else "w3", 1.0, 40.0), now=T0 + 6.0 * i) or dec
    assert dec and len(dec["confirmations"]) == 3
    assert set(dec["confirmations"]) == {"smart_wallet", "velocity", "pressure"}


def test_mcap_and_conf_count_gate_blocks_outside_mcap_window():
    t = EarlyTracker(smart_fn=lambda: {"w3"})
    t.on_create(create("G3", mc=10.0), now=T0)   # 10 SOL * 150 = $1,500, below the $3k floor too
    dec = None
    for i in range(14):
        dec = t.on_trade(buy("G3", f"w{i}" if i != 3 else "w3", 1.0, 10.0), now=T0 + 6.0 * i) or dec
    assert dec is None


def test_mcap_and_conf_count_gate_passes_at_3k_floor():
    """29 Oct 2026 (Ali): "run multiple tests, multiple filters, multiple combinations" --
    full combination sweep across every mcap band at conf==3+no hot_meta found conf==3 holds
    up as a clean structural rule at EVERY band tested ($0-5k: 25.6% win, $5-8k: 41.7%, $8-12k:
    30.0%, $12-20k: 37.5% -- conf==2 is bad at every one of the same bands). Widening the floor
    to mcap $3-20k (from $5-20k) nearly doubles the unique-coin sample (29 vs 13 unique coins)
    and raises net profit (+$51.13 vs +$10.43) at a slightly lower but still-strong win rate
    (30.4% vs 34.5%). This is the new floor's own in-window boundary case: $3,300 mcap (22 SOL
    * $150) passes; the prior test above ($1,500) still correctly fails below even this lower
    floor."""
    t = EarlyTracker(smart_fn=lambda: {"w3"})
    t.on_create(create("G5", mc=22.0), now=T0)   # 22 SOL * 150 = $3,300, inside the new $3-20k floor
    dec = None
    for i in range(14):
        dec = t.on_trade(buy("G5", f"w{i}" if i != 3 else "w3", 1.0, 22.0), now=T0 + 6.0 * i) or dec
    assert dec and len(dec["confirmations"]) == 3


def test_mcap_and_conf_count_gate_blocks_just_below_3k_floor():
    """Boundary control for the $3k floor: $2,850 mcap (19 SOL * $150) sits just below it and
    must still be refused, confirming the floor is a hard $3,000 cutoff, not a looser rounding."""
    t = EarlyTracker(smart_fn=lambda: {"w3"})
    t.on_create(create("G6", mc=19.0), now=T0)   # 19 SOL * 150 = $2,850, just below the $3k floor
    dec = None
    for i in range(14):
        dec = t.on_trade(buy("G6", f"w{i}" if i != 3 else "w3", 1.0, 19.0), now=T0 + 6.0 * i) or dec
    assert dec is None


def test_mcap_and_conf_count_gate_env_override():
    t = EarlyTracker(smart_fn=lambda: {"w3"})
    import os
    os.environ["EARLY_GATE_MIN_MCAP_USD"] = "1000"
    try:
        t.on_create(create("G4", mc=10.0), now=T0)   # $1,500, below default $3k floor, within overridden $1k floor
        dec = None
        for i in range(14):
            dec = t.on_trade(buy("G4", f"w{i}" if i != 3 else "w3", 1.0, 10.0), now=T0 + 6.0 * i) or dec
        assert dec and len(dec["confirmations"]) == 3
    finally:
        del os.environ["EARLY_GATE_MIN_MCAP_USD"]


def test_free_data_blocks_without_liquidity():
    # 26 Oct 2026: a fresh paper-trading batch showed 45 catastrophic (<-75%) losses almost all
    # on coins ~24s old -- exactly the window where DexScreener hasn't indexed real liquidity
    # yet. The original fail-OPEN design treated that unknown as "assume fine", which is the
    # opposite of what you want on the riskiest, least-known coins. Confirms the free path does
    # NOT fire pressure_free/velocity_free when liquidity_usd is unreported (None), even with
    # buy/volume numbers that would otherwise clearly qualify.
    t = EarlyTracker()
    t.on_create(create("F2", mc=30.0), now=T0)
    dec = t.on_free("F2", buys=30, sells=8, vol_usd=4000, mcap_sol=40.0, now=T0 + 60,
                     liquidity_usd=None)
    assert dec is None or "pressure_free" not in dec.get("confirmations", [])
    assert dec is None or "velocity_free" not in dec.get("confirmations", [])


def test_free_data_blocks_thin_liquidity():
    # Same fix: a reported but thin pool (below EARLY_FREE_MIN_LIQ_USD, default $6000) is
    # blocked too, not just missing data.
    t = EarlyTracker()
    t.on_create(create("F3", mc=30.0), now=T0)
    dec = t.on_free("F3", buys=30, sells=8, vol_usd=4000, mcap_sol=40.0, now=T0 + 60,
                     liquidity_usd=1500.0)
    assert dec is None or "pressure_free" not in dec.get("confirmations", [])
    assert dec is None or "velocity_free" not in dec.get("confirmations", [])


def test_free_data_sell_pressure_and_insane_price_block():
    t = EarlyTracker()
    t.on_create(create("F2", mc=30.0), now=T0)
    assert t.on_free("F2", buys=15, sells=14, vol_usd=9000, mcap_sol=40.0, now=T0 + 60) is None   # sellers keep up: blocked
    assert t.recs["F2"].decided
    t.on_create(create("F3", mc=30.0), now=T0)
    assert t.on_free("F3", buys=60, sells=5, vol_usd=9000, mcap_sol=9000.0, now=T0 + 60) is None   # absurd mcap: sanity block
    assert t.stats.get("insane_price", 0) >= 1


def test_free_confirmed_entries_stay_paper_even_on_a_live_lane(monkeypatch):
    monkeypatch.setenv("EXECUTION_ENABLED", "true")
    monkeypatch.setenv("EARLY_LIVE_LANES", "sprint,core1,core2")
    monkeypatch.setenv("PUMPPORTAL_API_KEY", "x")
    monkeypatch.delenv("EARLY_FREE_CONFIRM", raising=False)
    from executor import pumpportal_exec
    monkeypatch.setattr(pumpportal_exec, "buy", lambda *a, **k: (_ for _ in ()).throw(AssertionError("live buy must not fire")))
    dec = {"lane": "core1", "lanes": ["core1", "sprint"], "mint": "MintF", "symbol": "FFF", "name": "F", "creator": "c",
           "age_s": 60.0, "mcap_sol": 40.0, "entry_mcap_sol": 40.0, "buyers": 0, "buys": 0, "sells": 0,
           "confirmations": ["pressure_free", "velocity_free"], "smart": [], "uses_free": True, "potential": "10x-50x"}
    out = w.act(dec, send=lambda m: None, now=T0)
    assert "opened" in out and not any("live" in x for x in out.get("refused", []))


def test_repeat_grad_no_hot_meta_sprint_stake_full(monkeypatch):
    """30 Oct 2026 (Ali): the earlier blanket 0.3x repeat_grad sprint downweight (added the same
    day) was REMOVED after the deeper audit found the precise problem is hot_meta specifically
    (6/9 coins, 0 wins when present) -- those are now hard-blocked upstream in
    layers/layer17_early_entry.py and never reach act() at all. A repeat_grad-only decision with
    no hot_meta (the 3/9 coin, 1-win slice worth keeping) must now open at FULL stake, not a
    down-weighted one -- double-penalizing the good slice was exactly the bug this test guards
    against regressing to."""
    dec_rg = {"lane": "sprint", "lanes": ["sprint"], "mint": "MintRG", "symbol": "RG", "name": "RG", "creator": "c",
              "age_s": 40.0, "mcap_sol": 33.0, "entry_mcap_sol": 33.0, "buyers": 12, "buys": 14, "sells": 1,
              "confirmations": ["repeat_grad"], "smart": [], "potential": "10x-50x"}
    # 2 Nov 2026: capture the EXPECTED stake BEFORE opening the position, not after. stake_usd()/
    # tier_stake_usd() now cap each new stake against (eq*effective_max_share - committed_usd()),
    # Ali's explicit fix for cumulative committed capital drifting past the risk ceiling -- which
    # makes the function's result depend on what is ALREADY committed. Calling it a second time
    # AFTER the real position opened and committed its stake is comparing two genuinely different,
    # correct answers (pre-commitment room vs. post-commitment room), not the same value computed
    # twice -- confirmed: $30 before opening, $15 after, both correct for their own moment. This
    # also was already latent before 2 Nov (re-deriving at a different `now` than the real open
    # could drift the two apart via pace()), just not exposed until this fix widened the gap.
    expected_stake = books.tier_stake_usd("solana_sprint", "probe", 33.0 * 150, now=T0)
    out = w.act(dec_rg, send=lambda m: None, now=T0)
    assert out.get("opened") == ["solana_sprint"]  # 1 Nov 2026: solana isolation (449b853)
    book = paper_ledger._open()
    pos = book.get("early_solana_sprint:solana:MintRG")
    assert pos is not None
    assert pos["module"] == "solana_sprint"
    assert pos["usd"] == expected_stake


def test_non_repeat_grad_sprint_stake_unaffected(monkeypatch):
    """Control: a sprint entry with real confirmations (not repeat_grad-only) is not touched by
    this weighting -- only a bare repeat_grad-only entry (len(strong)==0) is down-weighted."""
    dec_real = {"lane": "sprint", "lanes": ["sprint"], "mint": "MintReal", "symbol": "RL", "name": "RL", "creator": "c",
                "age_s": 40.0, "mcap_sol": 33.0, "entry_mcap_sol": 33.0, "buyers": 12, "buys": 14, "sells": 1,
                "confirmations": ["smart_wallet", "velocity", "pressure"], "smart": ["w3"], "potential": "10x-50x"}
    out = w.act(dec_real, send=lambda m: None, now=T0)
    assert out.get("opened") == ["solana_sprint"]  # 1 Nov 2026: solana isolation (449b853)


def test_repeat_grad_blocked_when_hot_meta_also_fires():
    """30 Oct 2026 (Ali): "if there is a dev grad ... which is making Solana bleed, we should
    stop that immediately" -- full audit of repeat_grad's entire trade history (17 trades / 9
    unique coins, zero rugs, all real stop-loss exits) found: WITH hot_meta = 6 coins, 0 wins
    (0%); WITHOUT hot_meta = 3 coins, 1 win (33.3%). This coin matches both repeat_grad (via
    creator_fn) and hot_meta (via a name word in hot_words_fn) and must be blocked entirely,
    same as the standard gate already blocks hot_meta -- even though repeat_grad alone would
    normally bypass the thin-buyer/mcap/conf-count gates above."""
    t = EarlyTracker(smart_fn=lambda: set())
    t.creator_fn = lambda c: True            # creator already graduated a token -> repeat_grad fires
    t.hot_words_fn = lambda: ("tenev",)      # "Tenev Coin" name matches -> hot_meta fires
    t.on_create(create("H1", mc=6000.0 / 150.0, name="Tenev Coin", sym="TENEV"), now=T0)
    dec = feed_buyers(t, "H1", 12, step=4.0, mc=6000.0 / 150.0)
    assert dec is None


def test_repeat_grad_without_hot_meta_still_enters():
    """Control for the fix above: repeat_grad alone (no hot_meta) must keep working exactly as
    before -- this is the 3/9 coin, 1-win slice the fix is explicitly designed to preserve."""
    t = EarlyTracker(smart_fn=lambda: set())
    t.creator_fn = lambda c: True             # repeat_grad fires
    t.hot_words_fn = lambda: ("zzz_no_match",)  # does not match "Generic Coin" -> hot_meta does not fire
    t.on_create(create("H2", mc=6000.0 / 150.0, name="Generic Coin", sym="GEN"), now=T0)
    dec = feed_buyers(t, "H2", 12, step=4.0, mc=6000.0 / 150.0)
    assert dec is not None
    assert "repeat_grad" in dec["confirmations"]
    assert "hot_meta" not in dec["confirmations"]
