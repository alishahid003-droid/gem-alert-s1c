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
REM matches a process that still has a matching window title -- a process
REM that loses its title, was started differently, or is a background child
REM (confirmed real case: PID 7852/17424, the shadow sim, survived a
REM window-title kill earlier today). Switched to the SAME reliable
REM CommandLine-matching pattern start_local_mode.bat and run_shadow_sim_v3.bat
REM already use for their own self-cleaning kill steps -- matches on the
REM actual command line (what's really running), not a UI property that can
REM go stale. Covers every real process pattern across both systems in one
REM pass: fast watcher, local_runner, dashboard, and the shadow sim.
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -match 'worker_fast_watch|run_fast_watch|worker_early_watch|local_runner|dashboard\.py|shadow_compound_sim' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 3 /nobreak > nul
echo Verifying nothing was left behind...
powershell -NoProfile -Command "$left = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'worker_fast_watch|run_fast_watch|worker_early_watch|local_runner|dashboard\.py|shadow_compound_sim' }; if ($left) { Write-Host 'WARNING: processes still running after kill attempt:' -ForegroundColor Red; $left | Select-Object ProcessId,CommandLine | Format-Table -AutoSize } else { Write-Host 'Confirmed clean: no GemAlert/shadow-sim processes remain.' -ForegroundColor Green }"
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
echo Waiting 10 seconds for everything to come up before checking status...
timeout /t 10 /nobreak > nul

echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0check_status.ps1"

echo.
echo ================================================================
echo   DUPLICATE CHECK -- exactly one of each process expected
echo ================================================================
REM 3 Dec 2026 (Claude, real incident: "I still see two local runner files
REM being run" found today after a restart that silently left a stray
REM process behind). Counts live processes per pattern -- anything other
REM than exactly 1 is flagged instead of silently trusted.
powershell -NoProfile -Command "$patterns = @{'local_runner'='local_runner\.py'; 'fast_watch'='worker_fast_watch|run_fast_watch'; 'dashboard'='dashboard\.py'; 'shadow_sim'='shadow_compound_sim'}; $ok = $true; foreach ($name in $patterns.Keys) { $procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match $patterns[$name] }; $count = ($procs | Measure-Object).Count; if ($count -eq 1) { Write-Host ("  {0,-12} : 1 running (OK)" -f $name) -ForegroundColor Green } elseif ($count -eq 0) { Write-Host ("  {0,-12} : 0 running (NOT STARTED)" -f $name) -ForegroundColor Red; $ok = $false } else { Write-Host ("  {0,-12} : {1} running -- DUPLICATE, this should be 1" -f $name, $count) -ForegroundColor Red; $procs | Select-Object ProcessId,CreationDate | Format-Table -AutoSize; $ok = $false } }; if ($ok) { Write-Host 'All processes confirmed: exactly one of each, no duplicates.' -ForegroundColor Green } else { Write-Host 'ACTION NEEDED: see red lines above before trusting this restart.' -ForegroundColor Yellow }"

echo.
echo ================================================================
echo   ALL DONE. Check the duplicate-check and status output above.
echo   Everything should say RUNNING / OK in green, exactly once each.
echo   If anything is red, tell Claude exactly what it says.
echo ================================================================
pause
