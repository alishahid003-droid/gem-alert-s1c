@echo off
REM ONE script that does the whole restart sequence Ali was doing by hand
REM across multiple windows (24 Nov 2026: "running multiple instances is so
REM confusing... which one is done, which one is not done"). Double-click
REM this ONE file, wait for it to finish, done -- no other window, no manual
REM git pull/stop/start steps, no judgment calls about what's already done.
REM
REM Order: pull latest code -> stop everything (real system + shadow sim,
REM using the same "GemAlert*" window-title convention stop_local_mode.bat
REM already uses) -> start the real system (start_local_mode.bat, which
REM does its own git pull + fast watcher + cycle supervisor + dashboard) ->
REM start the shadow sim -> show the status check so you SEE the result
REM instead of having to guess.
cd /d "%~dp0"

REM 24 Dec 2026 (Claude, real incident confirmed on Ali's machine via tasklist: 9 leftover
REM cmd.exe wrapper windows + stacked python.exe workers after several restarts -- traced to
REM this restart running NON-elevated, so Stop-Process -Force in stop_all.ps1 could not touch
REM an elevated leftover and silently failed). Fail fast, right here at Step 1, instead of
REM three steps in -- same elevation check stop_all.ps1 now also makes on its own, as a
REM second line of defense if this one is ever skipped.
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo ================================================================
    echo   STOP: this window is NOT running as Administrator.
    echo   Killing an elevated GemAlert process from here will silently fail,
    echo   leaving it running -- this caused the stacked-process bug on
    echo   23 and 24 Dec 2026.
    echo.
    echo   Close this window. Right-click restart_everything.bat and choose
    echo   "Run as administrator", then run it again.
    echo ================================================================
    pause
    exit /b 1
)

echo ================================================================
echo   STEP 1 of 4: Pulling latest code
echo ================================================================
git pull

echo.
echo ================================================================
echo   STEP 2 of 4: Stopping everything (real system + shadow sim)
echo ================================================================
REM 3 Dec 2026 (Claude, real incident: orphaned processes from a prior run
REM survived this exact step today because taskkill's WINDOWTITLE filter only
REM matches a process that still has a matching window title (confirmed real
REM case: PID 7852/17424, the shadow sim, survived a window-title kill
REM earlier today). First fix attempt used an inline PowerShell -Command
REM string, which cmd.exe then mangled into "Unexpected token" parser errors
REM (nested quotes + format operators do not survive cmd's own parsing of a
REM long -Command string) -- same fragility check_status.ps1's own header
REM comment already warns about. Fixed properly this time: a real stop_all.ps1
REM file, same proven pattern as check_status.ps1, no inline string at all.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_all.ps1"
echo Done.

echo.
echo ================================================================
echo   STEP 3 of 4: Starting the real system
echo ================================================================
call start_local_mode.bat

echo.
echo ================================================================
echo   STEP 4 of 4: Starting the shadow sim (paper trading)
echo ================================================================
call run_shadow_sim_v3.bat

echo.
echo Waiting for all required processes to actually come up (real check, not a fixed sleep)...
REM 4 Dec 2026 (Ali, real incident): even the 20s fixed sleep above was
REM sometimes too short for a cold Python start, so the status/duplicate
REM checks right after it reported real, just-started processes as
REM "NOT STARTED" -- a false alarm that looked like a broken restart when
REM the system was actually fine a few seconds later. Replaced with a real
REM poll (wait_for_processes.ps1): it checks the actual Win32_Process list
REM every 2s, up to 60s, and moves on the MOMENT all 4 are really alive --
REM never waits longer than it has to, and never reports a false "not
REM started" for a process that just needed a few more seconds to come up.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0wait_for_processes.ps1"

echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0check_status.ps1"

echo.
echo ================================================================
echo   DUPLICATE CHECK -- exactly one of each process expected
echo ================================================================
REM 3 Dec 2026 (Claude, real incident: "I still see two local runner files
REM being run" found today after a restart that silently left a stray
REM process behind). First fix attempt was an inline PowerShell -Command
REM string that broke the same way the stop-step one did (cmd.exe mangled
REM the nested quotes/format operators). Fixed properly: a real
REM duplicate_check.ps1 file, same pattern as check_status.ps1 and stop_all.ps1.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0duplicate_check.ps1"

echo.
echo ================================================================
echo   ALL DONE. Check the duplicate-check and status output above.
echo   Everything should say RUNNING / OK in green, exactly once each.
echo   If anything is red, tell Claude exactly what it says.
echo ================================================================
pause
