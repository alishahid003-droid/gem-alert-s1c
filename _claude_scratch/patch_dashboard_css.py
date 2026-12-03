path = "dashboard.py"
with open(path) as f:
    src = f.read()

old = "  .ok-yes { color:#2ecc71; } .ok-no { color:#e74c3c; }"
new = ("  .ok-yes { color:#2ecc71; } .ok-no { color:#e74c3c; }\n"
       "  .exec-ok { color:#2ecc71; } .exec-warn { color:#f1c40f; } .exec-slow { color:#e74c3c; font-weight:600; }")
assert old in src, "ok-yes css anchor not found"
src = src.replace(old, new, 1)
with open(path, "w") as f:
    f.write(src)
print("patched dashboard.py css")
