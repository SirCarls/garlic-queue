# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  What ROTATE-KEY.bat runs. Replaces secrets\api.key with a new random 256-bit key, so any old copy stops working
  (use it if the key was ever pasted or shown anywhere). Never prints the key.
  The running AI keeps the old key until it is restarted: restart START.bat afterwards, then copy the new key
  to the other PC.
#>
[CmdletBinding()]
param([switch]$NoExplorer)
. (Join-Path $PSScriptRoot 'common.ps1')

if (-not (Test-Path -LiteralPath $MarkerFile)) { Write-Bad 'Run SETUP.bat first.'; exit 1 }
$sid = Get-CurrentUserSid
$icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
function Invoke-Icacls([string[]]$IcArgs) {
    $r = Invoke-Native -Exe $icacls -Arguments $IcArgs
    if ($r.ExitCode -ne 0) { throw "icacls failed: $($r.Output -join ' ')" }
}
New-Item -ItemType Directory -Force -Path $SecretsDir | Out-Null
Invoke-Icacls @($SecretsDir, '/inheritance:r', '/grant:r', "*${sid}:(OI)(CI)F")
if (Test-Path -LiteralPath $KeyFile) { Invoke-Icacls @($KeyFile, '/grant:r', "*${sid}:F") }
$bytes = New-Object byte[] 32
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
$hex = -join ($bytes | ForEach-Object { $_.ToString('x2') })
[IO.File]::WriteAllText($KeyFile, $hex, (New-Object Text.ASCIIEncoding))
[Array]::Clear($bytes, 0, $bytes.Length); $hex = $null
Invoke-Icacls @($KeyFile, '/inheritance:r', '/grant:r', "*${sid}:R")
Write-Ok 'New key written to secrets\api.key (readable only by you). The old key works until the AI is restarted.'

if ((Get-Prop (Read-JsonFile $StateFile) 'KeyEnvVar' '') -ne '') {
    & (Join-Path $PSScriptRoot 'garlic-key.ps1') -Action Set
}
if (@(Get-OwnServerProcesses).Count -gt 0) { Write-Note 'The AI is running: close its window and start START.bat again so it uses the new key.' }
Write-Host 'Copy the new api.key to the other PC (USB stick) and keep it private there, replacing the old copy.'
if (-not $NoExplorer) { Start-Process explorer.exe -ArgumentList ('/select,"' + $KeyFile + '"') }
exit 0
