# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  Read-only: tells you in one clear screen whether the local LLM is ON or OFF, plus RAM, GPU/iGPU, and Temp.
#>
. (Join-Path $PSScriptRoot 'common.ps1')

$procs  = @(Get-OwnServerProcesses)
$active = (Invoke-Native -Exe (Join-Path $env:SystemRoot 'System32\powercfg.exe') -Arguments @('/getactivescheme')).Output -join ' '
$llm    = [string](Get-Prop (Read-JsonFile $StateFile) 'LlmSchemeGuid' '')
$planOn = [bool]($llm -and $active -match [regex]::Escape($llm))
$ram    = Get-SystemRamInfo
$gpuAny = Get-AnyGpuInfo

Write-Host ''
if ($procs.Count -gt 0) {
    Write-Host ("  [ON] LLM Running (llama-server PID {0})" -f (($procs | ForEach-Object { $_.Id }) -join ', ')) -ForegroundColor Green
    Write-Host '       Stop anytime: Ctrl+C in the launch window, or trigger Master Killswitch.'
    $ls = @(Get-NetTCPConnection -State Listen -OwningProcess $procs[0].Id -ErrorAction SilentlyContinue)
    if (@($ls | Where-Object { [string]$_.LocalAddress -eq '0.0.0.0' }).Count -gt 0) {
        $lp = $ls[0].LocalPort
        $ips = (Get-LanAddresses | ForEach-Object { "http://$($_.IP):$lp/v1" }) -join '  '
        Write-Host "       LAN mode: other PCs use $ips" -ForegroundColor Green
    } elseif ($ls.Count -gt 0) {
        Write-Host "       Local only: http://127.0.0.1:$($ls[0].LocalPort)/v1"
    }
} else {
    Write-Host "  [OFF] LLM Stopped (folder: $PrismDir)" -ForegroundColor Cyan
}
Write-Host ("  RAM  : {0} MB free of {1} MB total" -f $ram.FreeMiB, $ram.TotalMiB)
Write-Host ("  GPU  : {0} (backend: {1})" -f $gpuAny.Name, $gpuAny.Backend)
Write-Host ("  Models folder: {0}" -f $ModelsDir)
$g = Get-GpuStats
if ($g) { Write-Host ("  Stats: {0} C, {1}% util, {2}/{3} MiB VRAM" -f $g.TempC, $g.UtilPct, $g.UsedMiB, $g.TotalMiB) }
if ($planOn) {
    if ($procs.Count -gt 0) { Write-Host "  Power plan: '$LlmPlanName' (restored automatically when stopped)" -ForegroundColor Green }
    else { Write-Host "  Power plan: '$LlmPlanName' still active (run power-plan.ps1 -Action Restore)" -ForegroundColor Yellow }
}
Write-Host ''
