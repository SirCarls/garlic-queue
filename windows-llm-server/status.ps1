# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  Read-only: tells you in one line whether the local LLM is ON or OFF, and whether the
  "LLM Cool" power plan is still active. Changes nothing.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\status.ps1   (from the folder with the scripts)
#>
. (Join-Path $PSScriptRoot 'common.ps1')

$procs  = @(Get-OwnServerProcesses)
$active = (Invoke-Native -Exe (Join-Path $env:SystemRoot 'System32\powercfg.exe') -Arguments @('/getactivescheme')).Output -join ' '
$llm    = [string](Get-Prop (Read-JsonFile $StateFile) 'LlmSchemeGuid' '')
$planOn = [bool]($llm -and $active -match [regex]::Escape($llm))

Write-Host ''
if ($procs.Count -gt 0) {
    Write-Host ("  LLM: ON   (llama-server PID {0})" -f (($procs | ForEach-Object { $_.Id }) -join ', ')) -ForegroundColor Green
    Write-Host '       Turn off: Ctrl+C or close the start-llm window.'
    $ls = @(Get-NetTCPConnection -State Listen -OwningProcess $procs[0].Id -ErrorAction SilentlyContinue)
    if (@($ls | Where-Object { [string]$_.LocalAddress -eq '0.0.0.0' }).Count -gt 0) {
        $lp = $ls[0].LocalPort
        $ips = (Get-LanAddresses | ForEach-Object { "http://$($_.IP):$lp/v1" }) -join '  '
        Write-Host "       LAN mode: other PCs use $ips" -ForegroundColor Green
    } elseif ($ls.Count -gt 0) { Write-Host "       This PC only: http://127.0.0.1:$($ls[0].LocalPort)/v1" }
} else {
    Write-Host "  LLM: OFF  (no llama-server running from $PrismDir)" -ForegroundColor Cyan
}
if ($planOn) {
    if ($procs.Count -gt 0) { Write-Host "  Power plan: '$LlmPlanName' (temporary, restored when the LLM stops)" -ForegroundColor Green }
    else {
        Write-Host "  Power plan: '$LlmPlanName' is STILL ACTIVE but the LLM is off (window was closed?)." -ForegroundColor Yellow
        Write-Host "       Restore yours: powershell -ExecutionPolicy Bypass -File `"$PSScriptRoot\power-plan.ps1`" -Action Restore"
    }
} else {
    Write-Host '  Power plan: your normal plan' -ForegroundColor Cyan
}
$reaInfo = Get-Prop (Read-JsonFile $ManifestFile) 'Rea'
if ($reaInfo) {
    Write-Host ("  REA: installed ({0}, tool profile {1}{2}); Cline starts it when needed" -f (Get-Prop $reaInfo 'Version' '?'), (Get-Prop $reaInfo 'Profile' '?'), $(if (Get-Prop $reaInfo 'Ghidra' $false) { ', Ghidra' } else { '' }))
}
$st = Read-JsonFile $StateFile
if ((Get-Prop $st 'KeyEnvVar' '') -ne '') { Write-Host '  C_LLM_API_KEY user variable: set by garlic-key.ps1 (remove with -Action Clear)' }
$g = Get-GpuStats
if ($g) { Write-Host ("  GPU: {0} C, {1}% busy, {2}/{3} MiB VRAM" -f $g.TempC, $g.UtilPct, $g.UsedMiB, $g.TotalMiB) }
Write-Host ''
