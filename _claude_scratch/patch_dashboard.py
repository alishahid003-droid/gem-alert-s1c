path = "dashboard.py"
with open(path) as f:
    src = f.read()

old = '''  const trades = data.trade_log || [];
  document.getElementById("trade_log").innerHTML = trades.length ? `
    <table><thead><tr><th>When</th><th>Side</th><th>Chain</th><th>Token</th><th>USD</th><th>OK</th><th>Reason</th></tr></thead>
    <tbody>${trades.slice(0, 30).map(t => `<tr>
      <td title="${esc(t.ts_fmt)}">${esc(t.ago)}</td>
      <td class="side-${esc(t.side)}">${esc((t.side || "").toUpperCase())}</td>
      <td>${esc(t.chain)}</td><td class="mono">${esc(t.token)}</td>
      <td>${t.usd_amount != null ? '$' + Number(t.usd_amount).toFixed(2) : '-'}</td>
      <td class="${t.ok ? 'ok-yes' : 'ok-no'}">${t.ok ? 'yes' : 'no'}</td>
      <td>${esc(t.reason)}</td>
    </tr>`).join("")}</tbody></table>` : '<div class="empty">No trades logged yet.</div>';'''

new = '''  const trades = data.trade_log || [];
  // 15 Nov 2026 (Ali, explicit instruction -- real-time execution-speed visibility after a
  // manual RHC test felt slow): Exec Time shows the REAL wall-clock submit-to-confirm
  // duration swap_executor.py measured for that trade (ExecutionResult.elapsed_seconds,
  // via trade_ops.hardened()). Colors flag anything genuinely slow -- >10s amber, >20s red
  // -- since on a fast-moving memecoin that's real missed-edge time, not just a number.
  const execTimeClass = (s) => s == null ? '' : (s > 20 ? 'exec-slow' : (s > 10 ? 'exec-warn' : 'exec-ok'));
  document.getElementById("trade_log").innerHTML = trades.length ? `
    <table><thead><tr><th>When</th><th>Side</th><th>Chain</th><th>Token</th><th>USD</th><th>OK</th><th>Exec Time</th><th>Reason</th></tr></thead>
    <tbody>${trades.slice(0, 30).map(t => `<tr>
      <td title="${esc(t.ts_fmt)}">${esc(t.ago)}</td>
      <td class="side-${esc(t.side)}">${esc((t.side || "").toUpperCase())}</td>
      <td>${esc(t.chain)}</td><td class="mono">${esc(t.token)}</td>
      <td>${t.usd_amount != null ? '$' + Number(t.usd_amount).toFixed(2) : '-'}</td>
      <td class="${t.ok ? 'ok-yes' : 'ok-no'}">${t.ok ? 'yes' : 'no'}</td>
      <td class="${execTimeClass(t.elapsed_seconds)}">${t.elapsed_seconds != null ? Number(t.elapsed_seconds).toFixed(1) + 's' : '-'}</td>
      <td>${esc(t.reason)}</td>
    </tr>`).join("")}</tbody></table>` : '<div class="empty">No trades logged yet.</div>';'''

assert old in src, "trade_log table anchor not found"
src = src.replace(old, new, 1)
with open(path, "w") as f:
    f.write(src)
print("patched dashboard.py trade_log table")
