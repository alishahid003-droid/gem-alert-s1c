@echo off
REM Auto-restart loop for shadow_compound_sim_v3.py (3 Dec 2026, Claude).
REM Same proven pattern as run_fast_watch.bat: if the process dies for any
REM reason (including an unhandled KeyboardInterrupt, the confirmed real
REM cause of the 3 Dec silent-death incident), relaunch it 15s later instead
REM of leaving the shadow sim permanently dark. This file is only ever
REM started BY run_shadow_sim_v3.bat (via "start ... cmd /c"); it is not
REM meant to be double-clicked directly.
cd /d "%~dp0"
if not exist logs mkdir logs
:loop
echo ==== shadow_sim_v3 start %date% %time% ==== >> logs\shadow_compound_sim_stdout.log
python -u shadow_compound_sim_v3.py >> logs\shadow_compound_sim_stdout.log 2>&1
echo ==== shadow_sim_v3 exited %date% %time% (code %errorlevel%), restarting in 15s ==== >> logs\shadow_compound_sim_stdout.log
timeout /t 15 /nobreak > nul
goto loop
