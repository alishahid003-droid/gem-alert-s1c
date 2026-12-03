# Duplicate/missing-process check for restart_everything.bat (3 Dec 2026, Claude).
#
# FIXED TWICE on 3 Dec 2026 (real bugs, both caught live on Ali's machine):
#   Fix 1: matched "worker_fast_watch|run_fast_watch" etc against EVERY
#     process's CommandLine -- but "cmd /c run_fast_watch.bat" (the launcher
#     wrapper) and the real "python -u worker_fast_watch.py" it spawns are
#     TWO processes for ONE real worker, both with a matching substring.
#   Fix 2 (this version): narrowing the regex to require "python.*" in front
#     still wasn't enough -- the cmd.exe wrapper's OWN CommandLine literally
#     contains the text "python -u local_runner.py" inside its quoted
#     start-command string (e.g. cmd /c "cd /d ... && python -u
#     local_runner.py ..."), so "python.*local_runner\.py" still matched
#     the wrapper too. Verified this by testing the exact real command-line
#     strings before shipping this version, not by guessing again.
#
# Real fix: filter on Name = 'python.exe' FIRST (a cmd.exe wrapper's Name is
# always 'cmd.exe', regardless of what text is inside its CommandLine), then
# match the script name within that CommandLine. This structurally excludes
# every wrapper, no regex cleverness needed.

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

Write-Host "================================================================"
Write-Host "  DUPLICATE CHECK -- exactly one of each process expected"
Write-Host "================================================================"

$patterns = [ordered]@{
    "local_runner" = "local_runner\.py"
    "fast_watch"   = "worker_fast_watch\.py"
    "dashboard"    = "dashboard\.py"
    "shadow_sim"   = "shadow_compound_sim"
}

$pythonProcs = Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' }

$ok = $true
foreach ($name in $patterns.Keys) {
    $procs = $pythonProcs | Where-Object { $_.CommandLine -match $patterns[$name] }
    $count = ($procs | Measure-Object).Count
    $label = $name.PadRight(12)
    if ($count -eq 1) {
        Write-Host "  $label : 1 running (OK)" -ForegroundColor Green
    } elseif ($count -eq 0) {
        Write-Host "  $label : 0 running (NOT STARTED)" -ForegroundColor Red
        $ok = $false
    } else {
        Write-Host "  $label : $count running -- DUPLICATE, this should be 1" -ForegroundColor Red
        $procs | Select-Object ProcessId, CreationDate | Format-Table -AutoSize
        $ok = $false
    }
}

if ($ok) {
    Write-Host "All processes confirmed: exactly one of each, no duplicates." -ForegroundColor Green
} else {
    Write-Host "ACTION NEEDED: see red lines above before trusting this restart." -ForegroundColor Yellow
}
