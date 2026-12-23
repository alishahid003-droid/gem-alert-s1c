# Reliable stop step for restart_everything.bat (3 Dec 2026, Claude; elevation
# check added 24 Dec 2026 after a REAL regression confirmed live on Ali's
# machine: tasklist showed 9 leftover cmd.exe wrapper windows + stacked
# python.exe workers after several restarts, same symptom as the 23 Dec 2026
# duplicate-process bug -- Stop-Process -Force run from a NON-elevated
# restart_everything.bat silently cannot touch a process that is running
# ELEVATED (started from an Administrator cmd window earlier), and
# -ErrorAction SilentlyContinue was swallowing that failure without ever
# telling Ali the real reason. The script already had a correct verify step
# (see "WARNING: processes still running" below) -- the real gap was that an
# access-denied failure looked IDENTICAL to any other failure, with no
# actionable next step. Fixed: detect access-denied specifically and say
# exactly what to do about it.
#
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

# 24 Dec 2026: fail loudly and immediately if this script itself is not
# running elevated -- every prior "mystery" leftover-process incident
# (23 Dec, 24 Dec) traced back to exactly this, so there is no reason to
# let the kill step run non-elevated and only discover the failure after
# the fact via the verify step below.
$currentPrincipal = New-Object Security.Principal.WindowsPrincipal(
    [Security.Principal.WindowsIdentity]::GetCurrent())
$isElevated = $currentPrincipal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isElevated) {
    Write-Host "================================================================" -ForegroundColor Red
    Write-Host "  STOP: this restart is NOT running as Administrator." -ForegroundColor Red
    Write-Host "  Killing an elevated GemAlert process from here will silently" -ForegroundColor Red
    Write-Host "  fail, leaving it running -- this is exactly what caused the" -ForegroundColor Red
    Write-Host "  stacked-process bug on 23 and 24 Dec 2026." -ForegroundColor Red
    Write-Host "" -ForegroundColor Red
    Write-Host "  Close this window. Right-click restart_everything.bat (or the" -ForegroundColor Red
    Write-Host "  Command Prompt shortcut you use to run it) and choose" -ForegroundColor Red
    Write-Host "  'Run as administrator', then run the restart again." -ForegroundColor Red
    Write-Host "================================================================" -ForegroundColor Red
    exit 1
}

$pattern = 'worker_fast_watch|run_fast_watch|worker_early_watch|local_runner|dashboard\.py|shadow_compound_sim'

Write-Host "Running elevated -- confirmed. Stopping all GemAlert + shadow sim processes..." -ForegroundColor Green
$killErrors = @()
Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and $_.CommandLine -match $pattern
} | ForEach-Object {
    try {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop
    } catch {
        $killErrors += [PSCustomObject]@{ ProcessId = $_.ProcessId; Error = $_.Exception.Message }
    }
}

if ($killErrors) {
    Write-Host "WARNING: some kill attempts raised an error:" -ForegroundColor Red
    $killErrors | Format-Table -AutoSize
}

Start-Sleep -Seconds 3

Write-Host "Verifying nothing was left behind..."
$left = Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and $_.CommandLine -match $pattern
}
if ($left) {
    Write-Host "================================================================" -ForegroundColor Red
    Write-Host "  WARNING: processes still running after kill attempt:" -ForegroundColor Red
    Write-Host "================================================================" -ForegroundColor Red
    $left | Select-Object ProcessId, CommandLine | Format-Table -AutoSize
    Write-Host "  If this keeps happening even though this window IS elevated," -ForegroundColor Yellow
    Write-Host "  tell Claude the exact ProcessId/CommandLine rows above." -ForegroundColor Yellow
} else {
    Write-Host "Confirmed clean: no GemAlert/shadow-sim processes remain." -ForegroundColor Green
}
