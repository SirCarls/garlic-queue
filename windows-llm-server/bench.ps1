# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  What BENCH.bat runs. Downloads the candidate models (hash-checked), then runs the same 10 math, logic and code
  questions on each one, with thinking on and off, and saves accuracy and speed to logs\bench-<time>.csv.
  Fully hands-off; takes roughly 1 to 2 hours. Close START.bat / START-FAST-MODEL.bat first.
  At the end it starts the best model for the other PC and shares the results with it (key required),
  so nothing has to be copied by hand.
#>
param([string[]]$Profiles = @())
. (Join-Path $PSScriptRoot 'common.ps1')
if ($Profiles.Count -eq 0) { $gs = Get-GpuStats; $Profiles = Get-BenchProfiles $(if ($gs) { $gs.TotalMiB } else { 6144 }) }
Write-Ok ("Models to test on this PC: " + ($Profiles -join ', '))
if (Test-IsElevated) { Write-Bad 'Please double-click BENCH.bat normally (not "Run as administrator").'; exit 1 }
if (@(Get-OwnServerProcesses).Count -gt 0) { Write-Bad 'The AI is ON. Close the START window first, then run BENCH.bat again.'; exit 1 }

$qfile = Join-Path $PSScriptRoot 'bench-questions.json'
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
$out = Join-Path $LogsDir ("bench-{0}.csv" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))

foreach ($p in $Profiles) {
    Write-Step "Getting model for $p (skipped if already downloaded)"
    try { & (Join-Path $PSScriptRoot 'setup.ps1') -Profile $p }
    catch { Write-Bad "Could not get $p : $($_.Exception.Message)"; continue }
    Write-Step "Testing $p"
    & (Join-Path $PSScriptRoot 'start-llm.ps1') -Profile $p -Fast -Mode instruct -KeepAwake -IdleSleepSeconds 0 -BenchFile $qfile -BenchOut $out
}
Write-Host ''
Write-Step 'Results'
if (Test-Path -LiteralPath "$out.summary.txt") { Get-Content -LiteralPath "$out.summary.txt" | ForEach-Object { Write-Host "  $_" } }
Write-Host ''
# Share the results with the main PC (it fetches them over the home network with the key; nothing to send by hand),
# and leave the best model running so the queues can use it straight away.
$share = Join-Path $LogsDir 'share'
New-Item -ItemType Directory -Force -Path $share | Out-Null
Copy-Item -LiteralPath $out -Destination (Join-Path $share 'bench-latest.csv') -Force
if (Test-Path -LiteralPath "$out.summary.txt") { Copy-Item -LiteralPath "$out.summary.txt" -Destination (Join-Path $share 'bench-latest.summary.txt') -Force }
$best = $null
try {
    $rows = @(Import-Csv -LiteralPath $out)
    $best = $rows | Group-Object label | ForEach-Object {
        [pscustomobject]@{ P = $_.Name; C = ($_.Group | Measure-Object correct -Sum).Sum; T = ($_.Group | Measure-Object seconds -Sum).Sum }
    } | Sort-Object @{ e = 'C'; Descending = $true }, @{ e = 'T'; Descending = $false } | Select-Object -First 1
} catch { }
$winner = if ($best) { $best.P } else { $Profiles[0] }
Set-Content -LiteralPath (Join-Path $LlmRoot 'best-profile.txt') -Value $winner   # START.bat uses this from now on
Write-Ok "Best on this PC: $winner. Starting it for your other PC now (results are shared with it). Close this window to turn it off."
& (Join-Path $PSScriptRoot 'start-llm.ps1') -Profile $winner -Lan -IdleSleepSeconds 0 -Mode instruct -Fast -ServeDir $share
exit 0
