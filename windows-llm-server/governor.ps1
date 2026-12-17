# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
  local-llm-suite thermal governor (started by start-llm.ps1 as a background job; not meant to be run by hand).

  Laptops: instead of running flat out until the hard stop and then waiting minutes to cool, the governor
  holds the GPU just under the warn temperature by pausing llama-server for part of every second
  (0-85 %, adjusted each second). Requests keep being answered, only slower. Nothing is changed on the PC:
  no driver, clock, fan or power setting. A pause is an ordinary suspend of the suite's own server process,
  and the server is always resumed before this ends (if the start window dies, Windows ends the server
  through its job object anyway).
#>
param(
    [string]$Smi = '',
    [int]$SrvPid,
    [int]$OwnerPid,
    [int]$Target,
    [int]$StopC,
    [string]$StatusFile,
    [string]$JsonFile = '',
    [string]$Flag = '',
    [bool]$KillOnHot = $false,
    [bool]$UseNvidia = $true
)

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class LlmGovProc {
    [DllImport("ntdll.dll")] static extern int NtSuspendProcess(IntPtr h);
    [DllImport("ntdll.dll")] static extern int NtResumeProcess(IntPtr h);
    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    public static bool Suspend(int pid) { IntPtr h = OpenProcess(0x0800, false, pid); if (h == IntPtr.Zero) return false; try { return NtSuspendProcess(h) == 0; } finally { CloseHandle(h); } }
    public static bool Resume(int pid)  { IntPtr h = OpenProcess(0x0800, false, pid); if (h == IntPtr.Zero) return false; try { return NtResumeProcess(h) == 0; } finally { CloseHandle(h); } }
}
'@

function Get-SensorTemp([string]$SmiPath, [bool]$NvidiaMode) {
    $t = -1
    if ($NvidiaMode -and $SmiPath) {
        try {
            $o = & $SmiPath -i 0 --query-gpu=temperature.gpu --format=csv,noheader,nounits 2>$null
            [void][int]::TryParse(([string]$o).Trim(), [ref]$t)
        } catch { }
        return $t
    }
    try {
        $tz = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($tz -and $tz.CurrentTemperature) {
            $c = [int][math]::Round(($tz.CurrentTemperature / 10.0) - 273.15)
            if ($c -gt 10 -and $c -lt 130) { $t = $c }
        }
    } catch { }
    return $t
}

$p = 0.0; $hot = 0; $miss = 0; $result = 'ended'; $tick = 0; $since = $null; $grace = $false
try {
    while ((Get-Process -Id $SrvPid -ErrorAction SilentlyContinue) -and (Get-Process -Id $OwnerPid -ErrorAction SilentlyContinue)) {
        if ($Flag -and (Test-Path -LiteralPath $Flag)) { break }
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $t = Get-SensorTemp -SmiPath $Smi -NvidiaMode $UseNvidia
        if ($UseNvidia) {
            if ($t -lt 0) { $miss++ } else { $miss = 0 }
        } else {
            $miss = 0
        }
        if ($t -ge 0) {
            if ($t -ge $Target -and $null -eq $since) { $since = Get-Date }
            if ($t -le $Target - 3) { $since = $null }
            $grace = ($null -ne $since) -and (((Get-Date) - $since).TotalSeconds -lt 45)
            if ($t -ge $Target + 3) { $p += 0.15 }
            elseif ($t -ge $Target) { if (-not $grace) { $p += 0.05 } }
            elseif ($t -le $Target - 3) { $p -= 0.05 }
        } elseif ($UseNvidia) {
            $p += 0.15
        }
        $p = [math]::Min(0.85, [math]::Max(0.0, $p))
        if ($t -ge $StopC) { $hot++ } else { $hot = 0 }
        if ($KillOnHot -and ($hot -ge 5 -or ($UseNvidia -and $miss -ge 5))) {
            [void][LlmGovProc]::Resume($SrvPid)
            Stop-Process -Id $SrvPid -Force -ErrorAction SilentlyContinue
            $result = "STOPPED hot=$hot miss=$miss"
            break
        }
        $pct = [int][math]::Round($p * 100)
        $state = if ($pct -gt 0) { 'slowing' } elseif ($grace) { 'fan-grace' } else { 'full-speed' }
        if (($tick++ % 2) -eq 0) {
            try {
                Set-Content -LiteralPath $StatusFile -Value ("{0}|{1}|{2}" -f $t, $pct, $state) -Encoding ASCII
                if ($JsonFile) {
                    ('{{"temp_c":{0},"pause_pct":{1},"state":"{2}","target_c":{3},"stop_c":{4},"updated":"{5}"}}' -f $t, $pct, $state, $Target, $StopC, (Get-Date).ToUniversalTime().ToString('o')) |
                        Set-Content -LiteralPath $JsonFile -Encoding ASCII
                }
            } catch { }
        }
        $pauseMs = [int]($p * 1000)
        if ($pauseMs -gt 0 -and [LlmGovProc]::Suspend($SrvPid)) {
            try { Start-Sleep -Milliseconds $pauseMs } finally { [void][LlmGovProc]::Resume($SrvPid) }
        }
        $left = 1000 - [int]$sw.ElapsedMilliseconds
        if ($left -gt 0) { Start-Sleep -Milliseconds $left }
    }
} finally {
    [void][LlmGovProc]::Resume($SrvPid)
}
$result
