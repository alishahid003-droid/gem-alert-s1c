"""Adds a regression test for commit e5dd99b (14 Nov 2026, Ali, real incident):
a successful real compound buy on robinhood_chain/base must be mirrored into
executor.position_state (record_stage_entry + record_fill), or the auto-sell
engine never sees the position -- exactly what happened to 3 real positions
before this fix, requiring manual emergency sells (see Ali's dashboard_trade_log
entries citing 'position_state wiring gap meant auto-sell never saw this')."""
import sys

PATH = "tests/test_multichain_sniper.py"
with open(PATH, "r", encoding="utf-8") as f:
    src = f.read()

NEW_TEST = '''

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
    from executor import books, config as execcfg, swap_executor as swap, position_state

    monkeypatch.setattr(books, "is_live_armed", lambda lane: True)
    monkeypatch.setattr(execcfg.EXECUTOR_CONFIG, "execution_enabled", True)
    monkeypatch.setattr(execcfg.EXECUTOR_CONFIG, "ready_for_chain", lambda chain: True)
    monkeypatch.setattr(swap, "get_real_wallet_usd", lambda chain: 100.0)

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

    sc, later, t2 = _base_pool(now=10_000.0)
    later = dict(later, chain="robinhood_chain", mcap=35_000.0)  # RHC's own mcap floor (30k-50k)
    d = sc.evaluate(later, t2)
    assert d, "pool did not qualify -- test setup issue, not the fix under test"
    d["chain"] = "robinhood_chain"

    m.act(d, now=t2)

    assert "stage_entry" in captured, "record_stage_entry was never called -- the wiring gap is back"
    assert "fill" in captured, "record_fill was never called -- the wiring gap is back"
    assert captured["stage_entry"][0] == "robinhood_chain"
    assert captured["stage_entry"][2] == "compound_real"
    assert captured["fill"][2] == 12345.0
    assert captured["fill"][3] == "0xrealcompoundbuyhash"
'''

if NEW_TEST.strip() in src:
    print("already applied, skipping")
    sys.exit(0)

with open(PATH, "a", encoding="utf-8") as f:
    f.write(NEW_TEST)
print("OK: test appended")
