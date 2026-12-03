# Reliable stop step for restart_everything.bat (3 Dec 2026, Claude).
# Real .ps1 file, not an inline cmd -Command string -- the same lesson
# check_status.ps1's own header comment already states, which the first
# version of this fix ignored and broke on nested-quote/line-continuation
# fragility inside restart_everything.bat (confirmed: "Unexpected token"
# parser errors when cmd.exe mangled a long inline -Command string).
#
# Matches by CommandLine (what's actually running), not window title --
# window-title matching is what let real orphaned processes (PID 7852/17424,
# the shadow sim; an earlier 6-PID generation from 12/2) survive a restart
# earlier today. Excludes $PID (this script's own process) so the
# verification step never flags itself as a leftover process.

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$pattern = 'worker_fast_watch|run_fast_watch|worker_early_watch|local_runner|dashboard\.py|shadow_compound_sim'

Write-Host "Stopping all GemAlert + shadow sim processes..."
Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and $_.CommandLine -match $pattern
} | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
}

Start-Sleep -Seconds 3

Write-Host "Verifying nothing was left behind..."
$left = Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and $_.CommandLine -match $pattern
}
if ($left) {
    Write-Host "WARNING: processes still running after kill attempt:" -ForegroundColor Red
    $left | Select-Object ProcessId, CommandLine | Format-Table -AutoSize
} else {
    Write-Host "Confirmed clean: no GemAlert/shadow-sim processes remain." -ForegroundColor Green
}
