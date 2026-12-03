@echo off
REM Shadow compound simulator v3 (20 Nov 2026): adds close-time confirm-check, execution
REM delay modeling, honest stuck/illiquid tracking, and a friction stress-test report mode
REM (--report). Continues the SAME equity pool from v2 (reads logs\shadow_compound_sim.jsonl
REM on startup -- does NOT reset to $115). Writes ONLY to that same file. Safe alongside live bot.
REM
REM 27 Nov 2026: added a kill-step (mirrors start_local_mode.bat's pattern) so running this
REM script twice in a row -- or running restart_everything.bat more than once -- replaces the
REM old shadow-sim process instead of stacking a duplicate one alongside it.
REM
REM 3 Dec 2026 (Claude, real incident: shadow sim went permanently silent after a restart --
REM confirmed root cause via logs\shadow_compound_sim_stdout.log: the process died to an
REM unhandled KeyboardInterrupt at 09:30:46 UTC and was never relaunched. The SAME interrupt
REM class hit fast_watch and local_runner around the same time (confirmed in their own logs)
REM but both of those survived because run_fast_watch.bat already wraps its python process in
REM a ":loop / goto loop" auto-restart -- this script launched python directly with no such
REM wrapper, so one interrupt killed it for good. Fix: launch via a small restart-loop batch
REM file, same proven pattern as run_fast_watch.bat, so a crash here now behaves the same way
REM a crash there already does (auto-relaunch after 15s) instead of silently going dark.
cd /d "%~dp0"
echo === Stopping old shadow sim copy (if any) ===
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -match 'shadow_compound_sim_v3' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak > nul
start "GemAlert ShadowSimV3" /min cmd /c "%~dp0run_shadow_sim_v3_loop.bat"
echo Started v3 (auto-restarting loop). Log: logs\shadow_compound_sim_stdout.log  Data: logs\shadow_compound_sim.jsonl
