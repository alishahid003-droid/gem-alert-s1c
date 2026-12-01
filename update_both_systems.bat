@echo off
REM 1 Dec 2026 (Ali): keeps the real system and the separate aggressive $100
REM attempt (a full git clone of this same repo, in a sibling folder named
REM gem-alert-s1c_6-AGGRESSIVE) on the EXACT same code at all times. The
REM whole point of running the aggressive attempt as a clone instead of a
REM hand-copied subset of files was to guarantee every fix/filter/exit-rule
REM change is identical between the two -- that guarantee only holds if
REM BOTH folders are pulled together, every time, which is what this script
REM does in one step so it never has to be remembered separately.
REM
REM Run this instead of plain update.bat whenever the aggressive attempt
REM folder exists. If it doesn't exist yet (not set up), this script still
REM safely pulls and restarts the real system exactly like update.bat does,
REM and just prints a note that the aggressive folder wasn't found.

cd /d "%~dp0"
echo === [1/2] Pulling latest code into the REAL system (%~dp0) ===
git pull
echo === Restarting fast watcher (real system) ===
call restart_fast_watch.bat
echo === Restarting dashboard (http://localhost:8787) ===
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -match 'dashboard\.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
start "GemAlert Dashboard" /min cmd /c "cd /d %~dp0 && python dashboard.py"

echo.
set AGGRO_DIR=%~dp0..\gem-alert-s1c_6-AGGRESSIVE
if exist "%AGGRO_DIR%\.git" (
    echo === [2/2] Pulling latest code into the AGGRESSIVE attempt (%AGGRO_DIR%) ===
    pushd "%AGGRO_DIR%"
    git pull
    echo === NOTE: restart local_runner.py in the aggressive folder's own window yourself ===
    echo === (this script does not touch its running process, since it uses its own ===
    echo ===  separate wallet/.env and you should confirm it picked up the pull first) ===
    popd
) else (
    echo === [2/2] Skipped: no aggressive attempt folder found at %AGGRO_DIR% ===
    echo === (expected if it has not been set up yet -- this is not an error) ===
)

echo.
echo === Done. Dashboard: http://localhost:8787 ===
