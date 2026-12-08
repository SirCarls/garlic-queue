# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  Optional, small, auditable helper for the "LLM Cool" power plan.

  Apply   : remembers your current plan in state.json (install folder), creates "LLM Cool" (a copy of Balanced)
            with "Maximum processor state" = 99% (this disables Turbo Boost on Intel CPUs), activates it.
  Restore : re-activates exactly the plan you had before.
  Remove  : Restore, then deletes "LLM Cool" (only the plan this script created, matched by GUID AND name).
  Status  : shows what is active and what is recorded.

  It only uses powercfg.exe. It never touches GPU drivers, clocks, BIOS, services or the registry directly.
  If Windows refuses (some machines need admin to create plans), nothing else breaks: start-llm.ps1 keeps
  running without it, and you can use the battery slider ("Better battery") instead.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\power-plan.ps1 -Action Apply -MaxCpuPercent 80
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Apply', 'Restore', 'Remove', 'Status')][string]$Action,
    [ValidateRange(50, 100)][int]$MaxCpuPercent = 99,
    [switch]$DryRun
)

. (Join-Path $PSScriptRoot 'common.ps1')
$powercfg = Join-Path $env:SystemRoot 'System32\powercfg.exe'

function Invoke-Powercfg([string[]]$PcArgs) {
    if ($DryRun) { Write-Host "  [dry-run] powercfg $($PcArgs -join ' ')"; return [pscustomobject]@{ ExitCode = 0; Output = @() } }
    $r = Invoke-Native -Exe $powercfg -Arguments $PcArgs
    if ($r.ExitCode -ne 0) { throw "powercfg $($PcArgs -join ' ') failed: $($r.Output -join ' ')" }
    return $r
}
function Get-ActiveScheme {
    $r = Invoke-Native -Exe $powercfg -Arguments @('/getactivescheme')
    if (($r.Output -join ' ') -match $GuidPattern) { return $Matches[0].ToLower() }
    throw 'Could not read the active power scheme.'
}
function Test-SchemeExists([string]$Guid) {
    if (-not $Guid) { return $false }
    $r = Invoke-Native -Exe $powercfg -Arguments @('/list')
    return [bool](($r.Output -join "`n") -match [regex]::Escape($Guid))
}
function Get-SchemeName([string]$Guid) {
    $r = Invoke-Native -Exe $powercfg -Arguments @('/list')
    $line = $r.Output | Where-Object { $_ -match [regex]::Escape($Guid) } | Select-Object -First 1
    if ($line -and $line -match '\((.+?)\)') { return $Matches[1] }
    return ''
}
function Get-State { $s = Read-JsonFile $StateFile; if ($s) { return $s } else { return @{} } }
function Save-State($s) { if (-not $DryRun) { New-Item -ItemType Directory -Force -Path $LlmRoot | Out-Null; Write-JsonFile $StateFile $s } }

$state  = Get-State
$active = Get-ActiveScheme
$llm    = [string](Get-Prop $state 'LlmSchemeGuid' '')
$orig   = [string](Get-Prop $state 'OriginalSchemeGuid' '')

switch ($Action) {
    'Status' {
        Write-Host "Active plan : $active ($(Get-SchemeName $active))"
        Write-Host "Recorded original : $(if ($orig) { $orig } else { '(none)' })"
        Write-Host "LLM Cool plan     : $(if ($llm) { $llm } else { '(not created)' })"
        exit 0
    }

    'Apply' {
        # Never record LLM Cool itself as "original" (e.g. after a crash or closed window).
        if ($active -ne $llm) { $orig = $active; $state.OriginalSchemeGuid = $orig }
        elseif (-not $orig) { $orig = $BalancedGuid; $state.OriginalSchemeGuid = $orig }
        Save-State $state
        Write-Ok "Original plan recorded: $orig"

        if (-not ($llm -and (Test-SchemeExists $llm) -and (Get-SchemeName $llm) -eq $LlmPlanName)) {
            $src = if (Test-SchemeExists $BalancedGuid) { $BalancedGuid } else { $active }
            $r = Invoke-Powercfg @('/duplicatescheme', $src)
            if ($DryRun) { $llm = '<new-guid>' }
            elseif (($r.Output -join ' ') -match $GuidPattern) { $llm = $Matches[0].ToLower() }
            else { throw 'Could not parse the GUID of the duplicated plan.' }
            $state.LlmSchemeGuid = $llm      # recorded at once: this GUID was created here, so it is safe to delete later
            Save-State $state
            try {
                Invoke-Powercfg @('/changename', $llm, $LlmPlanName, 'Temporary low-heat plan created by the local LLM suite (power-plan.ps1)') | Out-Null
            } catch {
                # Roll back: never leave an unnamed copy of Balanced behind.
                if (-not $DryRun) { Invoke-Native -Exe $powercfg -Arguments @('/delete', $llm) | Out-Null }
                $state.Remove('LlmSchemeGuid'); Save-State $state
                throw
            }
            Write-Ok "Created '$LlmPlanName' ($llm)"
        }
        # 99% max processor state disables Turbo Boost but keeps the base clock; lower values cap harder.
        Invoke-Powercfg @('/setacvalueindex', $llm, 'SUB_PROCESSOR', 'PROCTHROTTLEMAX', "$MaxCpuPercent") | Out-Null
        Invoke-Powercfg @('/setdcvalueindex', $llm, 'SUB_PROCESSOR', 'PROCTHROTTLEMAX', "$MaxCpuPercent") | Out-Null
        Invoke-Powercfg @('/setactive', $llm) | Out-Null
        $state.AppliedUtc = (Get-Date).ToUniversalTime().ToString('o')
        Save-State $state
        Write-Ok "'$LlmPlanName' active (max CPU $MaxCpuPercent%)"
        exit 0
    }

    { $_ -in 'Restore', 'Remove' } {
        if ($orig -and (Test-SchemeExists $orig)) { $target = $orig }
        elseif ($llm -and $active -eq $llm)        { $target = $BalancedGuid }  # original lost: fall back to Balanced
        else                                       { $target = $active }        # nothing was applied: change nothing
        if ($active -ne $target) {
            Invoke-Powercfg @('/setactive', $target) | Out-Null
            Write-Ok "Restored power plan $target ($(Get-SchemeName $target))"
        } else { Write-Ok 'Original power plan already active' }

        if ($Action -eq 'Remove' -and $llm -and (Test-SchemeExists $llm)) {
            # Only the GUID this script created is ever deleted; never the active plan or Windows' Balanced plan.
            if ($llm -ne $target -and $llm -ne $BalancedGuid) {
                Invoke-Powercfg @('/delete', $llm) | Out-Null
                Write-Ok "Deleted '$LlmPlanName' ($llm)"
            } else { Write-Note "Plan $llm is active or built in; left untouched." }
            $state.Remove('LlmSchemeGuid')
        } elseif ($Action -eq 'Remove') { $state.Remove('LlmSchemeGuid') }
        $state.Remove('OriginalSchemeGuid'); $state.Remove('AppliedUtc')
        Save-State $state
        exit 0
    }
}
