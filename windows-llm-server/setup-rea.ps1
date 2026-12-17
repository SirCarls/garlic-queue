# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  OPTIONAL. Installs REA (Reverse Engineer Anything, the rea-agents MCP server) into the suite folder, so Cline
  can use REA's reverse-engineering tools together with the local model. Everything goes into .\rea\:
    rea\node\         portable Node.js 24 (REA needs ^24.22.1); no installer, no PATH change
    rea\rea-agents\   REA 7.0.0, unpacked from the npm tarball (all dependencies are bundled; no npm, no scripts)
    rea\ghidra\       only with -WithGhidra: Ghidra 12.1.2 (REA's Windows disassembler backend)
    rea\jdk\          only with -WithGhidra: Temurin JDK 21 (Ghidra needs it)
    rea\cache\        REA's cache (via XDG_CACHE_HOME, so nothing lands in your user profile)
    rea\cline-mcp-rea.json   the entry to paste into Cline's MCP settings (this script never edits Cline's files)

  Every download is checked before use: REA against the SHA-512 pinned below (same as npm's published
  integrity), Ghidra against the SHA-256 in its official release notes, Node.js against nodejs.org's
  SHASUMS256.txt, and the JDK against the checksum Adoptium's API publishes.

.DESCRIPTION
  Tool scope matters for a local model. REA 7.0.0 advertises 274 tools whose descriptions total roughly
  98,000 tokens, which is far more than a local model's context. This script therefore registers REA with
  REA_MCP_TOOL_FAMILIES set to a small profile:
    decomp  : session, direct, enhanced  (81 tools, about 21k tokens)  open binaries, pseudocode, xrefs,
              call graphs, batch decompile. Needs a disassembler backend: on Windows that is Ghidra (-WithGhidra).
    inspect : session, native            (69 tools, about 23k tokens)  file-format inspection (PE/ELF/Mach-O
              headers, imports, sections) without a disassembler.
    full    : every family (about 98k tokens). Only for large cloud models.
  Start the 9B model with  start-llm.ps1 -ForRea  (64K context) so the tools fit with room to work.

  Limits on Windows (from REA's docs): native disassembly through REA on Windows is EXPERIMENTAL, Ghidra-only,
  and covers approved native x86/x86-64 PE programs. Xbox 360 / PS3 PowerPC binaries are not covered there;
  analyze those with REA on Linux.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\setup-rea.ps1 -DryRun
  powershell -ExecutionPolicy Bypass -File .\setup-rea.ps1 -WithGhidra
#>
[CmdletBinding()]
param(
    [switch]$WithGhidra,
    [ValidateSet('auto', 'decomp', 'inspect', 'full')][string]$ToolProfile = 'auto',
    [ValidateRange(1, 8)][int]$GhidraMaxMemGB = 3,
    [switch]$DryRun
)

. (Join-Path $PSScriptRoot 'common.ps1')
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# ------------------------------------------------------------------ pinned versions
$ReaVersion = '7.0.0'
$ReaUrl     = "https://registry.npmjs.org/rea-agents/-/rea-agents-$ReaVersion.tgz"
$ReaSize    = 49411442
$ReaSha512  = '688431e84546f7895817407a091f4b658d12bbeadf85e9258c8804742ac0bc1fd8c0878bf617896200c35ef2a7ff65c86ee82034b02ce75d89996980a1d18c9e'
$NodeMin    = [version]'24.22.1'                    # REA 7.0.0 engines: ^22.23.4 || ^24.22.1 || >=26.12.1
$GhidraTag    = 'Ghidra_12.1.2_build'               # the version REA's Windows guide uses
$GhidraSha256 = 'b62e81a0390618466c019c60d8c2f796ced2509c4c1aea4a37644a77272cf99d'   # from the official release notes
$GhidraRx     = '^ghidra_12\.1\.2_PUBLIC_\d{8}\.zip$'

$ReaDir    = Join-Path $LlmRoot 'rea'
$NodeDir   = Join-Path $ReaDir 'node'
$ReaPkgDir = Join-Path $ReaDir 'rea-agents'
$GhidraDir = Join-Path $ReaDir 'ghidra'
$JdkDir    = Join-Path $ReaDir 'jdk'
$CacheDir  = Join-Path $ReaDir 'cache'
$DlDir     = Join-Path $ReaDir 'downloads'
$Snippet   = Join-Path $ReaDir 'cline-mcp-rea.json'

$Families = @{
    decomp  = 'session,direct,enhanced'
    inspect = 'session,native'
    full    = ''
}

# ------------------------------------------------------------------ preflight
Write-Step 'Preflight'
if (-not [Environment]::Is64BitOperatingSystem) { throw 'A 64-bit Windows is required.' }
foreach ($t in @($CurlExe, $TarExe)) { if (-not (Test-Path -LiteralPath $t)) { throw "$t not found (ships with Windows 10 1803+)." } }
if ((Test-Path -LiteralPath $ReaDir) -and -not (Test-Path -LiteralPath (Join-Path $ReaDir '.rea-suite'))) {
    $msg = "$ReaDir exists but was not made by this script. Setup will not touch it."
    if ($DryRun) { Write-Bad $msg } else { throw $msg }
}
$hasGhidra = $WithGhidra -or (Test-Path -LiteralPath (Join-Path $ReaDir 'ghidra.ok'))
if ($ToolProfile -eq 'auto') { $ToolProfile = $(if ($hasGhidra) { 'decomp' } else { 'inspect' }) }
Write-Ok "Install folder: $ReaDir"
Write-Ok ("Tool profile: {0} ({1})" -f $ToolProfile, $(if ($Families[$ToolProfile]) { $Families[$ToolProfile] } else { 'all families' }))
if ($ToolProfile -eq 'decomp' -and -not $hasGhidra) {
    Write-Note 'The decomp profile needs a disassembler backend. Add -WithGhidra, or REA will report that no provider is available.'
}

# ------------------------------------------------------------------ resolve downloads
Write-Step 'Resolving downloads'
$jobs = @()

# Node.js: newest v24 at or above the minimum, verified against SHASUMS256.txt from nodejs.org.
$nodeIndex = Invoke-RestMethod -Uri 'https://nodejs.org/dist/index.json' -UseBasicParsing
$node = $nodeIndex | Where-Object {
    $_.version -match '^v24\.\d+\.\d+$' -and ([version]$_.version.TrimStart('v')) -ge $NodeMin -and (@($_.files) -contains 'win-x64-zip')
} | Sort-Object { [version]$_.version.TrimStart('v') } -Descending | Select-Object -First 1
if (-not $node) { throw "No Node.js v24 release >= $NodeMin with a win-x64 zip was found on nodejs.org." }
$nodeVer  = [string]$node.version
$nodeZip  = "node-$nodeVer-win-x64.zip"
$sums     = (Invoke-WebRequest -Uri "https://nodejs.org/dist/$nodeVer/SHASUMS256.txt" -UseBasicParsing).Content
if ($sums -is [byte[]]) { $sums = [Text.Encoding]::ASCII.GetString($sums) }
$sumLine  = ($sums -split "`n" | Where-Object { $_ -match ('\s' + [regex]::Escape($nodeZip) + '\s*$') } | Select-Object -First 1)
if ($sumLine -notmatch '^([0-9a-f]{64})\s') { throw "No SHA-256 for $nodeZip in SHASUMS256.txt." }
$jobs += @{ Name = $nodeZip; Url = "https://nodejs.org/dist/$nodeVer/$nodeZip"; Sha = $Matches[1]; Size = 0; Alg = 'SHA256' }
Write-Ok "Node.js $nodeVer"

$jobs += @{ Name = "rea-agents-$ReaVersion.tgz"; Url = $ReaUrl; Sha = $ReaSha512; Size = $ReaSize; Alg = 'SHA512' }
Write-Ok "REA $ReaVersion (pinned SHA-512)"

if ($WithGhidra) {
    $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/NationalSecurityAgency/ghidra/releases/tags/$GhidraTag" `
        -UseBasicParsing -Headers @{ 'Accept' = 'application/vnd.github+json'; 'User-Agent' = 'local-llm-suite' }
    $asset = @($rel.assets | Where-Object { $_.name -match $GhidraRx })
    if ($asset.Count -ne 1) { throw "Expected one Ghidra zip in $GhidraTag, found $($asset.Count)." }
    $asset = $asset[0]
    $gUrl = [string]$asset.browser_download_url
    if (-not $gUrl.StartsWith('https://github.com/NationalSecurityAgency/ghidra/releases/download/')) { throw "Unexpected Ghidra URL: $gUrl" }
    $digest = [string](Get-Prop $asset 'digest' '')
    if ($digest -match '^sha256:([0-9a-f]{64})$' -and $Matches[1] -ne $GhidraSha256) {
        throw 'GitHub digest for the Ghidra zip differs from the SHA-256 in the release notes. Aborting.'
    }
    $jobs += @{ Name = [string]$asset.name; Url = $gUrl; Sha = $GhidraSha256; Size = [long]$asset.size; Alg = 'SHA256' }
    Write-Ok "Ghidra $GhidraTag ($($asset.name))"

    $jdk = @(Invoke-RestMethod -UseBasicParsing -Uri 'https://api.adoptium.net/v3/assets/latest/21/hotspot?architecture=x64&image_type=jdk&os=windows&vendor=eclipse')
    $pkg = $null
    foreach ($e in $jdk) { $p = Get-Prop (Get-Prop $e 'binary') 'package'; if ($p -and ([string]$p.name).EndsWith('.zip')) { $pkg = $p; break } }
    if (-not $pkg) { throw 'Adoptium returned no JDK 21 zip for Windows x64.' }
    $jUrl = [string]$pkg.link
    if (-not $jUrl.StartsWith('https://github.com/adoptium/temurin21-binaries/releases/download/')) { throw "Unexpected JDK URL: $jUrl" }
    if ([string]$pkg.checksum -notmatch '^[0-9a-f]{64}$') { throw 'Adoptium returned no SHA-256 for the JDK.' }
    $jobs += @{ Name = [string]$pkg.name; Url = $jUrl; Sha = [string]$pkg.checksum; Size = [long]$pkg.size; Alg = 'SHA256' }
    Write-Ok "JDK $($pkg.name)"
}

$need = [long]0; foreach ($j in $jobs) { $need += [math]::Max([long]$j.Size, 60MB) * 3 }   # download + unpacked copy
$free = (Get-PSDrive -Name ($LlmRoot.Substring(0, 1))).Free
Write-Ok ("Needs about {0:N1} GB, drive has {1:N1} GB free" -f ($need / 1GB), ($free / 1GB))
if ($free -lt ($need + 2GB)) { throw 'Not enough free disk space (keeping a 2 GB reserve).' }

if ($DryRun) {
    Write-Step 'DRY RUN: nothing was downloaded or changed.'
    foreach ($j in $jobs) { Write-Host ("  GET {0}`n      expect {1} {2}" -f $j.Url, $j.Alg, $j.Sha) }
    exit 0
}

# ------------------------------------------------------------------ download + unpack
New-Item -ItemType Directory -Force -Path $ReaDir, $DlDir, $CacheDir | Out-Null
Set-Content -LiteralPath (Join-Path $ReaDir '.rea-suite') -Value 'Created by setup-rea.ps1.'
foreach ($j in $jobs) { Get-VerifiedFile -Url $j.Url -Dest (Join-Path $DlDir $j.Name) -Sha256 $j.Sha -Size $j.Size -Algorithm $j.Alg }

function Install-Folder([string]$Archive, [string]$Target, [string]$Marker) {
    # Unpack into a staging folder, find the folder that contains $Marker, then move it into place.
    $stage = Join-Path $ReaDir '_s'     # short name: keeps deep Ghidra paths well under Windows' 260-character limit
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    if ($Archive.EndsWith('.tgz')) {
        New-Item -ItemType Directory -Force -Path $stage | Out-Null
        # Windows' bsdtar refuses absolute paths and '..' entries unless -P is given.
        $r = Invoke-Native -Exe $TarExe -Arguments @('-xzf', $Archive, '-C', $stage)
        if ($r.ExitCode -ne 0) { throw "tar failed: $($r.Output -join ' ')" }
    } else { Expand-ZipSafely $Archive $stage }
    $hit = @(Get-ChildItem -LiteralPath $stage -Recurse -Filter (Split-Path -Leaf $Marker) |
             Where-Object { $_.FullName.EndsWith($Marker, [StringComparison]::OrdinalIgnoreCase) } | Select-Object -First 1)
    if ($hit.Count -ne 1) { throw "$Marker not found inside $(Split-Path -Leaf $Archive)." }
    $root = $hit[0].FullName.Substring(0, $hit[0].FullName.Length - $Marker.Length).TrimEnd('\')
    if (Test-Path -LiteralPath $Target) { Remove-Item -LiteralPath $Target -Recurse -Force }
    Move-Item -LiteralPath $root -Destination $Target
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}

if (@(Get-Process -Name node -ErrorAction SilentlyContinue | Where-Object {
        try { $_.Path -and $_.Path.StartsWith($NodeDir + '\', [StringComparison]::OrdinalIgnoreCase) } catch { $false } }).Count -gt 0) {
    throw 'REA is running (Cline has it open). Close VS Code, then run setup-rea.ps1 again.'
}

Write-Step 'Unpacking'
Install-Folder (Join-Path $DlDir $nodeZip) $NodeDir '\node.exe'
Install-Folder (Join-Path $DlDir "rea-agents-$ReaVersion.tgz") $ReaPkgDir '\scripts\rea.mjs'
$ghidraHome = ''; $javaHome = ''
if ($WithGhidra) {
    $gz = ($jobs | Where-Object { $_.Name -match $GhidraRx } | Select-Object -First 1).Name
    $jz = ($jobs | Where-Object { $_.Name -like 'OpenJDK21U-*' } | Select-Object -First 1).Name
    Write-Host '  unpacking Ghidra (thousands of files; this takes a few minutes) ...'
    Install-Folder (Join-Path $DlDir $gz) $GhidraDir '\support\analyzeHeadless.bat'
    Install-Folder (Join-Path $DlDir $jz) $JdkDir '\bin\java.exe'
    Set-Content -LiteralPath (Join-Path $ReaDir 'ghidra.ok') -Value $GhidraTag
}
if (Test-Path -LiteralPath (Join-Path $ReaDir 'ghidra.ok')) { $ghidraHome = $GhidraDir; $javaHome = $JdkDir }
Remove-Item -LiteralPath $DlDir -Recurse -Force
Write-Ok 'Unpacked'

# ------------------------------------------------------------------ MCP registration (for you to paste)
$nodeExe = Join-Path $NodeDir 'node.exe'
$reaMjs  = Join-Path $ReaPkgDir 'scripts\rea.mjs'
$envMap = [ordered]@{ XDG_CACHE_HOME = $CacheDir }
if ($Families[$ToolProfile]) { $envMap.REA_MCP_TOOL_FAMILIES = $Families[$ToolProfile] }
if ($ghidraHome) {
    $envMap.REA_ANALYSIS_PROVIDER  = 'ghidra'
    $envMap.GHIDRA_INSTALL_DIR     = $ghidraHome
    $envMap.JAVA_HOME              = $javaHome
    $envMap.GHIDRA_HEADLESS_MAXMEM = "$($GhidraMaxMemGB)G"
}
$entry = [ordered]@{ command = $nodeExe; args = @($reaMjs, 'mcp'); env = $envMap; disabled = $false; timeout = 600; autoApprove = @() }
Write-JsonFile $Snippet ([ordered]@{ mcpServers = [ordered]@{ rea = $entry } })
Write-Ok "Wrote $Snippet"

# ------------------------------------------------------------------ read-only health check
Write-Step 'REA doctor (read-only)'
$saved = @{}
foreach ($k in $envMap.Keys) { $saved[$k] = [Environment]::GetEnvironmentVariable($k, 'Process'); [Environment]::SetEnvironmentVariable($k, $envMap[$k], 'Process') }
try {
    $dargs = @($reaMjs, 'doctor', '--json')
    if ($ghidraHome) { $dargs = @($reaMjs, 'doctor', '--provider', 'ghidra', '--json') }
    # stdout only (the JSON report); stderr progress text is discarded.
    $oldEap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $docOut = @(& $nodeExe @dargs 2>$null) } finally { $ErrorActionPreference = $oldEap }
    New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
    $docFile = Join-Path $LogsDir 'rea-doctor.json'
    Set-Content -LiteralPath $docFile -Value ($docOut -join "`n")
    $healthy = $null
    try { $healthy = Get-Prop (($docOut -join "`n") | ConvertFrom-Json) 'healthy' } catch { }
    if ($healthy -eq $true) { Write-Ok 'REA doctor: healthy' }
    else { Write-Note "REA doctor did not report healthy; details in $docFile" }
} finally {
    foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k], 'Process') }
}

# ------------------------------------------------------------------ record + next steps
$manifest = Read-JsonFile $ManifestFile
if (-not $manifest) { $manifest = @{} }
$manifest.Rea = @{ Version = $ReaVersion; Node = $nodeVer; Profile = $ToolProfile; Ghidra = [bool]$ghidraHome; Snippet = $Snippet }
Write-JsonFile $ManifestFile $manifest

Write-Step 'Done. To use REA from Cline:'
Write-Host '  1. In VS Code: Cline panel > MCP Servers > Configure > "Configure MCP Servers".'
Write-Host "  2. Copy the `"rea`" entry from $Snippet into the `"mcpServers`" section there"
Write-Host '     (add a comma after the server before it, if there is one). Save; REA should show a green dot.'
Write-Host '  3. Start the model with room for the tools:  start-llm.ps1 -ForRea'
Write-Host '  Keep Cline''s approval prompts on. Analyze only software you are allowed to analyze.'
