# Duplicate/missing-process check for restart_everything.bat (3 Dec 2026, Claude).
# Real .ps1 file -- same reasoning as stop_all.ps1's header comment: an inline
# cmd -Command string with nested quotes and format operators broke with
# "Unexpected token" parser errors when run through restart_everything.bat.
#
# Confirms exactly one of each real process is running after a restart --
# catches both a silent duplicate ("I still see two local runner files
# being run", a real incident from earlier today) and a process that failed
# to start at all.

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

Write-Host "================================================================"
Write-Host "  DUPLICATE CHECK -- exactly one of each process expected"
Write-Host "================================================================"

$patterns = [ordered]@{
    "local_runner" = "local_runner\.py"
    "fast_watch"   = "worker_fast_watch|run_fast_watch"
    "dashboard"    = "dashboard\.py"
    "shadow_sim"   = "shadow_compound_sim"
}

$ok = $true
foreach ($name in $patterns.Keys) {
    $procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match $patterns[$name] }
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
