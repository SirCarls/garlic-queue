# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  OPTIONAL, ADMIN. Lets other computers on your home network use the local LLM (start-llm.ps1 -Lan).

  Allow  : adds ONE inbound Windows Firewall rule, in group "local-llm-suite":
           TCP <Port>, only for this folder's prism\llama-server.exe, only on Private networks,
           only from your local subnet. Run it once, before the first start-llm.ps1 -Lan, so Windows
           never shows its own "allow access?" prompt (cancelling that prompt creates a Block rule).
  Remove : deletes only rules in group "local-llm-suite", and switches any network that -SetPrivate changed
           back to Public. With -RemoveBlockRules it also deletes inbound Block rules whose program is exactly
           this folder's llama-server.exe (Windows only makes those for this program after the suite ran).
  Status : read-only (no admin needed): rules, block rules, and whether your network is Private.
  Session: what start-llm.ps1 -Lan runs (one Windows Yes/No prompt per start): opens the rule, waits until the
           start-llm window (-WatchPid) is gone, however it ends (Ctrl+C, X, crash), then closes the rule again.
           Between sessions the rule exists but is switched OFF, so the port is shut whenever the AI is off.
  -SetPrivate (with Allow): marks the network(s) this PC is on as Private. Only do this at home.
           Each network it changes is recorded in state.json, and Remove (or uninstall) puts it back.

  Every request still needs the API key in secrets\api.key; this rule only opens the port.

.EXAMPLE
  (admin PowerShell, in the suite folder)
  powershell -ExecutionPolicy Bypass -File .\lan-access.ps1 -Action Allow
  powershell -ExecutionPolicy Bypass -File .\lan-access.ps1 -Action Status
  powershell -ExecutionPolicy Bypass -File .\lan-access.ps1 -Action Remove
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Allow', 'Remove', 'Status', 'Session')][string]$Action,
    [int]$WatchPid = 0,
    [ValidateRange(1024, 65535)][int]$Port = 8080,
    [switch]$SetPrivate,
    [switch]$RemoveBlockRules,
    [string]$LogFile = ''
)

. (Join-Path $PSScriptRoot 'common.ps1')
if ($LogFile) { try { Start-Transcript -LiteralPath $LogFile -Force | Out-Null } catch { } }
trap { Write-Bad "lan-access.ps1 failed: $($_.Exception.Message)"; if ($LogFile) { try { Stop-Transcript | Out-Null } catch { } }; exit 1 }

function Show-Status {
    $fw = Get-LanFirewallState $Port
    if ($fw.Error) { Write-Note "Could not read firewall rules: $($fw.Error)" }
    if ($fw.Allow.Count -gt 0) { Write-Ok ("Firewall: rule for port $Port is in place ({0}), currently {1}" -f $fw.Allow[0].DisplayName, $(if ($fw.Open) { 'OPEN (the AI is on)' } else { 'closed (opens only while the AI is on)' })) }
    else { Write-Note "Firewall: no allow rule for port $Port. Run this script with -Action Allow in an admin window." }
    foreach ($b in $fw.Block) {
        Write-Bad "Firewall: Block rule '$($b.DisplayName)' stops other PCs reaching llama-server. Remove it: -Action Remove -RemoveBlockRules (admin)."
    }
    $lan = Get-LanAddresses
    if ($lan.Count -eq 0) { Write-Note 'This PC has no network address right now (not connected?).' }
    foreach ($a in $lan) {
        $msg = "Network '$($a.Adapter)': $($a.IP), $($a.Category)"
        if ($a.Category -eq 'Public') { Write-Note "$msg. The rule only works on Private networks: Settings > Network & internet > (your Wi-Fi or Ethernet) > Private network, or rerun Allow with -SetPrivate." }
        else { Write-Ok $msg }
    }
}

if ($Action -eq 'Status') { Show-Status; exit 0 }

if (-not (Test-IsElevated)) {
    Write-Bad "lan-access.ps1 -Action $Action changes Windows Firewall, so it needs an admin PowerShell window (right-click PowerShell > Run as administrator)."
    exit 1
}
if (-not (Test-Path -LiteralPath $ServerExe)) { Write-Bad "missing $ServerExe (run setup.ps1 first)."; exit 1 }

if ($Action -eq 'Allow') {
    $name = "LLM suite: llama-server TCP $Port (home network)"
    $have = @(Get-NetFirewallRule -Group $FwGroup -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -eq $name })
    if ($have.Count -gt 0) { $have | Remove-NetFirewallRule }   # recreate, so the program path is current
    # A Block rule for llama-server (from a cancelled Windows prompt) would beat ours: remove it.
    foreach ($b in (Get-LanFirewallState $Port).Block) { $b | Remove-NetFirewallRule; Write-Ok "Removed block rule '$($b.DisplayName)'" }
    New-NetFirewallRule -DisplayName $name -Group $FwGroup -Enabled False -Direction Inbound -Action Allow -Protocol TCP `
        -LocalPort $Port -Program $ServerExe -Profile Private -RemoteAddress LocalSubnet `
        -Description 'Created by lan-access.ps1 (local LLM suite). Remove with lan-access.ps1 -Action Remove.' | Out-Null
    $st = Read-JsonFile $StateFile; if (-not $st) { $st = @{} }
    $st.FirewallRule = @{ Name = $name; Port = $Port; Program = $ServerExe }
    Write-JsonFile $StateFile $st
    Write-Ok "Added '$name' (Private networks, local subnet only, $ServerExe)"
    if ($SetPrivate) {
        foreach ($p in @(Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { [string]$_.NetworkCategory -eq 'Public' })) {
            # Record first, so Remove/uninstall can always put it back.
            $state = Read-JsonFile $StateFile; if (-not $state) { $state = @{} }
            $changed = @(Get-Prop $state 'NetworksMadePrivate' @())
            if ($changed -notcontains [string]$p.Name) { $changed += [string]$p.Name }
            $state.NetworksMadePrivate = $changed
            Write-JsonFile $StateFile $state
            Set-NetConnectionProfile -InterfaceIndex $p.InterfaceIndex -NetworkCategory Private
            Write-Ok "Network '$($p.Name)' is now Private (Remove puts it back to Public)"
        }
    }
    Show-Status
    if ($LogFile) { try { Stop-Transcript | Out-Null } catch { } }
    exit 0
}

if ($Action -eq 'Session') {
    if ($WatchPid -le 0) { Write-Bad 'Session needs -WatchPid.'; exit 1 }
    $rules = @(Get-NetFirewallRule -Group $FwGroup -ErrorAction SilentlyContinue)
    if ($rules.Count -eq 0) {
        $name = "LLM suite: llama-server TCP $Port (home network)"
        New-NetFirewallRule -DisplayName $name -Group $FwGroup -Enabled False -Direction Inbound -Action Allow -Protocol TCP `
            -LocalPort $Port -Program $ServerExe -Profile Private -RemoteAddress LocalSubnet `
            -Description 'Created by lan-access.ps1 (local LLM suite). Remove with lan-access.ps1 -Action Remove.' | Out-Null
        $st = Read-JsonFile $StateFile; if (-not $st) { $st = @{} }
        $st.FirewallRule = @{ Name = $name; Port = $Port; Program = $ServerExe }
        Write-JsonFile $StateFile $st
    }
    foreach ($b in (Get-LanFirewallState $Port).Block) { $b | Remove-NetFirewallRule }
    try {
        Enable-NetFirewallRule -Group $FwGroup
        Write-Ok "Firewall rule OPEN while the AI runs (window PID $WatchPid)"
        while (Get-Process -Id $WatchPid -ErrorAction SilentlyContinue) { Start-Sleep -Seconds 2 }
    } finally {
        Disable-NetFirewallRule -Group $FwGroup -ErrorAction SilentlyContinue
        Write-Ok 'Firewall rule closed again'
        if ($LogFile) { try { Stop-Transcript | Out-Null } catch { } }
    }
    exit 0
}

# Remove
$ours = @(Get-NetFirewallRule -Group $FwGroup -ErrorAction SilentlyContinue)
foreach ($r in $ours) { $r | Remove-NetFirewallRule; Write-Ok "Removed '$($r.DisplayName)'" }
if ($ours.Count -eq 0) { Write-Ok 'No suite firewall rules to remove.' }
$st = Read-JsonFile $StateFile
if ($st -and (Get-Prop $st 'FirewallRule')) { $st.Remove('FirewallRule'); Write-JsonFile $StateFile $st }
$state = Read-JsonFile $StateFile
$changed = @(Get-Prop $state 'NetworksMadePrivate' @())
if ($changed.Count -gt 0) {
    $left = @()
    foreach ($name in $changed) {
        $prof = @(Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { [string]$_.Name -eq $name })
        if ($prof.Count -eq 0) {
            $left += $name
            Write-Note "Network '$name' is not connected now, so it is still Private. Connect to it and run -Action Remove again, or set it to Public in Settings > Network & internet."
            continue
        }
        foreach ($pp in $prof) {
            if ([string]$pp.NetworkCategory -eq 'Private') { Set-NetConnectionProfile -InterfaceIndex $pp.InterfaceIndex -NetworkCategory Public }
        }
        Write-Ok "Network '$name' is back to Public, as it was before"
    }
    if ($left.Count -gt 0) { $state.NetworksMadePrivate = $left } else { $state.Remove('NetworksMadePrivate') }
    Write-JsonFile $StateFile $state
}
# Any other inbound rule for this folder's llama-server.exe (Windows' own prompt makes these) exists only because
# of the suite, so it goes too.
$fw = Get-LanFirewallState $Port
foreach ($r in (@($fw.Block) + @($fw.Allow | Where-Object { $_ -is [Microsoft.Management.Infrastructure.CimInstance] }))) {
    $r | Remove-NetFirewallRule; Write-Ok "Removed rule '$($r.DisplayName)' (llama-server)"
}
exit 0
