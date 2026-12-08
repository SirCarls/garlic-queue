# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  OPTIONAL. Makes the local server's API key available to garlic-queue (and to Cline when Cline starts
  garlic-queue as an MCP tool) through a user environment variable named C_LLM_API_KEY.

  You only need this for the MCP setup. For garlic-queue in a terminal, a per-session variable is enough
  and changes nothing permanently:
      $env:C_LLM_API_KEY = (Get-Content .\secrets\api.key -Raw).Trim()      (from the install folder)

  Set    : creates the user variable C_LLM_API_KEY. Refuses if a variable with that name already exists and
           was not created by this script, so nothing of yours is overwritten.
  Clear  : removes it again, but only if this script created it.
  Status : says whether it is set, without showing the key.

  Trade-off: like the key file, a user environment variable can be read by programs running as you.
  Only programs started AFTER "Set" see it, so restart VS Code afterwards.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\garlic-key.ps1 -Action Set   (from the folder with the scripts)
  then in garlic-queue's settings.toml:  api_key_env = "C_LLM_API_KEY"
#>
[CmdletBinding()]
param([Parameter(Mandatory)][ValidateSet('Set', 'Clear', 'Status')][string]$Action)

. (Join-Path $PSScriptRoot 'common.ps1')
$VarName = 'C_LLM_API_KEY'

$state   = Read-JsonFile $StateFile
if (-not $state) { $state = @{} }
$ours    = ((Get-Prop $state 'KeyEnvVar' '') -eq $VarName)
$current = [Environment]::GetEnvironmentVariable($VarName, 'User')

switch ($Action) {
    'Status' {
        if (-not $current) { Write-Host "  $VarName : not set" -ForegroundColor Cyan }
        elseif ($ours) {
            $match = ($current -eq (Read-ApiKey))
            Write-Host ("  $VarName : SET by this suite ({0})" -f $(if ($match) { 'matches api.key' } else { 'OUT OF DATE: run -Action Set again' })) -ForegroundColor Green
        } else { Write-Host "  $VarName : set, but not by this suite (left alone)" -ForegroundColor Yellow }
        exit 0
    }
    'Set' {
        if ($current -and -not $ours) {
            Write-Bad "A user variable named $VarName already exists and was not created by this suite. Leaving it untouched."
            exit 1
        }
        $key = Read-ApiKey
        $state.KeyEnvVar = $VarName
        New-Item -ItemType Directory -Force -Path $LlmRoot | Out-Null
        Write-JsonFile $StateFile $state            # record ownership first, so Clear/uninstall can always undo it
        [Environment]::SetEnvironmentVariable($VarName, $key, 'User')
        $key = $null
        Write-Ok "$VarName is set for your user account. Restart VS Code / terminals so they see it."
        Write-Host '  garlic-queue settings.toml:  api_key_env = "C_LLM_API_KEY"'
        Write-Host "  Undo any time:  powershell -ExecutionPolicy Bypass -File `"$PSScriptRoot\garlic-key.ps1`" -Action Clear"
        exit 0
    }
    'Clear' {
        if (-not $ours) {
            if ($current) { Write-Note "$VarName was not created by this suite; leaving it untouched." }
            else { Write-Ok "$VarName is not set; nothing to clear." }
            exit 0
        }
        if ($current) { [Environment]::SetEnvironmentVariable($VarName, $null, 'User') }
        $state.Remove('KeyEnvVar')
        Write-JsonFile $StateFile $state
        Write-Ok "$VarName removed. Restart VS Code / terminals to drop it from running programs."
        exit 0
    }
}
