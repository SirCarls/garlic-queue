# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  Read-only health check for a running start-llm.ps1 session. Changes nothing.
  Checks: binding (loopback only, or LAN mode from start-llm.ps1 -Lan with its firewall rule), API key enforcement, web UI off, key-file ACL, VRAM headroom,
  GPU temperature, power plan, and a short tokens/second test.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\verify.ps1
#>
[CmdletBinding()]
param([ValidateRange(1024, 65535)][int]$Port = 8080, [switch]$SkipSpeedTest)

. (Join-Path $PSScriptRoot 'common.ps1')
$fail = 0
function Pass([string]$m) { Write-Ok $m }
function Fail([string]$m) { Write-Bad $m; $script:fail++ }
$base = "http://127.0.0.1:$Port"

# 1. process
$procs = @(Get-OwnServerProcesses)
if ($procs.Count -eq 1) { Pass "llama-server running (PID $($procs[0].Id)) from $PrismDir" }
elseif ($procs.Count -eq 0) { Fail 'The local LLM is OFF. Start it with start-llm.ps1 first.'; exit 1 }
else { Fail "$($procs.Count) llama-server processes from $PrismDir are running; expected one." }

# 2. binding
$listen = @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
if ($listen.Count -eq 0) { Fail "Nothing is listening on port $Port." }
else {
    $addrs = @($listen | ForEach-Object { [string]$_.LocalAddress } | Sort-Object -Unique)
    $bad = @($addrs | Where-Object { $_ -ne '127.0.0.1' -and $_ -ne '0.0.0.0' })
    if ($bad.Count -gt 0) { Fail ("Port $Port is bound to unexpected addresses: " + ($bad -join ', ')) }
    elseif ($addrs -notcontains '0.0.0.0') { Pass "Port $Port is bound to 127.0.0.1 only" }
    else {
        Pass "LAN mode: port $Port is open to the network (started with -Lan); the key checks below still apply"
        $fw = Get-LanFirewallState $Port
        if ($fw.Error) { Write-Note "Could not read firewall rules: $($fw.Error)" }
        elseif ($fw.Allow.Count -gt 0) { Pass "Firewall allow rule present ($($fw.Allow[0].DisplayName))" }
        else { Write-Note 'Could not confirm the firewall rule from this window (normal if SETUP.bat ran fine). Test from the other PC.' }
        foreach ($b in $fw.Block) { Fail "Firewall Block rule '$($b.DisplayName)' blocks other PCs (lan-access.ps1 -Action Remove -RemoveBlockRules)." }
        foreach ($a in (Get-LanAddresses)) {
            if ($a.Category -eq 'Public') { Write-Note "Network '$($a.Adapter)' ($($a.IP)) is Public: the rule does not apply there." }
            else { Pass "Other PCs can use http://$($a.IP):$Port/v1 ($($a.Adapter), $($a.Category))" }
        }
    }
    $owner = @($listen | Where-Object { $procs.Id -notcontains $_.OwningProcess })
    if ($owner.Count -gt 0) { Fail "Port $Port is owned by another process (PID $($owner[0].OwningProcess))." }
}

# 3. authentication
$h = Invoke-Http -Url "$base/health" -TimeoutSec 10
if ($h.Status -eq 200) { Pass '/health answers' } else { Fail "/health returned $($h.Status)" }
# llama-server deliberately leaves /health and /v1/models open, so test a protected endpoint:
# the chat endpoint. A refused request never reaches the model, so these two cost nothing.
$probe = '{"messages":[{"role":"user","content":"hi"}],"max_tokens":1}'
$anon = Invoke-Http -Method POST -Url "$base/v1/chat/completions" -Body $probe -TimeoutSec 15
if ($anon.Status -eq 401) { Pass 'Chat request without a key is rejected (401)' } else { Fail "Chat request without a key returned $($anon.Status), expected 401" }
$wrong = Invoke-Http -Method POST -Url "$base/v1/chat/completions" -ApiKey ('0' * 64) -Body $probe -TimeoutSec 15
if ($wrong.Status -eq 401) { Pass 'Chat request with a wrong key is rejected (401)' } else { Fail "Wrong key returned $($wrong.Status), expected 401" }
$key = Read-ApiKey
$props = Invoke-Http -Url "$base/props" -ApiKey $key -TimeoutSec 30
if ($props.Status -eq 200) {
    $n = Get-Prop (Get-Prop ($props.Body | ConvertFrom-Json) 'default_generation_settings') 'n_ctx' 0
    Pass "Request with the key is accepted; server context = $n tokens (garlic-queue reads this when context_tokens = 0)"
} else { Fail "Request with the key returned $($props.Status)" }

# 4. web UI disabled
$root = Invoke-Http -Url "$base/" -TimeoutSec 10
if ($root.Status -eq 200 -and $root.Body -match '<html') { Fail 'A web UI is being served at /. Expected --no-webui.' }
else { Pass "No web UI at / (HTTP $($root.Status))" }

# 5. key file ACL
try {
    $acl = Get-Acl -LiteralPath $KeyFile
    $me = Get-CurrentUserSid
    $others = @($acl.Access | Where-Object {
        try { $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -ne $me } catch { $true } })
    if ($acl.AreAccessRulesProtected -and $others.Count -eq 0) { Pass "api.key: inheritance off, only $env:USERNAME has access" }
    else { Fail ('api.key ACL also grants: ' + (($others | ForEach-Object { $_.IdentityReference.Value }) -join ', ')) }
} catch { Fail "Could not read the api.key ACL: $($_.Exception.Message)" }

# 6. GPU
$g = Get-GpuStats
if ($g) {
    $ceil = [int]($g.TotalMiB * 0.92)
    if ($g.UsedMiB -le $ceil) { Pass ("VRAM {0} MiB used of {1} MiB" -f $g.UsedMiB, $g.TotalMiB) }
    else { Fail ("VRAM {0} MiB used, above the {1} MiB ceiling" -f $g.UsedMiB, $ceil) }
    if ($g.TempC -lt 76) { Pass ("GPU {0} C" -f $g.TempC) } elseif ($g.TempC -lt 82) { Write-Note "GPU $($g.TempC) C (yellow zone)" } else { Fail "GPU $($g.TempC) C (red zone)" }
    if ($g.UsedMiB -lt 600) { Write-Note 'VRAM use is low: the model may be asleep after 180 s idle. The speed test will wake it.' }
} else { Fail 'nvidia-smi gave no data' }

# 7. power plan
$st = Read-JsonFile $StateFile
$active = (Invoke-Native -Exe (Join-Path $env:SystemRoot 'System32\powercfg.exe') -Arguments @('/getactivescheme')).Output -join ' '
$llm = [string](Get-Prop $st 'LlmSchemeGuid' '')
if ($llm -and $active -match [regex]::Escape($llm)) { Pass "Power plan '$LlmPlanName' is active" }
else { Write-Note "Power plan '$LlmPlanName' is not active (fine if you used -NoPowerPlan)." }

# 8. speed
if (-not $SkipSpeedTest) {
    $body = '{"messages":[{"role":"user","content":"Write four sentences about rivers."}],"max_tokens":128}'
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $r = Invoke-Http -Method POST -Url "$base/v1/chat/completions" -ApiKey $key -Body $body -TimeoutSec 600
    $sw.Stop()
    if ($r.Status -eq 200) {
        $j = $r.Body | ConvertFrom-Json
        $t = Get-Prop $j 'timings'
        $gen = Get-Prop $t 'predicted_per_second'
        $pp  = Get-Prop $t 'prompt_per_second'
        if ($gen) { Pass ("Decode {0:N1} tok/s, prompt {1:N1} tok/s ({2:N1} s total, includes any wake-up)" -f [double]$gen, [double]$pp, $sw.Elapsed.TotalSeconds) }
        else {
            $n = Get-Prop (Get-Prop $j 'usage') 'completion_tokens' 0
            Pass ("{0} tokens in {1:N1} s" -f $n, $sw.Elapsed.TotalSeconds)
        }
    } else { Fail "Speed test failed: HTTP $($r.Status)" }
}
$key = $null

Write-Host ''
if ($fail -eq 0) { Write-Ok 'All checks passed.'; exit 0 } else { Write-Bad "$fail check(s) failed."; exit 1 }
