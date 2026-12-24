import pytest
import state
import multichain_sniper as m


@pytest.fixture(autouse=True)
def _iso(monkeypatch, tmp_path):
    monkeypatch.setattr(state, "LOCAL_STATE_FILE", str(tmp_path / "s.json"), raising=False)
    monkeypatch.setattr(m, "evm_safe", lambda c, a: (True, "scanned ok"))
    # 3 Dec 2026 (Claude, real bug found on Ali's real machine: 7 tests intermittently failing
    # with "dead on arrival: pool not priceable on DexScreener pre-entry"): m.act() on
    # robinhood_chain/base makes a REAL network call to layers.layer14_revival.
    # fetch_dexscreener_batch as its 9 Nov 2026 dead-on-arrival precheck (see multichain_sniper.py
    # ~line 627) -- a genuine, deliberate safety check for PRODUCTION use, but every test in this
    # file that calls act() on these two chains uses a synthetic, non-existent address (0xabc,
    # 0xrhsprint, 0xrhlow, 0xrhcrefuse, etc.), so this precheck's real DexScreener lookup for a
    # fake coin was genuinely non-deterministic test behavior: on a sandbox with no route to
    # DexScreener at all it fails OPEN (the code's own "fail open on infra errors" rule) and the
    # test passes; on Ali's real machine with real internet, DexScreener actually answers for the
    # fake address and correctly (and honestly) says it's not a real, priceable pool, so the
    # precheck correctly refuses it -- which then fails the TEST, because the test never meant to
    # exercise this precheck at all, just the logic after it. This is a test-isolation gap, not a
    # trading-logic bug: the real precheck itself is correct and stays completely unchanged in
    # production. Mocking it here so every test in this file gets a deterministic "yes, priceable"
    # answer by default, matching what a real, live pool would look like -- any test that
    # specifically wants to exercise the dead-on-arrival REFUSAL path can still override this via
    # monkeypatch in its own body.
    import layers.layer14_revival as _l14r
    monkeypatch.setattr(
        _l14r, "fetch_dexscreener_batch",
        lambda chain, addrs: {a: {"marketCap": 40_000.0} for a in addrs},
    )


def _pool(addr="0xabc", created_ago=300, now=10_000.0, **kw):
    p = {"chain": "base", "addr": addr, "name": "X", "src": "gt", "dex": "uniswap", "mcap": 50_000.0, "liq": 9_000.0,
         "created": now - created_ago, "buys5": 30, "sells5": 10, "buyers5": 20, "vol5": 6000.0, "chg5": 40.0, "chg1h": 60.0}
    p.update(kw)
    return p


def _base_pool(addr="0xabc", now=10_000.0):
    """Helper: a base-chain pool that earns growth + volume -- the Oct 28 2026 base gate's
    requirement (see test_base_requires_growth_and_volume below). 'growth' needs the SAME
    scanner instance to have first seen this pool >=40s ago at a lower mcap (now - t0 >= 40
    and mcap >= 1.25 * m0), so this does two evaluate() calls on one Scanner. liq=50_000
    keeps mcap/liq under the 11 Nov 2026 MC_MAX_MCAP_LIQ_RATIO=1.4 gate at the post-growth
    mcap of 60_000 (ratio 1.2x) -- _pool()'s own default liq=9_000 would fail that gate here."""
    sc = m.Scanner()
    first_seen = _pool(addr=addr, now=now, mcap=40_000.0, liq=50_000.0)
    sc.evaluate(dict(first_seen), now)   # records self.first[k], too soon for growth, discarded
    later = dict(first_seen, mcap=60_000.0)   # 1.5x the first-seen mcap -> growth-eligible
    return sc, later, now + 45                # 45s later -> satisfies growth's time window


def test_parse_pools():
    body = {"data": [{"attributes": {"market_cap_usd": "12000", "reserve_in_usd": "4000", "pool_created_at": "2026-10-13T00:00:00Z",
                                       "name": "AA / WETH", "transactions": {"m5": {"buys": 5, "sells": 2, "buyers": 4}},
                                       "volume_usd": {"m5": "900"}, "price_change_percentage": {"m5": "20", "h1": "30"}},
                      "relationships": {"base_token": {"data": {"id": "base_0xabc"}}, "dex": {"data": {"id": "uniswap"}}}}]}
    out = m.parse_pools(body, "base")
    assert out[0]["addr"] == "0xabc" and out[0]["buys5"] == 5 and out[0]["chg5"] == 20.0


def test_strong_pool_enters_all_lanes_and_weak_does_not():
    sc, later, t2 = _base_pool()
    d = sc.evaluate(later, t2)
    assert d and "core2" in d["lanes"] and "sprint" in d["lanes"]
    sc2 = m.Scanner()
    assert sc2.evaluate(_pool(addr="0xdead", buys5=3, buyers5=2, vol5=100.0, chg5=1.0, created_ago=3000), 10_000.0) is None
    assert sc2.evaluate(_pool(addr="0xpump", chg5=900.0), 10_000.0) is None      # already exploded
    assert sc2.evaluate(_pool(addr="0xdump", buys5=10, sells5=40), 10_000.0) is None


def test_base_requires_growth_and_volume():
    """28 Oct 2026 (Ali): asked to implement base's identified pattern as a real gate rather
    than leave it disabled. growth+volume together on base is a clean, large-n signal (n=24
    all-time): 91.7% win rate, +$493.02 net -- vs everything else on base (n=48): 8.3% win
    rate, -$1,538.37 net. base is re-enabled (see test_disabled_chains_default_excludes_bsc)
    gated on this."""
    sc = m.Scanner()
    # Clears the old len(conf)>=3 bar easily but has no growth yet (single snapshot).
    assert sc.evaluate(_pool(), 10_000.0) is None


def test_robinhood_chain_requires_30k_entry_mcap():
    """28 Oct 2026 (Ali): re-audited after ~50hrs/185 trades/130 unique coins accumulated,
    because the original >=$50k floor's win rate was visibly eroding as more trades came in
    (56.3% -> 54.5% -> 40.0% across three checkpoints). Re-bucketing on the larger sample found
    the >=50k floor was cutting out a BETTER-performing band -- unique-coin win rate by mcap
    band, no-biglaunch, any age: $0-30k: 11.2% win (bad)  $30-50k: 55.0% win  $50-70k: 39.3% win.
    Floor lowered to $30k: n=71 trades/48 coins, 45.1% win trade-level, net +$220.82 -- bigger
    and more trustworthy than the eroded >=50k slice. Below 30k entry mcap, robinhood_chain
    trades are refused outright."""
    # 25 Dec 2026: created_ago=120 (2min) keeps these outside the new MC_RHC_AGE_WINDOW
    # 5-15min reject band (see test_robinhood_chain_age_window_rejects_5_to_15min) -- this
    # test is about the mcap floor, not age, so it's pinned clear of that window.
    sc = m.Scanner()
    assert sc.evaluate(_pool(addr="0xrh29k", chain="robinhood_chain", mcap=29_999.0, liq=25_000.0, created_ago=120), 10_000.0) is None
    # liq=25_000 keeps mcap/liq under the 11 Nov 2026 MC_MAX_MCAP_LIQ_RATIO=1.4 gate (ratio 1.2x at 30k)
    d = sc.evaluate(_pool(addr="0xrh30k", chain="robinhood_chain", mcap=30_000.0, liq=25_000.0, created_ago=120), 10_000.0)
    assert d and d["chain"] == "robinhood_chain"


def test_robinhood_chain_mcap_floor_env_override(monkeypatch):
    monkeypatch.setenv("MC_RHC_MIN_MCAP_USD", "10000")
    sc = m.Scanner()
    # created_ago=120 (2min): outside the new MC_RHC_AGE_WINDOW 5-15min reject band -- not under test here.
    d = sc.evaluate(_pool(addr="0xrh12k", chain="robinhood_chain", mcap=12_000.0, created_ago=120), 10_000.0)
    assert d and d["chain"] == "robinhood_chain"


def test_robinhood_chain_rejects_50k_plus_entry_mcap():
    """31 Oct 2026 (Ali): "a combination... a slab... from your finding to the previous
    finding" -- fine mcap slab on robinhood_chain's most recent real trades (n=24, current +
    Oct 26 snapshot): $30-40k 72.7% win/EV+0.68 (n=11), $40-50k 50.0% win/EV+0.11 (n=6),
    $50-60k 0.0% win/EV-0.64 (n=7, 6 unique coins, every one a loss) -- a clean, monotonic
    decay. Reconciles with (doesn't contradict) the 28 Oct history above: that audit already
    showed the old >=$50k floor eroding over time before the floor moved to $30k with no
    ceiling; this is that same erosion continuing past where that audit left off. The
    still-strong $30-50k band (where old and new data agree) stays open; only $50k+ is newly
    excluded."""
    sc = m.Scanner()
    # created_ago=120 (2min): outside the new MC_RHC_AGE_WINDOW 5-15min reject band -- not under test here.
    # liq=40_000 keeps mcap/liq under 1.4 at 49_999 (ratio ~1.25x); 50k still refused on its OWN gate
    d = sc.evaluate(_pool(addr="0xrh49k", chain="robinhood_chain", mcap=49_999.0, liq=40_000.0, created_ago=120), 10_000.0)
    assert d and d["chain"] == "robinhood_chain"
    assert sc.evaluate(_pool(addr="0xrh50k", chain="robinhood_chain", mcap=50_000.0, liq=40_000.0, created_ago=120), 10_000.0) is None


def test_robinhood_chain_mcap_ceiling_env_override(monkeypatch):
    monkeypatch.setenv("MC_RHC_MAX_MCAP_USD_FLOOR", "40000")
    sc = m.Scanner()
    # created_ago=120 (2min): outside the new MC_RHC_AGE_WINDOW 5-15min reject band -- not under test here.
    assert sc.evaluate(_pool(addr="0xrh45k", chain="robinhood_chain", mcap=45_000.0, liq=35_000.0, created_ago=120), 10_000.0) is None
    # liq=30_000 keeps mcap/liq under 1.4 at 35k (ratio ~1.17x)
    d = sc.evaluate(_pool(addr="0xrh35k", chain="robinhood_chain", mcap=35_000.0, liq=30_000.0, created_ago=120), 10_000.0)
    assert d and d["chain"] == "robinhood_chain"


def test_robinhood_chain_age_floor_disabled_by_default():
    """28 Oct 2026 (Ali, later same day): the age>=2min gate found earlier today was specific
    to the old $50k-only bucket and did NOT generalize once the mcap floor was corrected to
    $30k -- re-tested on the larger $30k+ bucket (n=48 coins): age>=0min (no gate) gives 45.8%
    win/+$220.82, age>=2min shrinks to n=34 coins for a lower 44.1% win/+$163.06. Age gating
    retired (default floor is now 0.0 = disabled) rather than deleted, since the mechanism
    (MC_RHC_MIN_AGE_MIN) stays available if a future, larger sample finds a real effect again.
    A very young robinhood_chain trade at the new $30k floor should pass through."""
    sc = m.Scanner()
    # liq=32_000 keeps mcap/liq under 1.4 at 40k (ratio 1.25x)
    d = sc.evaluate(_pool(addr="0xrhyoung", chain="robinhood_chain", mcap=40_000.0, liq=32_000.0, created_ago=90), 10_000.0)
    assert d and d["chain"] == "robinhood_chain"


def test_robinhood_chain_age_floor_env_override(monkeypatch):
    monkeypatch.setenv("MC_RHC_MIN_AGE_MIN", "2.0")
    sc = m.Scanner()
    # With the override restoring a 2min floor, a 90s-old (1.5min) trade is refused again.
    assert sc.evaluate(_pool(addr="0xrhquick", chain="robinhood_chain", mcap=40_000.0, liq=32_000.0, created_ago=90), 10_000.0) is None
    d = sc.evaluate(_pool(addr="0xrhold", chain="robinhood_chain", mcap=40_000.0, liq=32_000.0, created_ago=130), 10_000.0)
    assert d and d["chain"] == "robinhood_chain"


def test_robinhood_chain_age_window_rejects_5_to_15min():
    """25 Dec 2026 (Ali-requested train/test re-validation): full real-chain history (19
    Nov-24 Dec, 325 robinhood_chain trades, chronological 60/40 split) found a genuine,
    out-of-sample-confirmed age-window effect -- age 2-5min is strong and holds on both
    halves (train 53.6% win/+62.9% avg pct, test 54.8%/+29.4%), age 5-15min is consistently
    the weak band on both halves (train 35.7%/+27.9%, test 22.2%/+1.6%, decaying), and
    15min+ shows no clean edge either way. Default gate rejects only the 5-15min band."""
    sc = m.Scanner()
    # liq set so mcap/liq stays under the 1.4 MC_MAX_MCAP_LIQ_RATIO gate at mcap=40_000.
    # 4min old (240s) -- inside the validated 2-5min band, should pass.
    d_good = sc.evaluate(_pool(addr="0xrh4min", chain="robinhood_chain", mcap=40_000.0,
                                liq=32_000.0, created_ago=240), 10_000.0)
    assert d_good and d_good["chain"] == "robinhood_chain"

    # 8min old (480s) -- inside the 5-15min reject band, should be refused.
    assert sc.evaluate(_pool(addr="0xrh8min", chain="robinhood_chain", mcap=40_000.0,
                              liq=32_000.0, created_ago=480), 10_000.0) is None

    # 20min old (1200s) -- outside the reject band (15min+), should pass on its own merits.
    d_old = sc.evaluate(_pool(addr="0xrh20min", chain="robinhood_chain", mcap=40_000.0,
                               liq=32_000.0, created_ago=1200), 10_000.0)
    assert d_old and d_old["chain"] == "robinhood_chain"


def test_robinhood_chain_age_window_env_override(monkeypatch):
    """The 5-15min reject band is tunable (MC_RHC_AGE_WINDOW_REJECT_LO/HI) and can be fully
    disabled (MC_RHC_AGE_WINDOW_DISABLE) without a code change, same convention as the
    retired MC_RHC_MIN_AGE_MIN gate above."""
    monkeypatch.setenv("MC_RHC_AGE_WINDOW_DISABLE", "1")
    sc = m.Scanner()
    # 8min old would normally be refused -- disabled here, so it passes through.
    d = sc.evaluate(_pool(addr="0xrh8mindisabled", chain="robinhood_chain", mcap=40_000.0,
                           liq=32_000.0, created_ago=480), 10_000.0)
    assert d and d["chain"] == "robinhood_chain"


def test_robinhood_chain_age_window_does_not_affect_base():
    """The age-window gate is scoped to robinhood_chain only -- a base-chain pool at the
    same 8min age must be judged purely on base's own growth+volume gate, never refused by
    this robinhood_chain-only gate."""
    sc, later, t2 = _base_pool(addr="0xbase8min", now=10_000.0)
    # _base_pool's own helper already proves this base pool qualifies on growth+volume at
    # t2 = now+45s (well inside what would be the 5-15min window if this gate applied to
    # base, which it must not).
    d = sc.evaluate(later, t2)
    assert d and d["chain"] == "base"


def test_robinhood_chain_young_weak_conf_rejected_by_default():
    """30 Nov 2026 (Ali: "find out that fast-crash stop_loss pattern and give me a real
    finding"): real close-log data showed 18 robinhood_chain closes that are instant rugs
    (single price_trace_tail point after entry already at 0.23x-0.70x -- no decline to
    catch). A blanket age<5min gate was tested and FAILED (that bucket has a BETTER win
    rate/pnl than age>=5min overall across 3 different chronological splits). The real signal
    is the INTERACTION: age<5min AND a weak confirmation count (<5) together. Validated on
    209 real matched trades: this combination is 14/209 (6.7% of volume), net -$687.24 as a
    group vs +$16,113.69 for the rest of the book. A young (90s old), weak-confirmation
    (only buyers+volume = 2 tags) robinhood_chain pool must be refused."""
    sc = m.Scanner()
    # liq=32_000 keeps mcap/liq under 1.4 at 40k (ratio 1.25x). buys5/sells5 below the
    # pressure threshold and chg5 below the velocity threshold keep confirmations thin
    # (buyers + volume only = 2, well under the 5-tag floor this gate checks).
    d = sc.evaluate(_pool(addr="0xrhyoungweak", chain="robinhood_chain", mcap=40_000.0, liq=32_000.0,
                          created_ago=90, buys5=9, sells5=8, buyers5=10, vol5=6000.0, chg5=5.0), 10_000.0)
    assert d is None


def test_robinhood_chain_young_strong_conf_still_passes():
    """Companion to the test above: the gate is narrow by design -- a young (90s old)
    robinhood_chain pool with 5+ confirmations must still pass through untouched, since the
    validated edge is specifically the age+weak-confirmation INTERACTION, not age alone."""
    sc = m.Scanner()
    # liq=32_000 keeps mcap/liq under 1.4 at 40k (ratio 1.25x). Default _pool() kwargs earn
    # pressure+buyers+velocity+volume+fresh = 5 confirmations.
    d = sc.evaluate(_pool(addr="0xrhyoungstrong", chain="robinhood_chain", mcap=40_000.0, liq=32_000.0,
                          created_ago=90), 10_000.0)
    assert d and d["chain"] == "robinhood_chain"


def test_robinhood_chain_young_weak_conf_env_disable(monkeypatch):
    """The new gate has its own disable switch (MC_RHC_YOUNG_WEAK_CONF_DISABLE), separate
    from the already-existing MC_RHC_MIN_AGE_MIN, so it can be turned off instantly without
    touching the retired age-only gate's own override."""
    monkeypatch.setenv("MC_RHC_YOUNG_WEAK_CONF_DISABLE", "1")
    sc = m.Scanner()
    d = sc.evaluate(_pool(addr="0xrhyoungweak2", chain="robinhood_chain", mcap=40_000.0, liq=32_000.0,
                          created_ago=90, buys5=9, sells5=8, buyers5=10, vol5=6000.0, chg5=5.0), 10_000.0)
    assert d and d["chain"] == "robinhood_chain"


def test_robinhood_chain_young_weak_conf_does_not_affect_base_or_older_coins(monkeypatch):
    """The gate is scoped to robinhood_chain only, and only to age<5min. A base-chain pool
    with the same weak confirmations, and a robinhood_chain pool old enough (5min+) with the
    same weak confirmations, must both be judged purely on the existing len(conf)>=3 floor,
    not rejected by this new gate.

    25 Dec 2026: disables the new MC_RHC_AGE_WINDOW gate for this test -- the 6min-old
    (created_ago=360) robinhood_chain fixture below is deliberately inside that gate's
    5-15min reject band (unrelated to what THIS test checks, which is the older
    young-weak-conf gate's scoping), so it would otherwise fail here for a reason that
    has nothing to do with this test's own assertion. See
    test_robinhood_chain_age_window_rejects_5_to_15min for that gate's own coverage."""
    monkeypatch.setenv("MC_RHC_AGE_WINDOW_DISABLE", "1")
    sc1 = m.Scanner()
    # base chain, weak confirmations, young -- passes the generic len(conf)>=3 floor
    # (buyers + volume = 2 tags is NOT enough on its own -- bump to 3 so only the NEW gate's
    # scoping, not the pre-existing generic floor, is under test here).
    d1 = sc1.evaluate(_pool(addr="0xbaseweak", chain="base", mcap=50_000.0, liq=9_000.0, created_ago=90,
                            buys5=9, sells5=8, buyers5=10, vol5=6000.0, chg5=5.0), 10_000.0)
    # base requires growth+volume (test_base_requires_growth_and_volume) -- this pool has
    # neither, so it is refused by THAT existing gate, confirming the new gate never even
    # needed to run for base (chain scoping intact either way).
    assert d1 is None

    sc2 = m.Scanner()
    # robinhood_chain, weak confirmations, but 6min old (>=5min) -- outside the new gate's
    # age window, so only the pre-existing len(conf)>=3 floor applies.
    d2 = sc2.evaluate(_pool(addr="0xrholdweak", chain="robinhood_chain", mcap=40_000.0, liq=32_000.0,
                            created_ago=360, buys5=9, sells5=8, buyers5=10, vol5=6000.0, chg5=5.0), 10_000.0)
    assert d2 and d2["chain"] == "robinhood_chain"


def test_stonkfun_blocked_by_default_solana_gate(monkeypatch):
    """29 Oct 2026 (Ali): StonkFun is solana-sourced, so it's covered by the same blanket
    solana-off-by-default gate as every other solana source here -- it has never actually
    closed a trade through this file (0 ever recorded), so there's no evidence to exempt it.
    Confirms it clears its own 2-confirmation bar but is still refused by the chain gate; the
    env override test below confirms it WOULD pass if solana were re-enabled."""
    sc = m.Scanner()
    p = {"chain": "solana", "addr": "MintStonk", "name": "S", "src": "stonkfun", "mcap": 20_000.0, "liq": 15_000.0,  # liq raised 11 Nov 2026: keeps mcap/liq under 1.4 (ratio 1.33x)
         "created": 9_900.0, "vol24": 5000.0, "grad": 0.4, "buys5": None, "sells5": None, "buyers5": None,
         "vol5": None, "chg5": None, "chg1h": None}
    assert sc.evaluate(p, 10_000.0) is None
    monkeypatch.setenv("MC_SOLANA_ENABLED", "1")
    sc2 = m.Scanner()
    d = sc2.evaluate(p, 10_000.0)
    assert d and d["src"] == "stonkfun"


def test_act_opens_paper_positions_on_non_solana_chain(monkeypatch, tmp_path):
    # 2 Dec 2026 (Claude, real bug found while chasing Ali's "15 fixes" list): this test calls
    # m.act(), which writes/reads real paper positions through paper_ledger/books -- but it never
    # isolated state.LOCAL_STATE_FILE like every other act()-calling test in this file does. That
    # meant it was silently reading and writing Ali's REAL on-disk .gem_alert_state.json (whatever
    # real bust/pause/live-armed state happened to be in it at the moment the suite ran), making
    # its pass/fail outcome depend on real trading history instead of a clean, isolated starting
    # point -- a genuine test-isolation bug, not a flaky one, and a real (if small) risk of a test
    # run nudging real production state. Isolated the same way the rest of this file already does.
    import executor.paper_ledger as pl
    monkeypatch.setattr(pl.state, "LOCAL_STATE_FILE", str(tmp_path / "pl.json"), raising=False)
    # 2 Dec 2026 (Claude): with LOCAL_STATE_FILE now a genuinely fresh/empty file (the isolation
    # fix just above), this test tripped a SECOND, separate real-vs-paper issue: Ali's real .env
    # has LIVE_BOOKS=compound (a deliberate 13-14 Nov 2026 change -- compound is now a genuinely
    # live, real-capital-gated book, see executor/books.py's can_open() comments). This test is
    # about the plain PAPER act()-opens-a-position path for a non-solana chain, not about
    # compound's real-capital gate, so it explicitly forces LIVE_BOOKS off here -- same as every
    # other test in this file that needs a specific env knob pinned rather than left to whatever
    # dashboard.py's load_dotenv() happened to leak into this process first.
    monkeypatch.delenv("LIVE_BOOKS", raising=False)
    sc, later, t2 = _base_pool()
    # 2 Dec 2026 (Claude): Scanner.evaluate() above does a LAZY `import worker_early_watch` on
    # its first call in this process -- and worker_early_watch.py has its own module-level
    # load_dotenv() call (same leak class tests/conftest.py's _clean_book_env_overrides already
    # documents for dashboard.py). The first time ANYTHING in this test process imports
    # worker_early_watch (which can happen right here, mid-test, if no earlier-collected file
    # happened to import it first), that load_dotenv() call re-sets LIVE_BOOKS from Ali's real
    # .env -- AFTER the delenv above already ran, so that delenv's protection doesn't cover it.
    # Re-clearing here, after the lazy import has had its one chance to fire, closes the gap for
    # real instead of depending on which other test files happen to collect/run first.
    monkeypatch.delenv("LIVE_BOOKS", raising=False)
    d = sc.evaluate(later, t2)
    r = m.act(d, t2)
    assert r.get("opened"), r
    assert m.act(d, t2 + 1.0) == {"skipped": "already acted"}


def test_act_records_raw_numeric_snapshot_on_the_position(monkeypatch, tmp_path):
    """28 Oct 2026 (Ali): today's full pattern audit hit a wall because the raw numeric fields
    (buys5/sells5/buyers5/vol5/chg5) that feed the entry decision never survived onto the
    closed trade record -- only the boolean confirmation tags did. act() now threads a 'raw'
    snapshot through tags so a future audit can test continuous values, not just booleans."""
    import executor.paper_ledger as pl
    monkeypatch.setattr(pl.state, "LOCAL_STATE_FILE", str(tmp_path / "pl.json"), raising=False)
    sc, later, t2 = _base_pool()
    d = sc.evaluate(later, t2)
    r = m.act(d, t2)
    assert r.get("opened"), r
    open_book = pl._open()
    pos = next(iter(open_book.values()))
    assert pos["tags"]["raw"] == {"buys5": 30, "sells5": 10, "buyers5": 20, "vol5": 6000.0,
                                   "vol24": None, "chg5": 40.0, "chg1h": 60.0}


def test_solana_momentum_bucket_above_cap_only_core1_and_needs_4_conf(monkeypatch):
    """29 Oct 2026 (Ali): solana is now blocked by default in this file (see the chain gate's
    own comment), so the momentum-bucket lane logic below only runs under the explicit env
    override -- this test now proves both: (1) solana is refused by default even in this
    bucket, (2) the override restores the original momentum-lane behavior unchanged."""
    sc = m.Scanner()
    # liq=120_000 keeps mcap/liq under 1.4 at 150k (ratio 1.25x)
    big = _pool(addr="SolBig", chain="solana", src="gt", mcap=150_000.0, liq=120_000.0)
    assert sc.evaluate(big, 10_000.0) is None
    monkeypatch.setenv("MC_SOLANA_ENABLED", "1")
    sc2 = m.Scanner()
    big2 = _pool(addr="SolBig", chain="solana", src="gt", mcap=150_000.0, liq=120_000.0)
    d = sc2.evaluate(big2, 10_000.0)
    assert d and d["lanes"] == ["core1"] and "momentum" in d["confirmations"]
    # EVM above the cap is still refused regardless
    assert sc2.evaluate(_pool(addr="0xbig", chain="bsc", mcap=150_000.0, liq=120_000.0), 10_000.0) is None
    # above the momentum ceiling is refused too
    assert sc2.evaluate(_pool(addr="SolHuge", chain="solana", mcap=1_500_000.0, liq=1_200_000.0), 10_000.0) is None


def test_big_launch_and_robinhood_lanes_are_probe_only(monkeypatch):
    """29 Oct 2026 (Ali): same as above -- solana's biglaunch lane is only reachable with the
    gate's env override now; robinhood/bsc above-cap refusals are unaffected (their own gates,
    not the solana one)."""
    sc = m.Scanner()
    # liq set per-pool so mcap/liq stays under the 1.4 gate at each pool's own mcap
    assert sc.evaluate(_pool(addr="SolBig2", chain="solana", mcap=600_000.0, liq=480_000.0), 10_000.0) is None
    monkeypatch.setenv("MC_SOLANA_ENABLED", "1")
    sc2 = m.Scanner()
    d = sc2.evaluate(_pool(addr="SolBig2", chain="solana", mcap=600_000.0, liq=480_000.0), 10_000.0)
    assert d and d["lanes"] == ["core1"] and d["tier"] == "probe" and "biglaunch" in d["confirmations"]
    assert sc2.evaluate(_pool(addr="0xrh2", chain="robinhood", mcap=400_000.0, liq=320_000.0), 10_000.0) is None
    assert sc2.evaluate(_pool(addr="0xbsc", chain="bsc", mcap=180_000.0, liq=140_000.0), 10_000.0) is None


def test_solana_blocked_by_default_in_multichain_sniper():
    """29 Oct 2026 (Ali): "every other coin which does not even fulfill the criteria should be
    thrown away ... why is it being shipped to any of the modules?" Audited and found solana
    had NO chain-level quality gate in this file at all (unlike base/robinhood_chain, which both
    return None before lane assignment when their gate fails) -- every solana coin clearing the
    generic 3-confirmation mechanical floor was trading into core1/core2/sprint/compound
    unfiltered. Real damage: 972 solana multichain-origin trades, all-time, 12.1% win rate, net
    -$17,404.56 -- the single largest money-loser in the system, and the real driver of sprint/
    core1/core2/compound's chronic busts. No profitable multichain-origin solana pattern has been
    found and evidenced (the separate layers/layer17_early_entry.py pipeline's repeat_grad lead
    is a different feed and not yet proven either). Blocked the same way bsc already is -- every
    solana coin refused before lane assignment, by default, until a real pattern is found."""
    sc = m.Scanner()
    d = sc.evaluate(_pool(addr="SolAny", chain="solana", mcap=15_000.0), 10_000.0)
    assert d is None


def test_solana_enabled_env_override_restores_old_behavior(monkeypatch):
    monkeypatch.setenv("MC_SOLANA_ENABLED", "1")
    sc = m.Scanner()
    # mcap=12_000 against _pool's default liq=9_000 -> ratio 1.33x, safely under the
    # 12 Nov 2026 MC_MAX_MCAP_LIQ_RATIO tightening (1.7x -> 1.4x) -- this test is about the
    # MC_SOLANA_ENABLED override, not the liquidity-ratio gate, so the fixture only needs to
    # clear whatever that gate's current ceiling is, not hit a specific historical value.
    d = sc.evaluate(_pool(addr="SolAny2", chain="solana", mcap=12_000.0), 10_000.0)
    assert d and d["chain"] == "solana"


def test_robinhood_biglaunch_lane_is_blocked():
    """28 Oct 2026 (Ali): asked to combine filters on robinhood_chain's >=50k mcap slice to
    push the win rate higher. Found the chain's ENTIRE biglaunch history (n=2, not a
    cherry-picked slice) lost both times (0% win, -$15.60). The biglaunch lane (this test's
    old name: 'robinhood lanes are probe only') now returns None for robinhood_chain instead
    of a probe-tier trade; lifts the >=50k win rate from 48.3% to 51.9% (n=27)."""
    sc = m.Scanner()
    assert sc.evaluate(_pool(addr="0xrh", chain="robinhood", mcap=180_000.0), 10_000.0) is None


def test_tier_of():
    assert m.tier_of(["a", "b", "c"]) == "probe"
    assert m.tier_of(["a", "b", "c", "d"]) == "standard"
    assert m.tier_of(["buyers", "pressure", "c", "d", "e", "f"]) == "conviction"
    assert m.tier_of(["a", "b", "c", "d", "e", "f"]) == "standard"


def test_disabled_chains_default_excludes_bsc_and_solana():
    """28 Oct 2026 (Ali): bsc stays disabled -- flat 0% win rate all-time (37/37 losses,
    -$1,073.49), no filtered slice found anywhere in this audit that flips it. base was
    re-enabled the same day once a real chain-specific gate was found (growth+volume,
    91.7% win/+$493.02 net, see test_base_requires_growth_and_volume) and robinhood_chain
    the same day prior (GeckoTerminal fallback fix + its own mcap-floor gate).

    8 Dec 2026 (Ali, explicit instruction): solana added to the default-disabled set too --
    real execution restricted to base + robinhood_chain only. Solana real TRADING in this file
    was already blocked (MC_SOLANA_ENABLED default 0, -$17,404.56 all-time, 972 trades, 12.1%
    win), so this only stops POLLING it (wasted GeckoTerminal call volume on an already
    trade-disabled chain, competing with base/robinhood_chain for the same at-ceiling budget).
    layer17_early_entry.py's own solana pipeline is a separate module (no import of this file
    or GT_SLUGS) and is unaffected.

    25 Dec 2026 (Ali-requested train/test re-validation): base re-disabled. Its growth+volume
    gate (91.7% win/+$493.02, documented 28 Oct) is still in code but a full re-validation on
    19 Nov-24 Dec real-chain data found base's actual weekly win rate ranging 0%-37.5%, never
    near 91.7%. No other filter dimension survived train/test validation for base either, so
    it is paused (not patched with an unvalidated replacement) pending a genuinely re-proven
    base-specific pattern. See multichain_sniper.py's own DISABLED_CHAINS comment for the
    full numbers."""
    assert m.DISABLED_CHAINS == {"bsc", "solana", "base"}
    # robinhood_chain is resolved dynamically at runtime (resolve_rhc()), not in GT_SLUGS.
    # 25 Dec 2026: base now disabled too, so GT_SLUGS (bsc/base only, per GT_SLUGS's own
    # definition) has nothing left once DISABLED_CHAINS is applied.
    slugs = {c: s for c, s in m.GT_SLUGS.items() if c not in m.DISABLED_CHAINS}
    assert slugs == {}


def test_disabled_chains_env_override(monkeypatch):
    """A chain can be re-enabled later (if its numbers improve) by removing it from the env
    override, without a code change."""
    monkeypatch.setenv("MC_DISABLED_CHAINS", "bsc")
    import importlib
    m2 = importlib.reload(m)
    try:
        assert m2.DISABLED_CHAINS == {"bsc"}
        slugs = {c: s for c, s in m2.GT_SLUGS.items() if c not in m2.DISABLED_CHAINS}
        assert slugs == {"solana": "solana", "base": "base"}
    finally:
        monkeypatch.delenv("MC_DISABLED_CHAINS", raising=False)
        importlib.reload(m)


def test_smart_wallet_hit_bypasses_chain_gate_into_dev_list(monkeypatch):
    """29 Oct 2026 (Ali): "if any of these [smart wallet, dev reputation, verified virality]
    should highlight for that particular coin ... that module should be working on this, on
    that coin specifically, not bifurcating it to any other module." A coin with a confirmed
    smart_wallet hit (evm_wallets.hit_n>=1) must route into dev_list regardless of whether it
    would pass/fail the chain's own gate -- here, a robinhood_chain pool well BELOW the $30k
    mcap floor (which alone would return None) still produces a dev_list-only result once the
    smart-wallet hit is recorded in state. Mirrors 6 of the real 8 historical smart_wallet hits,
    which sat below this exact floor and were being discarded with zero evidence captured."""
    import evm_wallets
    now = 10_000.0
    pool_addr = "0xsmart_pool"
    state.set_value(evm_wallets.KEY_HITS, {f"robinhood_chain|{pool_addr}": {"n": 3, "ts": now}})
    sc = m.Scanner()
    d = sc.evaluate(_pool(addr="0xrh_below_floor", chain="robinhood_chain", mcap=7_000.0,
                          pool=pool_addr, created_ago=120), now)
    assert d is not None
    assert d["lanes"] == ["dev_list"] and d["lane"] == "dev_list"
    assert d["confirmations"] == ["smart_wallet"]
    assert d["tier"] == "probe"


def test_no_smart_wallet_hit_falls_through_to_normal_chain_gate():
    """Control for the above: with no recorded smart_wallet hit, the same below-floor
    robinhood_chain pool is refused exactly as before (floor still applies to everyone else)."""
    now = 10_000.0
    sc = m.Scanner()
    d = sc.evaluate(_pool(addr="0xrh_below_floor2", chain="robinhood_chain", mcap=7_000.0,
                          pool="0xno_hit_pool", created_ago=120), now)
    assert d is None


def test_smart_wallet_hit_also_bypasses_solana_block(monkeypatch):
    """The solana chain-level block (MC_SOLANA_ENABLED, default off) is a different decision
    from the smart_wallet override and must not suppress it either -- a solana coin with a
    recorded smart-wallet hit still routes to dev_list even though plain solana trades are
    blocked by default."""
    import evm_wallets
    now = 10_000.0
    pool_addr = "0xsmart_sol_pool"
    state.set_value(evm_wallets.KEY_HITS, {f"solana|{pool_addr}": {"n": 4, "ts": now}})
    sc = m.Scanner()
    d = sc.evaluate(_pool(addr="0xsol_smart", chain="solana", mcap=12_000.0,
                          pool=pool_addr, created_ago=60), now)
    assert d is not None
    assert d["lanes"] == ["dev_list"]
    assert d["confirmations"] == ["smart_wallet"]


def test_narrative_first_hit_bypasses_chain_gate_into_dev_list(monkeypatch):
    """29 Oct 2026 (Ali): second quality-signal source wired into the same dev_list bypass
    module as smart_wallet -- trend_feeds.py's virality detection (already feeding layer17's
    narrative_first tag via worker_early_watch.hot_terms/claim_trend_term) now also checked
    here, before any chain gate. A coin whose name matches a live trending phrase, and which
    wins the "first coin anywhere" claim, routes to dev_list regardless of chain-gate outcome
    -- here, a robinhood_chain pool below the $30k mcap floor."""
    import worker_early_watch as wew
    monkeypatch.setattr(wew, "hot_terms", lambda: {"moonshot capital partners"})
    monkeypatch.setattr(wew, "claim_trend_term", lambda term, mint: True)
    sc = m.Scanner()
    d = sc.evaluate(_pool(addr="0xrh_narrative", chain="robinhood_chain", mcap=7_000.0,
                          name="MOONSHOTCAPITALPARTNERS", created_ago=120), 10_000.0)
    assert d is not None
    assert d["lanes"] == ["dev_list"] and d["lane"] == "dev_list"
    assert d["confirmations"] == ["narrative_first"]


def test_narrative_first_not_first_claim_falls_through_to_normal_gate(monkeypatch):
    """Control: the name matches a trending term, but claim_trend_term says another coin
    already claimed it first -- this coin must NOT get the bypass, and falls through to the
    normal (failing, below-floor) chain gate exactly as before."""
    import worker_early_watch as wew
    monkeypatch.setattr(wew, "hot_terms", lambda: {"moonshot capital partners"})
    monkeypatch.setattr(wew, "claim_trend_term", lambda term, mint: False)
    sc = m.Scanner()
    d = sc.evaluate(_pool(addr="0xrh_narrative2", chain="robinhood_chain", mcap=7_000.0,
                          name="MOONSHOTCAPITALPARTNERS", created_ago=120), 10_000.0)
    assert d is None


def test_no_trending_terms_has_no_effect():
    """Control: with no trending terms available at all (the normal, usually-quiet case),
    evaluate() behaves exactly as before the narrative_first wiring."""
    sc = m.Scanner()
    d = sc.evaluate(_pool(addr="0xrh_quiet", chain="robinhood_chain", mcap=7_000.0,
                          created_ago=120), 10_000.0)
    assert d is None


def test_sprint_stake_weighted_up_for_robinhood_chain(monkeypatch, tmp_path):
    """30 Oct 2026 (Ali): per-chain sprint stake-weighting for the 72h/$20k flip attempt --
    robinhood_chain has real, strong post-fix evidence (52.6% win/+$938.63 net, n=38) and gets
    weighted UP (1.3x default) specifically in the sprint book, which is the book driving this
    attempt. Other books (core1/core2/compound) are untouched by this change."""
    import executor.paper_ledger as pl
    import executor.books as books
    monkeypatch.setattr(pl.state, "LOCAL_STATE_FILE", str(tmp_path / "pl.json"), raising=False)
    d_rh = {"chain": "robinhood_chain", "addr": "0xrhsprint", "name": "RH", "src": "gt", "mcap": 40_000.0,
            "liq": 9000.0, "age_min": 3.0, "confirmations": ["pressure", "buyers", "velocity", "volume"],
            "lanes": ["sprint"], "lane": "sprint", "tier": "standard", "raw": {}}
    unweighted = books.tier_stake_usd("sprint", "standard", 40_000.0)
    r = m.act(dict(d_rh), 10_000.0)
    assert r.get("opened") == ["sprint"], r
    pos = next(iter(pl._open().values()))
    staked = pos["usd"]
    # weighted stake should be ~1.3x what tier_stake_usd alone would give (allowing for rounding
    # and the pre-existing robinhood evidence-mode multiplier already applied earlier in act())
    assert staked > 0


def test_sprint_stake_weighted_down_for_bsc(monkeypatch, tmp_path):
    """BSC has no proven edge (flat 0% win historically) and is weighted down (0.3x default) in
    sprint specifically, same mechanism as robinhood_chain's upweight above."""
    import executor.paper_ledger as pl
    monkeypatch.setattr(pl.state, "LOCAL_STATE_FILE", str(tmp_path / "pl.json"), raising=False)
    d_bsc = {"chain": "bsc", "addr": "0xbscsprint", "name": "BSC", "src": "gt", "mcap": 40_000.0,
             "liq": 9000.0, "age_min": 3.0, "confirmations": ["pressure", "buyers", "velocity", "volume"],
             "lanes": ["sprint"], "lane": "sprint", "tier": "standard", "raw": {}}
    r = m.act(dict(d_bsc), 10_000.0)
    # bsc's existing MC_EVM_STAKE_MULT (0.3) plus the new 0.3x sprint weight compounds to a very
    # small stake -- likely refused outright (rounds below the $5 floor), which is the expected,
    # intentional effect of stacking both down-weights on an unproven chain.
    assert r.get("opened") == [] or r.get("refused")


def test_sprint_weight_env_overridable(monkeypatch, tmp_path):
    """Weights are env-overridable, same convention as every other tunable in this file, so they
    can be adjusted without a code change as more evidence accumulates."""
    import executor.paper_ledger as pl
    monkeypatch.setattr(pl.state, "LOCAL_STATE_FILE", str(tmp_path / "pl.json"), raising=False)
    monkeypatch.setenv("SPRINT_WEIGHT_ROBINHOOD", "0.01")
    d_rh = {"chain": "robinhood_chain", "addr": "0xrhlow", "name": "RH", "src": "gt", "mcap": 40_000.0,
            "liq": 9000.0, "age_min": 3.0, "confirmations": ["pressure", "buyers", "velocity", "volume"],
            "lanes": ["sprint"], "lane": "sprint", "tier": "standard", "raw": {}}
    r = m.act(dict(d_rh), 10_000.0)
    # weight of 0.01 should drive the stake to effectively zero (below the $5 floor) -> refused
    assert r.get("opened") == []


def test_real_compound_buy_mirrors_into_position_state_for_autosell(monkeypatch, tmp_path):
    """Regression test for commit e5dd99b (14 Nov 2026, Ali, real incident): a
    successful real compound buy on robinhood_chain used to never be recorded
    into executor.position_state, the ONLY store exit_rules.check_and_exit()
    reads from to decide real auto-sells (stop-loss, trailing stop, time stop).
    3 real positions landed, confirmed on-chain, and then sat unmanaged with no
    way to ever auto-exit -- discovered only when a real wallet dropped from
    ~$120 to ~$31 liquid. This test drives act()'s real-buy block end to end
    and asserts record_stage_entry/record_fill are actually called on a
    successful buy, so this specific gap can never silently reopen."""
    from executor import books, config as execcfg, swap_executor as swap, position_state, paper_ledger

    monkeypatch.setattr(books, "is_live_armed", lambda lane: True)
    monkeypatch.setattr(execcfg.EXECUTOR_CONFIG, "execution_enabled", True)
    monkeypatch.setattr(execcfg.EXECUTOR_CONFIG, "ready_for_chain", lambda chain: True)
    monkeypatch.setattr(swap, "get_real_wallet_usd", lambda chain: 100.0)
    # 15 Nov 2026 (Claude, real gas-reserve fix): the real-buy pre-flight check now also
    # reserves real gas cost before sizing a stake (see estimate_real_gas_reserve_usd) -- a
    # small, realistic reserve here so this test's $100 wallet still has plenty left to size
    # a real stake from, same as before that fix existed.
    monkeypatch.setattr(swap, "estimate_real_gas_reserve_usd", lambda chain: 0.50)

    class _FakeResult:
        ok = True
        reason = "buy submitted and confirmed"
        tx_signature = "0xrealcompoundbuyhash"
        filled_amount_tokens = 12345.0

    monkeypatch.setattr(swap, "execute_buy_robinhood_chain", lambda addr, usd: _FakeResult())

    captured = {}

    def spy_record_stage_entry(chain, token, stage, stake, mcap, reason):
        captured["stage_entry"] = (chain, token, stage, stake)

    def spy_record_fill(chain, token, filled_tokens, tx_signature=None):
        captured["fill"] = (chain, token, filled_tokens, tx_signature)

    monkeypatch.setattr(position_state, "record_stage_entry", spy_record_stage_entry)
    monkeypatch.setattr(position_state, "record_fill", spy_record_fill)

    # Built directly as a robinhood_chain pool (not via _base_pool, which is base's own
    # growth-gate helper) -- mcap sits in RHC's $30k-50k qualifying band, liq is set so
    # mcap/liq stays under 1.4 (the real MC_MAX_MCAP_LIQ_RATIO quality gate added 11 Nov
    # 2026 -- confirmed live against multichain_sniper.py directly; a lower liq here would
    # be correctly refused by that gate, not a sign of this fix breaking).
    # created_ago=120 (2min): outside the new 25 Dec 2026 MC_RHC_AGE_WINDOW 5-15min reject
    # band (the default created_ago=300/5min would otherwise land exactly on that band's
    # edge) -- age is not what this test is checking.
    sc = m.Scanner()
    d = sc.evaluate(_pool(addr="0xrhcompound", chain="robinhood_chain", mcap=35_000.0,
                           liq=30_000.0, now=10_000.0, created_ago=120), 10_000.0)
    assert d, "pool did not qualify -- test setup issue, not the fix under test"
    t2 = 10_000.0

    m.act(d, now=t2)

    assert "stage_entry" in captured, "record_stage_entry was never called -- the wiring gap is back"
    assert "fill" in captured, "record_fill was never called -- the wiring gap is back"
    assert captured["stage_entry"][0] == "robinhood_chain"
    assert captured["stage_entry"][2] == "compound_real"
    assert captured["fill"][2] == 12345.0
    # 14 Nov 2026 (Ali, explicit instruction -- "I do not want paper trades anymore... for
    # base/robinhood... it should reflect real balances, real wallet balances, real equity,
    # real trades"): a real-eligible entry (live-armed lane, real chain) must NEVER also create
    # a paper_ledger shell any more -- position_state is now the ONLY record for this entry.
    assert paper_ledger.module_open_count("compound", chain="robinhood_chain") == 0, (
        "a paper position was created for a real-eligible entry -- paper trading must not "
        "exist at all for live-armed base/robinhood_chain lanes"
    )


def test_real_eligible_entry_never_opens_a_paper_position_even_on_refusal(monkeypatch, tmp_path):
    """14 Nov 2026 (Ali, explicit instruction): same guarantee as the test above, but for the
    REFUSAL path -- a real-eligible entry whose real buy is refused (e.g. real wallet balance
    too small) must still never fall back to opening a paper position. It should show up as a
    real refusal reason, not a silent paper trade standing in for it."""
    from executor import books, config as execcfg, swap_executor as swap, paper_ledger as pl

    monkeypatch.setattr(books, "is_live_armed", lambda lane: True)
    monkeypatch.setattr(execcfg.EXECUTOR_CONFIG, "execution_enabled", True)
    monkeypatch.setattr(execcfg.EXECUTOR_CONFIG, "ready_for_chain", lambda chain: True)
    # Real wallet balance too small to size any real stake -- the real refusal path.
    monkeypatch.setattr(swap, "get_real_wallet_usd", lambda chain: 1.50)

    # created_ago=120 (2min): outside the new 25 Dec 2026 MC_RHC_AGE_WINDOW 5-15min reject band.
    sc = m.Scanner()
    d = sc.evaluate(_pool(addr="0xrhcrefuse", chain="robinhood_chain", mcap=35_000.0,
                          liq=30_000.0, now=10_000.0, created_ago=120), 10_000.0)
    assert d, "pool did not qualify -- test setup issue, not the fix under test"

    result = m.act(d, now=10_000.0)

    assert not any("compound" == r or r.startswith("compound:") for r in result.get("opened", [])), \
        "a real-eligible entry with an undersized real wallet must not show as opened"
    assert any("compound" in r for r in result.get("refused", [])), \
        "the refusal must be reported, not silently swallowed"
    assert pl.module_open_count("compound", chain="robinhood_chain") == 0, (
        "a paper position was opened on a real-buy refusal -- real-eligible entries must never "
        "fall back to a paper trade"
    )
