# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  Full reversal: stops the local LLM, restores your original power plan, deletes the "LLM Cool" plan,
  removes the C_LLM_API_KEY variable (only if garlic-key.ps1 created it), then deletes what setup.ps1
  created in this folder.

  Safety rails:
  * Runs only in a folder that has the .llm-suite marker written by setup.ps1.
  * Deletes only the fixed set of names the suite creates (prism, models it downloaded, secrets, logs,
    downloads, its json files and its own scripts). Anything else in the folder is left alone, and the
    folder itself is removed only if nothing else is left in it.
  * Asks you to type DELETE unless -Force is given.
  * Outside this folder the suite only ever creates three things, all undone here: the "LLM Cool" power plan,
    (only if you ran garlic-key.ps1 -Action Set) the C_LLM_API_KEY user variable, and (only if you ran
    lan-access.ps1 -Action Allow) one firewall rule in group "local-llm-suite" plus, with -SetPrivate,
    the Private setting on your network, which goes back to Public.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -DryRun
  powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -KeepModels
#>
[CmdletBinding()]
param([switch]$KeepModels, [switch]$Force, [switch]$DryRun)

. (Join-Path $PSScriptRoot 'common.ps1')

$full = $LlmRoot
$reaMarker = Join-Path $LlmRoot 'rea\.rea-suite'
if (-not (Test-Path -LiteralPath $MarkerFile) -and -not (Test-Path -LiteralPath $reaMarker)) {
    throw "Refusing: neither setup.ps1 nor setup-rea.ps1 ran in this folder (no marker file). Nothing to uninstall."
}
if (([IO.Path]::GetPathRoot($full)).TrimEnd('\') -eq $full -or $full -eq [IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\')) {
    throw "Refusing to operate on $full."
}
$item = Get-Item -LiteralPath $full -Force
if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Refusing: $full is a junction/symlink." }

$scripts = @('setup.ps1', 'setup-rea.ps1', 'lan-access.ps1', 'easy-setup.ps1', 'SETUP.bat', 'START.bat', 'UNINSTALL.bat', 'ADD-FAST-MODEL.bat', 'START-FAST-MODEL.bat', 'BENCH.bat', 'bench.ps1', 'rotate-key.ps1', 'ROTATE-KEY.bat', 'power-plan.ps1', 'start-llm.ps1', 'verify.ps1', 'uninstall.ps1', 'status.ps1',
             'garlic-key.ps1', 'common.ps1', 'README-local-llm.md')
$known   = @('prism', 'prism.staging', 'secrets', 'downloads', 'logs', 'rea', 'bench-questions.json', 'best-profile.txt',
             'state.json', 'calibration.json', 'manifest.json',
             'state.json.tmp', 'calibration.json.tmp', 'manifest.json.tmp')

# lan-access.ps1 is the only thing that makes firewall rules, and removing them needs admin. Check before
# anything is deleted, so the script that removes them is still here.
$fwRules = @()
try { $fwRules = @(Get-NetFirewallRule -Group $FwGroup -ErrorAction SilentlyContinue) } catch { }
$netsChanged = @(Get-Prop (Read-JsonFile $StateFile) 'NetworksMadePrivate' @())
$fwRecorded = [bool](Get-Prop (Read-JsonFile $StateFile) 'FirewallRule')
$lanUndo = ($fwRules.Count -gt 0 -or $netsChanged.Count -gt 0 -or $fwRecorded)
if ($lanUndo -and -not (Test-IsElevated) -and -not $DryRun) {
    throw "LAN access is still set up (firewall rule or Wi-Fi switched to Private). In an ADMIN PowerShell here run: powershell -ExecutionPolicy Bypass -File .\lan-access.ps1 -Action Remove -RemoveBlockRules   then run uninstall again."
}

Write-Step "Plan for $full"
Write-Host '  1. Stop the local LLM (llama-server from this folder only)'
Write-Host '  2. Restore your original power plan and delete "LLM Cool"'
Write-Host '     Remove the C_LLM_API_KEY user variable, only if garlic-key.ps1 created it'
Write-Host '  3. Delete only what the suite created here (including REA in .\rea and these scripts); anything else stays'
Write-Host '     If you pasted the REA entry into Cline''s MCP settings, remove it there yourself.'
if ($KeepModels) { Write-Host "     Keeping $ModelsDir" }
if ($DryRun) { Write-Step 'DRY RUN: nothing changed.'; exit 0 }

if (-not $Force) {
    $answer = Read-Host 'Type DELETE to continue'
    if ($answer -cne 'DELETE') { Write-Note 'Cancelled.'; exit 1 }
}

Write-Step 'Stopping the local LLM'
foreach ($p in @(Get-OwnServerProcesses)) { Stop-Process -Id $p.Id -Force; Write-Ok "Stopped PID $($p.Id)" }
$reaNode = Join-Path $full 'rea\node\'
$reaProcs = @(Get-Process -Name node -ErrorAction SilentlyContinue | Where-Object {
    try { $_.Path -and $_.Path.StartsWith($reaNode, [StringComparison]::OrdinalIgnoreCase) } catch { $false } })
if ($reaProcs.Count -gt 0) { throw 'REA is running (Cline has it open). Close VS Code first, then run uninstall again.' }

# These two run before any file is deleted, because they need the scripts and state.json.
Write-Step 'Power plan'
try { & (Join-Path $PSScriptRoot 'power-plan.ps1') -Action Remove }
catch { Write-Note "Power plan step failed: $($_.Exception.Message). Check Control Panel > Power Options." }

if ($lanUndo) {
    Write-Step 'LAN access (firewall rule, network category)'
    try { & (Join-Path $PSScriptRoot 'lan-access.ps1') -Action Remove -RemoveBlockRules }
    catch { Write-Note "Could not remove it: $($_.Exception.Message). Run lan-access.ps1 -Action Remove as admin." }
}

Write-Step 'Environment variable'
try { & (Join-Path $PSScriptRoot 'garlic-key.ps1') -Action Clear }
catch { Write-Note "Could not clear C_LLM_API_KEY: $($_.Exception.Message). Remove it in Settings > Environment Variables if it exists." }

Write-Step 'Deleting files'
Set-Location -LiteralPath $env:USERPROFILE   # do not hold the folder open
if (-not $KeepModels) {
    # Only the model files setup.ps1 downloads (and their partial downloads); other GGUFs you added stay.
    $ourModels = @()
    foreach ($c in $ModelCatalog.Values) {
        $ourModels += $c.File, "$($c.File).partial"
        if ($c.MtpFile) { $ourModels += $c.MtpFile, "$($c.MtpFile).partial" }
    }
    if (Test-Path -LiteralPath $ModelsDir) {
        Get-ChildItem -LiteralPath $ModelsDir -Force | Where-Object { $ourModels -contains $_.Name } |
            ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force; Write-Ok "Deleted models\$($_.Name)" }
        if (@(Get-ChildItem -LiteralPath $ModelsDir -Force).Count -eq 0) { Remove-Item -LiteralPath $ModelsDir -Force }
    }
}
foreach ($name in $known) {
    $p = Join-Path $full $name
    if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Recurse -Force; Write-Ok "Deleted $name" }
}
# Scripts are deleted only if they carry the suite's signature line, so a same-named file of yours is kept.
foreach ($name in $scripts) {
    $p = Join-Path $full $name
    if ((Test-Path -LiteralPath $p) -and ((Get-Content -LiteralPath $p -TotalCount 2) -join ' ') -match 'local-llm-suite') {
        Remove-Item -LiteralPath $p -Force; Write-Ok "Deleted $name"
    }
}
$left = @(Get-ChildItem -LiteralPath $full -Force | Where-Object { $_.Name -ne '.llm-suite' })
if ($left.Count -eq 0) {
    Remove-Item -LiteralPath $full -Recurse -Force
    Write-Ok "Deleted the now-empty folder $full"
} else {
    Write-Note ("Kept $full because it still holds things the suite did not create: " + (($left | ForEach-Object { $_.Name }) -join ', '))
    # Keep the marker when models were kept, so a later setup.ps1 can reuse them.
    if (-not $KeepModels) { Remove-Item -LiteralPath $MarkerFile -Force -ErrorAction SilentlyContinue }
}
Write-Ok 'Uninstall complete. Your power plan is restored and nothing of the suite is left behind.'
