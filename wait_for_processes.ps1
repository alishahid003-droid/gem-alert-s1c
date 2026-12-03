# Polls for all 4 required GemAlert processes to actually be alive, instead of
# a blind fixed sleep (restart_everything.bat used a 20s timeout before this --
# 4 Dec 2026, Ali, real incident: even 20s was sometimes too short for a cold
# Python start, so the duplicate/status check right after it reported real,
# just-started processes as "NOT STARTED" even though they came up fine a few
# seconds later). Same proven Win32_Process + Name='python.exe' + CommandLine
# pattern-match logic as duplicate_check.ps1 (confirmed correct against Ali's
# real machine 4 Dec 2026), run in a retry loop instead of once. Succeeds the
# moment all 4 are seen -- never waits longer than it has to. Caps at
# MAX_WAIT_SECONDS so a genuinely broken start still ends (not an infinite
# loop) and falls through to the normal status/duplicate check, which will
# then correctly show whatever is really missing.

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$patterns = [ordered]@{
    "local_runner" = "local_runner\.py"
    "fast_watch"   = "worker_fast_watch\.py"
    "dashboard"    = "dashboard\.py"
    "shadow_sim"   = "shadow_compound_sim"
}

$MAX_WAIT_SECONDS = 60
$POLL_INTERVAL_SECONDS = 2
$elapsed = 0

Write-Host "Waiting for all 4 required processes to start (real check, not a fixed sleep)..."

while ($elapsed -lt $MAX_WAIT_SECONDS) {
    $pythonProcs = Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' }
    $allUp = $true
    foreach ($name in $patterns.Keys) {
        $count = ($pythonProcs | Where-Object { $_.CommandLine -match $patterns[$name] } | Measure-Object).Count
        if ($count -eq 0) { $allUp = $false }
    }
    if ($allUp) {
        Write-Host "All 4 processes confirmed alive after $elapsed s." -ForegroundColor Green
        exit 0
    }
    Start-Sleep -Seconds $POLL_INTERVAL_SECONDS
    $elapsed += $POLL_INTERVAL_SECONDS
}

Write-Host "Still not all up after $MAX_WAIT_SECONDS s -- continuing to the status check below, which will show exactly what's missing." -ForegroundColor Yellow
exit 1
