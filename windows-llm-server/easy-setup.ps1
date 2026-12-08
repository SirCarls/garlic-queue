# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  What SETUP.bat runs: setup.ps1, then (one Windows "Yes" prompt) lan-access.ps1 -Action Allow -SetPrivate,
  then shows you the key file to copy to the other PC. Run it from a normal window, not as admin.
#>
. (Join-Path $PSScriptRoot 'common.ps1')

if (Test-IsElevated) { Write-Bad 'Please double-click SETUP.bat normally (not "Run as administrator").'; exit 1 }

Write-Step 'Step 1 of 3: downloading the AI program and model (a few GB, this takes a while)'
$gs = Get-GpuStats
$first = (Get-BenchProfiles $(if ($gs) { $gs.TotalMiB } else { 6144 }))[0]
Write-Ok "Starting model for this PC: $first (BENCH.bat can test the others)"
& (Join-Path $PSScriptRoot 'setup.ps1') -Profile $first
if (-not (Test-Path -LiteralPath (Join-Path $LlmRoot 'best-profile.txt'))) { Set-Content -LiteralPath (Join-Path $LlmRoot 'best-profile.txt') -Value $first }
if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne $null) { Write-Bad 'Setup did not finish. Send a screenshot of this window.'; exit 1 }

Write-Step 'Step 2 of 3: letting your other PC reach it. Windows will ask "Do you want to allow..." - click Yes.'
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
$lanLog = Join-Path $LogsDir 'lan-access-admin.log'
if (Test-Path -LiteralPath $lanLog) { Remove-Item -LiteralPath $lanLog -Force }
$lanArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + (Join-Path $PSScriptRoot 'lan-access.ps1') + '"'),
             '-Action', 'Allow', '-SetPrivate', '-LogFile', ('"' + $lanLog + '"'))
try {
    $p = Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') `
        -ArgumentList $lanArgs -Verb RunAs -Wait -PassThru
} catch { Write-Bad 'You clicked No (or Windows refused). Double-click SETUP.bat again and click Yes.'; exit 1 }
Write-Host '  What the admin step did:'
if (Test-Path -LiteralPath $lanLog) {
    Get-Content -LiteralPath $lanLog | Where-Object { $_ -match '^\[(ok|!|x)\]' } | ForEach-Object { Write-Host "    $_" }
} else { Write-Note "No log from the admin step (exit code $($p.ExitCode)). Send a screenshot of this window." }

Write-Step 'Step 3 of 3: the password file'
Write-Host 'A folder window opens with the file api.key selected. Copy it to the computer that will use this AI'
Write-Host 'and keep it private there (on Linux, for example: ~/.config/llm-keys/<name>.key with chmod 600).'
Start-Process explorer.exe -ArgumentList ('/select,"' + $KeyFile + '"')
Write-Host ''
Write-Ok 'All set. To turn the AI on, double-click START.bat (keep its window open).'
exit 0
