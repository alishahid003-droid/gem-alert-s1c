import sys, os, io, contextlib, json, tempfile, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import state

def make_temp_state_file():
    d = tempfile.mkdtemp(prefix="gem_test_")
    return os.path.join(d, "test_state.json"), d

# --- Test 1: fails N times then succeeds -> should NOT raise, should log retry-success line ---
def test_succeeds_after_retries():
    target, d = make_temp_state_file()
    try:
        state.LOCAL_STATE_FILE = target
        calls = {"n": 0}
        real_replace = os.replace
        def flaky_replace(src, dst):
            calls["n"] += 1
            if calls["n"] <= 3:
                raise PermissionError(5, "Access is denied")
            return real_replace(src, dst)
        orig = os.replace
        os.replace = flaky_replace
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                state._local_save_all({"hello": "world"}, path=target)
        finally:
            os.replace = orig
        out = buf.getvalue()
        assert calls["n"] == 4, f"expected 4 calls, got {calls['n']}"
        assert os.path.exists(target), "target file should exist after success"
        with open(target) as f:
            assert json.load(f) == {"hello": "world"}
        assert "os.replace succeeded on retry" in out, f"missing retry-success log: {out!r}"
        assert "attempt 4/60" in out, f"wrong attempt count in log: {out!r}"
        print("[PASS] test_succeeds_after_retries")
    finally:
        shutil.rmtree(d, ignore_errors=True)

# --- Test 2: always fails -> should raise PermissionError after exhausting retries, log failure line ---
def test_raises_after_exhausting_retries():
    target, d = make_temp_state_file()
    try:
        state.LOCAL_STATE_FILE = target
        def always_fail_replace(src, dst):
            raise PermissionError(5, "Access is denied")
        orig_replace = os.replace
        orig_sleep = state.time.sleep
        os.replace = always_fail_replace
        state.time.sleep = lambda s: None  # skip real sleep for test speed
        buf = io.StringIO()
        raised = False
        try:
            with contextlib.redirect_stdout(buf):
                try:
                    state._local_save_all({"hello": "world2"}, path=target)
                except PermissionError:
                    raised = True
        finally:
            os.replace = orig_replace
            state.time.sleep = orig_sleep
        out = buf.getvalue()
        assert raised, "expected PermissionError to be raised after exhausting retries"
        assert not os.path.exists(target), "target should NOT have been created (replace never succeeded)"
        assert "os.replace FAILED after 60 retries" in out, f"missing failure log: {out!r}"
        print("[PASS] test_raises_after_exhausting_retries")
    finally:
        shutil.rmtree(d, ignore_errors=True)

test_succeeds_after_retries()
test_raises_after_exhausting_retries()
print()
print("ALL PASS")
