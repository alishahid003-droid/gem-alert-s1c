import sys, os, io, contextlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import multichain_sniper as ms

def run(p, env=None):
    env = env or {}
    old = {}
    for k in env:
        old[k] = os.environ.get(k)
        os.environ[k] = env[k]
    try:
        sc = ms.Scanner()
        now = 1_000_000.0
        sc.first[(p["chain"], p["addr"])] = (now - 120, p.get("mcap") or 1)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = sc.evaluate(p, now)
        return result, buf.getvalue()
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

checks = []

# 1. min_mcap_floor: mcap below MC_MIN_MCAP_USD (default 3000)
p = {"chain": "base", "addr": "0xAAA", "name": "x", "src": "gt", "mcap": 500, "liq": 10000}
res, out = run(p)
checks.append(("min_mcap_floor", res is None and "filtered: min_mcap_floor" in out and "0xAAA" in out, out))

# 2. rhc_mcap_floor: robinhood_chain, mcap below 30k but above global min
p = {"chain": "robinhood_chain", "addr": "0xBBB", "name": "x", "src": "gt", "mcap": 15000, "liq": 10000}
res, out = run(p)
checks.append(("rhc_mcap_floor", res is None and "filtered: rhc_mcap_floor" in out and "0xBBB" in out, out))

# 3. mcap_ceiling: robinhood_chain, mcap >= 50k floor (ceiling)
p = {"chain": "robinhood_chain", "addr": "0xCCC", "name": "x", "src": "gt", "mcap": 55000, "liq": 20000}
res, out = run(p)
checks.append(("mcap_ceiling", res is None and "filtered: mcap_ceiling" in out and "0xCCC" in out, out))

# 4. biglaunch_exclusion: robinhood_chain, mcap in "big" range (> wide momentum thresholds, <= wide_cap)
# rhc wide_cap = MC_RHC_MAX_MCAP_USD default 250000; cap=60000; big True needs mcap>cap and <=wide_cap, and NOT caught by floor(30k)/ceiling(50k) checks first.
# Since ceiling check (>=50k) runs BEFORE biglaunch check, and big requires mcap>cap(60k), these ranges don't overlap for rhc (ceiling already eats 50k-250k).
# Use env override to push ceiling above the big-zone so biglaunch check can be reached.
p = {"chain": "robinhood_chain", "addr": "0xDDD", "name": "x", "src": "gt", "mcap": 70000, "liq": 30000}
res, out = run(p, env={"MC_RHC_MAX_MCAP_USD_FLOOR": "999999999"})
checks.append(("biglaunch_exclusion", res is None and "filtered: biglaunch_exclusion" in out and "0xDDD" in out, out))

# 5. liq_floor: liq below MC_MIN_LIQ_USD (4000), chain=base, mcap fine, avoid rhc gates
p = {"chain": "base", "addr": "0xEEE", "name": "x", "src": "gt", "mcap": 10000, "liq": 1000}
res, out = run(p)
checks.append(("liq_floor", res is None and "filtered: liq_floor" in out and "0xEEE" in out, out))

# 6. mcap_liq_ratio: liq>0, mcap/liq >= 1.4
p = {"chain": "base", "addr": "0xFFF", "name": "x", "src": "gt", "mcap": 20000, "liq": 10000}
res, out = run(p)
checks.append(("mcap_liq_ratio", res is None and "filtered: mcap_liq_ratio" in out and "0xFFF" in out and "ratio=2.0" in out, out))

all_ok = True
for name, ok, out in checks:
    status = "PASS" if ok else "FAIL"
    if not ok:
        all_ok = False
    print(f"[{status}] {name}")
    if not ok:
        print("  captured stdout:", repr(out))

print()
print("ALL PASS" if all_ok else "SOME FAILED")
sys.exit(0 if all_ok else 1)
