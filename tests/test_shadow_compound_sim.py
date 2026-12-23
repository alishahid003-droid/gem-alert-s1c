"""shadow_compound_sim_v3.py -- drawdown-pause/probe gate (24 Dec 2026).

Ali's explicit instruction, after finding the shadow sim locked into a flat ~5%/$5 probe
crawl almost continuously at its real $100-120 operating balance: "Rip it out... This is a
point of concern when our balance has grown and it should be implemented then. For instance,
if the balance has grown over $5,000, then you can have this drawdown pause in case of losses
as a recovery mechanism." These tests lock in that behavior directly against _ShadowEquity.
"""
import shadow_compound_sim_v3 as s


def test_no_pause_below_5000_gate_even_on_a_severe_drawdown():
    """Real scenario that was actually happening: peak 170, equity drops to 120 (a 29.4% drop,
    well past the old 65%-of-peak pause floor). Below the $5,000 gate this must never pause,
    and next_stake() must return the full Curve-C stake, not a shrunken probe."""
    eq = s._ShadowEquity(170.0)
    eq.realized_pnl = 120.0 - 170.0
    was_paused, is_paused, floor = eq.update_drawdown_state()
    assert is_paused is False
    assert floor == 0.0
    stake = eq.next_stake(n_open_now=0)
    assert stake == 30.0  # 25% Curve-C band at this equity tier, not a 5%/$5 probe


def test_pause_and_probe_still_engage_once_past_5000_gate():
    """Once peak equity has genuinely grown past $5,000, the original 65%-of-peak pause and
    5%-floor probe recovery mechanism must still engage exactly as before -- this fix only
    gates the mechanism, it does not remove the underlying recovery logic."""
    eq = s._ShadowEquity(6000.0)
    eq.peak_equity = 6000.0
    eq.realized_pnl = 3500.0 - 6000.0  # 41.6% drop from a 6000 peak, below the 65% floor (3900)
    was_paused, is_paused, floor = eq.update_drawdown_state()
    assert is_paused is True
    assert floor == 3900.0
    stake = eq.next_stake(n_open_now=0)
    assert stake < 200.0  # probe-sized (5% of 3500 = 175), not a full ~10% Curve-C stake (~350)


def test_gate_threshold_is_the_documented_5000_constant():
    """Locks the threshold itself to the number Ali gave, not an implementation detail that
    could silently drift."""
    assert s.DRAWDOWN_GATE_MIN_PEAK_EQUITY_USD == 5000.0
