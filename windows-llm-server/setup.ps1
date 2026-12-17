# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  Installs the portable PrismML llama.cpp (CUDA 12.4) build and the Bonsai model(s) into THIS folder
  (the one setup.ps1 is in). Everything stays inside it.
  No installers, registry edits, PATH changes, services, Defender exclusions or firewall rules.

.DESCRIPTION
  1. Creates prism, models, secrets, downloads and logs folders next to the scripts.
  2. Resolves the PrismML release on GitHub, picks ONLY the win-cuda-12.4-x64 build + its cudart zip
     (CUDA 13.x builds drop Pascal), and takes their SHA-256 from GitHub's published asset digests.
  3. Resolves each model's SHA-256 from the Hugging Face API and cross-checks it against the hash
     pinned in common.ps1. Any disagreement aborts.
  4. Downloads with curl.exe over HTTPS only (TLS 1.2+), verifies size + SHA-256 BEFORE extracting
     or running anything, and deletes the file on mismatch.
  5. Extracts with a path-traversal check, then generates a 32-byte API key readable only by you.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\setup.ps1 -DryRun
  powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Profile Fast9B -IncludeMTP
  powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Profile Both -ReleaseTag prism-b12232-f702476
#>
[CmdletBinding()]
param(
    [ValidateSet('Fast9B', 'Deep27B', 'Std4B', 'Std9B', 'Std9B4', 'Std9BQ6', 'Std9BQ8', 'Both')][string]$Profile = 'Fast9B',
    [string]$ModelDir = '',
    [ValidateSet('Auto', 'Cuda', 'Vulkan', 'Cpu')][string]$Backend = 'Auto',
    [switch]$IncludeMTP,
    # 'latest' or an exact tag such as prism-b12232-f702476. Pinning a tag is recommended once it works.
    [ValidatePattern('^(pinned|latest|(prism-)?b\d+(-[0-9a-f]{6,40})?)$')][string]$ReleaseTag = 'pinned',
    # Only needed if GitHub publishes no digest for an asset. Take these from the official release page.
    [ValidatePattern('^([0-9a-fA-F]{64})?$')][string]$BinarySha256 = '',
    [ValidatePattern('^([0-9a-fA-F]{64})?$')][string]$CudartSha256 = '',
    # Use only if PrismML deliberately re-uploaded a model and you have checked the new hash yourself.
    [switch]$AcceptUpstreamChange,
    [switch]$ForceBinaries,
    [switch]$RegenerateKey,
    [switch]$DryRun
)

. (Join-Path $PSScriptRoot 'common.ps1')
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

if ($ModelDir) {
    $cleanMdir = $ModelDir.Trim().Trim('"')
    if (-not [string]::IsNullOrWhiteSpace($cleanMdir)) {
        if (-not $DryRun) {
            New-Item -ItemType Directory -Force -Path $cleanMdir | Out-Null
            Set-Content -LiteralPath $ModelDirFile -Value $cleanMdir -Encoding UTF8
        }
        $ModelsDir = $cleanMdir
    }
}

$gpuAny = Get-AnyGpuInfo
if ($Backend -eq 'Auto') {
    if ($gpuAny.Backend -eq 'cuda') { $Backend = 'Cuda' }
    elseif ($gpuAny.Backend -eq 'vulkan') { $Backend = 'Vulkan' }
    else { $Backend = 'Cpu' }
}
$UseUpstreamLlama = ($Backend -ne 'Cuda')
if (-not $UseUpstreamLlama -and $gpuAny.Backend -ne 'cuda') {
    Write-Note 'No NVIDIA GPU detected; switching automatically to Vulkan/CPU backend.'
    $Backend = if ($gpuAny.Backend -eq 'vulkan') { 'Vulkan' } else { 'Cpu' }
    $UseUpstreamLlama = $true
}

$GitHubApi   = if ($UseUpstreamLlama) { 'https://api.github.com/repos/ggml-org/llama.cpp/releases' } else { 'https://api.github.com/repos/PrismML-Eng/llama.cpp/releases' }
$GitHubDlPfx = if ($UseUpstreamLlama) { 'https://github.com/ggml-org/llama.cpp/releases/download/' } else { 'https://github.com/PrismML-Eng/llama.cpp/releases/download/' }
$gi = if (-not $UseUpstreamLlama) { Get-GpuInfo } else { $null }
$UseCuda13 = ($gi -and $gi.ComputeCap -ge 10)
if ($UseUpstreamLlama) {
    $LlamaAssetRx  = if ($Backend -eq 'Vulkan') { '^llama-b\d+-bin-win-vulkan-x64\.zip$' } else { '^llama-b\d+-bin-win-(cpu-)?avx2-x64\.zip$' }
    $CudartAssetRx = ''
} elseif ($UseCuda13) {
    $LlamaAssetRx  = '^llama-prism-b\d+-[0-9a-f]+-bin-win-cuda-13\.\d+-x64\.zip$'
    $CudartAssetRx = '^cudart-llama-bin-win-cuda-13\.\d+-x64\.zip$'
} else {
    $LlamaAssetRx  = '^llama-prism-b\d+-[0-9a-f]+-bin-win-cuda-12\.4-x64\.zip$'
    $CudartAssetRx = '^cudart-llama-bin-win-cuda-12\.4-x64\.zip$'
}

# ------------------------------------------------------------------ preflight
Write-Step 'Preflight checks'
if (-not [Environment]::Is64BitOperatingSystem) { throw 'A 64-bit Windows is required.' }
if (Test-IsElevated) {
    Write-Note 'You are running elevated. Setup does not need admin; a normal PowerShell window is preferred.'
}
if (-not (Test-Path -LiteralPath $CurlExe)) { throw "curl.exe not found at $CurlExe (ships with Windows 10 1803+)." }
$ramInfo = Get-SystemRamInfo
Write-Ok ("System RAM: {0} MiB total ({1} MiB free)" -f $ramInfo.TotalMiB, $ramInfo.FreeMiB)
if (-not $UseUpstreamLlama) {
    $null = Get-NvidiaSmiPath
    $g = Get-GpuStats
    if ($g) { Write-Ok ("GPU visible: {0} MiB total, {1} MiB used, {2} C" -f $g.TotalMiB, $g.UsedMiB, $g.TempC) }
    $gi0 = Get-GpuInfo
    if ($gi0) {
        Write-Ok ("GPU: {0}, compute {1}, driver {2}" -f $gi0.Name, $gi0.ComputeCap, $gi0.Driver)
        if ($gi0.ComputeCap -ge 10 -and $gi0.Driver -gt 0 -and $gi0.Driver -lt 580) {
            throw "This RTX 50-series card needs NVIDIA driver 580 or newer for the CUDA 13 build (you have $($gi0.Driver)). Update it from nvidia.com/drivers, restart, then run setup again."
        }
    }
} else {
    Write-Ok ("Compute device: {0} ({1}; backend: $Backend) - shared RAM & thermal protection enabled" -f $gpuAny.Name, $gpuAny.GpuType)
    if ($Profile -notin @('Std4B', 'Fast9B') -and $ramInfo.TotalMiB -le 16384) {
        Write-Note "Integrated/CPU mode with <=16 GB RAM: Std4B is strongly recommended for smooth memory headroom."
    }
}

if (@(Get-OwnServerProcesses).Count -gt 0) { throw 'The local LLM is ON. Stop it (Ctrl+C in its window) before running setup.' }
Write-Ok "Install folder: $LlmRoot"
if ($LlmRoot -match '\\OneDrive') {
    Write-Note 'This folder is inside OneDrive. That is fine while sync/backup is OFF for it. If OneDrive backup is ever turned on here, it would upload the models (GBs) and secrets\api.key; start-llm.ps1 also refuses to run if a file becomes online-only.'
}
if (([IO.Path]::GetPathRoot($LlmRoot)).TrimEnd('\') -eq $LlmRoot -or $LlmRoot -eq [IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\')) {
    throw "Refusing to install directly into $LlmRoot. Put the scripts in their own folder first."
}

$profiles = @(if ($Profile -eq 'Both') { 'Fast9B', 'Deep27B' } else { $Profile })

# ------------------------------------------------------------------ resolve binaries
Write-Step "Resolving release ($ReleaseTag, $Backend) on GitHub"
if ($UseUpstreamLlama -and $ReleaseTag -eq 'pinned') { $ReleaseTag = 'latest' }
elseif ($ReleaseTag -eq 'pinned') { $ReleaseTag = $PinnedReleaseTag }
$relUrl = if ($ReleaseTag -eq 'latest') { "$GitHubApi/latest" } else { "$GitHubApi/tags/$ReleaseTag" }
$rel = Invoke-RestMethod -Uri $relUrl -UseBasicParsing -Headers @{
    'Accept' = 'application/vnd.github+json'; 'User-Agent' = 'c-llm-setup' }
$tag = [string]$rel.tag_name
if ($tag -notmatch '^(prism-)?b\d+') { throw "Unexpected release tag '$tag'." }
if ((Get-Prop $rel 'prerelease' $false) -eq $true) { Write-Note "$tag is marked pre-release." }

function Resolve-Asset([string]$Rx, [string]$Override, [string]$Label) {
    $a = @($rel.assets | Where-Object { $_.name -match $Rx } | Sort-Object { [version](($_.name -replace '^.*cuda-(\d+\.\d+)-.*$', '$1')) })
    if ($a.Count -lt 1) { throw "No $Label asset matching $Rx in $tag." }
    $a = $a[$a.Count - 1]   # newest CUDA minor version if several
    if ($a.name -match 'cuda-13' -and -not $UseCuda13) { throw 'Refusing a CUDA 13 build: it drops Pascal (sm_61).' }
    $url = [string]$a.browser_download_url
    if (-not $url.StartsWith($GitHubDlPfx)) { throw "Unexpected download host for $($a.name): $url" }
    $digest = [string](Get-Prop $a 'digest' '')
    $sha = ''
    if ($digest -match '^sha256:([0-9a-fA-F]{64})$') { $sha = $Matches[1].ToLower() }
    if ($tag -eq $PinnedReleaseTag -and $PinnedAssets.ContainsKey([string]$a.name)) {
        $pin = $PinnedAssets[[string]$a.name]
        if ($sha -and $sha -ne $pin) { throw "$($a.name): GitHub's digest no longer matches the pinned SHA-256. Aborting." }
        $sha = $pin
    }
    if ($Override) {
        if ($sha -and $sha -ne $Override.ToLower()) { throw "$Label hash you supplied does not match GitHub's digest. Aborting." }
        $sha = $Override.ToLower()
    }
    if (-not $sha) {
        throw ("GitHub publishes no SHA-256 digest for $($a.name). Copy the official SHA-256 from the " +
               "release page and re-run with -" + $(if ($Label -eq 'llama') { 'BinarySha256' } else { 'CudartSha256' }) + ' <hash>.')
    }
    return @{ Name = [string]$a.name; Url = $url; Size = [long]$a.size; Sha256 = $sha }
}
$llamaAsset  = Resolve-Asset $LlamaAssetRx  $BinarySha256 'llama'
$cudartAsset = if ($CudartAssetRx) { Resolve-Asset $CudartAssetRx $CudartSha256 'cudart' } else { $null }
Write-Ok ("Release $tag -> " + $llamaAsset.Name + $(if ($cudartAsset) { " + $($cudartAsset.Name)" } else { " ($Backend)" }))

$manifest = Read-JsonFile $ManifestFile
if (-not $manifest) { $manifest = @{} }
$installedTag = Get-Prop (Get-Prop $manifest 'Release') 'Tag' ''
$needBinaries = $ForceBinaries -or ($installedTag -ne $tag) -or -not (Test-Path -LiteralPath $ServerExe)

# ------------------------------------------------------------------ resolve models
Write-Step 'Resolving model hashes on Hugging Face'
$modelJobs = @()
foreach ($p in $profiles) {
    $c = $ModelCatalog[$p]
    $tree = Invoke-RestMethod -Uri ("https://huggingface.co/api/models/{0}/tree/main" -f $c.Repo) -UseBasicParsing
    $files = @(@{ File = $c.File; Size = $c.Size; Sha = $c.Sha256 })
    if ($IncludeMTP -and $c.MtpFile) { $files += @{ File = $c.MtpFile; Size = $c.MtpSize; Sha = $c.MtpSha256 } }
    foreach ($f in $files) {
        $entry = @($tree | Where-Object { $_.path -eq $f.File })
        if ($entry.Count -ne 1) { throw "$($f.File) not found in $($c.Repo)." }
        $lfs = Get-Prop $entry[0] 'lfs'
        $liveSha  = ([string](Get-Prop $lfs 'oid' '')).ToLower()
        $liveSize = [long](Get-Prop $lfs 'size' (Get-Prop $entry[0] 'size' 0))
        if ($liveSha -notmatch '^[0-9a-f]{64}$') { throw "Hugging Face returned no SHA-256 for $($f.File)." }
        $sha = $f.Sha; $size = [long]$f.Size
        if ($liveSha -ne $f.Sha -or $liveSize -ne $f.Size) {
            if (-not $AcceptUpstreamChange) {
                throw ("$($f.File) on Hugging Face no longer matches the pinned hash/size.`n" +
                       "  pinned: $($f.Sha) ($($f.Size) bytes)`n  live:   $liveSha ($liveSize bytes)`n" +
                       'Check PrismML''s announcement, then re-run with -AcceptUpstreamChange if the change is intended.')
            }
            Write-Note "$($f.File): using the NEW upstream hash because -AcceptUpstreamChange was given."
            $sha = $liveSha; $size = $liveSize
        }
        $modelJobs += @{ Profile = $p; File = $f.File; Size = $size; Sha256 = $sha
                         Url = ("https://huggingface.co/{0}/resolve/main/{1}" -f $c.Repo, $f.File) }
    }
}
foreach ($m in $modelJobs) { Write-Ok ("{0}  {1:N0} bytes  sha256 {2}" -f $m.File, $m.Size, $m.Sha256) }

# ------------------------------------------------------------------ disk space
$need = [long]0
foreach ($m in $modelJobs) { if (-not (Test-Path -LiteralPath (Join-Path $ModelsDir $m.File))) { $need += $m.Size } }
if ($needBinaries) { $need += 2 * ($llamaAsset.Size + $(if ($cudartAsset) { $cudartAsset.Size } else { 0 })) }
$drvRoot = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($ModelsDir))
$drvName = if ($drvRoot -and $drvRoot -match '^([A-Za-z]):') { $Matches[1] } else { 'C' }
$free = (Get-PSDrive -Name $drvName).Free
Write-Ok ("Needs about {0:N1} GB, ${drvName}: has {1:N1} GB free (models: $ModelsDir)" -f ($need / 1GB), ($free / 1GB))
if ($free -lt ($need + 2GB)) { throw "Not enough free space on ${drvName}: (keeping a 2 GB reserve)." }

# ------------------------------------------------------------------ non-destructive guard
# The suite owns a fixed set of names in this folder, and uninstall.ps1 deletes only those. If any of them
# already exists here and was not made by this suite, stop, so nothing of yours can ever be overwritten or deleted.
if (-not (Test-Path -LiteralPath $MarkerFile)) {
    $reserved = @('prism', 'prism.staging', 'models', 'secrets', 'downloads', 'logs', 'rea',
                  'state.json', 'calibration.json', 'manifest.json')
    $clash = @($reserved | Where-Object { Test-Path -LiteralPath (Join-Path $LlmRoot $_) } |
               Where-Object { -not ($_ -eq 'rea' -and (Test-Path -LiteralPath (Join-Path $LlmRoot 'rea\.rea-suite'))) })
    if ($clash.Count -gt 0) {
        $msg = "This folder already has items the suite would use: " + ($clash -join ', ') +
               ". They were not made by this suite, so setup will not touch them. Put the scripts in an empty folder instead."
        if ($DryRun) { Write-Bad $msg } else { throw $msg }
    }
}

# ------------------------------------------------------------------ dry run stops here
if ($DryRun) {
    Write-Step 'DRY RUN: nothing was downloaded, created or changed.'
    if ($needBinaries) {
        foreach ($a in (@($llamaAsset, $cudartAsset) | Where-Object { $_ })) { Write-Host ("  GET {0}`n      expect sha256 {1}" -f $a.Url, $a.Sha256) }
    } else { Write-Host "  Binaries $tag already installed; would skip." }
    foreach ($m in $modelJobs) { Write-Host ("  GET {0}`n      expect sha256 {1}" -f $m.Url, $m.Sha256) }
    Write-Host "  Would create $LlmRoot\{prism,models,secrets,downloads,logs} and an ACL-locked $KeyFile"
    exit 0
}

# ------------------------------------------------------------------ folders
Write-Step "Creating $LlmRoot"
foreach ($d in @($LlmRoot, $PrismDir, $ModelsDir, $SecretsDir, $DownloadsDir, $LogsDir)) {
    New-Item -ItemType Directory -Force -Path $d | Out-Null
}
if (-not (Test-Path -LiteralPath $MarkerFile)) {
    Set-Content -LiteralPath $MarkerFile -Value 'Created by setup.ps1. uninstall.ps1 only runs in a folder that has this file.'
}

if ($needBinaries) {
    Write-Step "Downloading $tag ($Backend)"
    $llamaZip = Join-Path $DownloadsDir $llamaAsset.Name
    Get-VerifiedFile $llamaAsset.Url $llamaZip $llamaAsset.Sha256 $llamaAsset.Size

    Write-Step 'Extracting (verified archives only)'
    $stage = Join-Path $LlmRoot 'prism.staging'
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    Expand-ZipSafely $llamaZip (Join-Path $stage 'bin')
    $exe = @(Get-ChildItem -LiteralPath (Join-Path $stage 'bin') -Recurse -Filter 'llama-server.exe')
    if ($exe.Count -ne 1) { throw 'llama-server.exe not found (or found twice) in the release archive.' }
    $binDir = $exe[0].DirectoryName
    if ($cudartAsset) {
        $cudartZip = Join-Path $DownloadsDir $cudartAsset.Name
        Get-VerifiedFile $cudartAsset.Url $cudartZip $cudartAsset.Sha256 $cudartAsset.Size
        Expand-ZipSafely $cudartZip (Join-Path $stage 'cudart')
        Get-ChildItem -LiteralPath (Join-Path $stage 'cudart') -Recurse -Filter '*.dll' |
            ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $binDir -Force }
        foreach ($dll in @('cudart64_12.dll', 'cublas64_12.dll')) {
            if (-not (Test-Path -LiteralPath (Join-Path $binDir $dll))) { Write-Note "$dll not found next to llama-server.exe." }
        }
        Remove-Item -LiteralPath $cudartZip -Force
    }
    if (Test-Path -LiteralPath $PrismDir) { Remove-Item -LiteralPath $PrismDir -Recurse -Force }
    Move-Item -LiteralPath $binDir -Destination $PrismDir
    Remove-Item -LiteralPath $stage -Recurse -Force
    Remove-Item -LiteralPath $llamaZip -Force
    # Binaries changed, so saved calibration is no longer trustworthy.
    if (Test-Path -LiteralPath $CalibFile) { Remove-Item -LiteralPath $CalibFile -Force }
    Write-Ok "Installed to $PrismDir"
} else {
    Write-Ok "PrismML $tag already installed; skipping binaries (use -ForceBinaries to reinstall)."
}

Write-Step 'Downloading model(s)'
foreach ($m in $modelJobs) { Get-VerifiedFile $m.Url (Join-Path $ModelsDir $m.File) $m.Sha256 $m.Size }

# ------------------------------------------------------------------ inspect the binary (only after verification)
Write-Step 'Checking llama-server capabilities'
$ver  = Invoke-Native -Exe $ServerExe -Arguments @('--version')
$help = (Invoke-Native -Exe $ServerExe -Arguments @('--help')).Output -join "`n"
$verLine = ($ver.Output | Where-Object { $_ -match 'version' } | Select-Object -First 1)
Write-Ok "llama-server: $verLine"
$flags = @('--api-key-file', '--no-webui', '--sleep-idle-seconds', '--cache-ram', '--poll',
           '--spec-type', '--chat-template-kwargs', '--jinja', '--alias')
$supported = @($flags | Where-Object { $help -match [regex]::Escape($_) })
foreach ($f in $flags) { if ($supported -notcontains $f) { Write-Note "This build does not list $f; start-llm.ps1 will omit it." } }
if ($supported -notcontains '--api-key-file') {
    throw 'This build lacks --api-key-file. Refusing to continue: the key must never go on the command line.'
}

# ------------------------------------------------------------------ API key
Write-Step 'API key'
$sid = Get-CurrentUserSid
function Invoke-Icacls([string[]]$IcArgs) {
    $r = Invoke-Native -Exe (Join-Path $env:SystemRoot 'System32\icacls.exe') -Arguments $IcArgs
    if ($r.ExitCode -ne 0) { throw "icacls failed: $($r.Output -join ' ')" }
}
# Lock the folder first, so the key file is born with a current-user-only ACL (no window of exposure).
Invoke-Icacls @($SecretsDir, '/inheritance:r', '/grant:r', "*${sid}:(OI)(CI)F")
if ($RegenerateKey -or -not (Test-Path -LiteralPath $KeyFile)) {
    if (Test-Path -LiteralPath $KeyFile) { Invoke-Icacls @($KeyFile, '/grant:r', "*${sid}:F") }
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    $hex = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    [IO.File]::WriteAllText($KeyFile, $hex, (New-Object Text.ASCIIEncoding))
    [Array]::Clear($bytes, 0, $bytes.Length); $hex = $null
    Write-Ok 'Generated a new 256-bit key'
    if ((Get-Prop (Read-JsonFile $StateFile) 'KeyEnvVar' '') -ne '') {
        Write-Note 'C_LLM_API_KEY still holds the OLD key. Run garlic-key.ps1 -Action Set to update it.'
    }
} else { Write-Ok 'Keeping the existing key (use -RegenerateKey for a new one)' }
Invoke-Icacls @($KeyFile, '/inheritance:r', '/grant:r', "*${sid}:R")
Write-Ok "$KeyFile is readable only by $env:USERNAME"

# ------------------------------------------------------------------ manifest
$models = Get-Prop $manifest 'Models' @{}
foreach ($m in $modelJobs) { $models[$m.File] = @{ Profile = $m.Profile; Sha256 = $m.Sha256; Size = $m.Size; Url = $m.Url } }
$manifest = @{
    UpdatedUtc     = (Get-Date).ToUniversalTime().ToString('o')
    Release        = @{ Tag = $tag; Backend = $Backend; LlamaZip = $llamaAsset.Name; LlamaSha256 = $llamaAsset.Sha256
                        CudartZip = $(if ($cudartAsset) { $cudartAsset.Name } else { '' }); CudartSha256 = $(if ($cudartAsset) { $cudartAsset.Sha256 } else { '' }) }
    ServerVersion  = [string]$verLine
    SupportedFlags = $supported
    Models         = $models
}
if (-not $needBinaries) {
    $old = Read-JsonFile $ManifestFile
    if ($old) { $manifest.SupportedFlags = Get-Prop $old 'SupportedFlags' $supported }
}
Write-JsonFile $ManifestFile $manifest

Write-Step 'Done'
Write-Host "Next:  powershell -ExecutionPolicy Bypass -File `"$PSScriptRoot\start-llm.ps1`" -Profile $($profiles[0]) -DryRun"
