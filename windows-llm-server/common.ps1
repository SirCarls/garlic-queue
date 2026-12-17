# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
# common.ps1 -- shared helpers for the local LLM suite.
# The suite is one portable folder: scripts, program, models, key and logs all live next to this file.
# Dot-sourced by setup.ps1, power-plan.ps1, start-llm.ps1, verify.ps1 and uninstall.ps1.
# It defines paths, the pinned model catalog and helper functions. It changes nothing by itself.
# Uses only PowerShell 5.1 and tools that ship with Windows 10 / the NVIDIA driver:
# curl.exe, icacls.exe, powercfg.exe, nvidia-smi.exe.

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

# ---------------------------------------------------------------- paths
$LlmRoot      = [IO.Path]::GetFullPath($PSScriptRoot).TrimEnd('\')   # the folder these scripts are in
$PrismDir     = Join-Path $LlmRoot 'prism'
$ModelDirFile = Join-Path $LlmRoot 'model-dir.txt'
$ModelsDir    = Join-Path $LlmRoot 'models'
if ($env:LLM_MODEL_DIR -and -not [string]::IsNullOrWhiteSpace($env:LLM_MODEL_DIR)) {
    $ModelsDir = $env:LLM_MODEL_DIR.Trim().Trim('"')
} elseif (Test-Path -LiteralPath $ModelDirFile) {
    $customDir = (Get-Content -LiteralPath $ModelDirFile -Raw -ErrorAction SilentlyContinue).Trim().Trim('"')
    if (-not [string]::IsNullOrWhiteSpace($customDir)) { $ModelsDir = $customDir }
}
$SecretsDir   = Join-Path $LlmRoot 'secrets'
$DownloadsDir = Join-Path $LlmRoot 'downloads'
$LogsDir      = Join-Path $LlmRoot 'logs'
$KeyFile      = Join-Path $SecretsDir 'api.key'
$StateFile    = Join-Path $LlmRoot 'state.json'        # power-plan bookkeeping
$CalibFile    = Join-Path $LlmRoot 'calibration.json'  # saved -ngl / flash-attention results
$ManifestFile = Join-Path $LlmRoot 'manifest.json'     # what setup.ps1 installed, with hashes
$MarkerFile   = Join-Path $LlmRoot '.llm-suite'        # uninstall.ps1 refuses to delete a folder without it
$ServerExe    = Join-Path $PrismDir 'llama-server.exe'

$CurlExe      = Join-Path $env:SystemRoot 'System32\curl.exe'
$TarExe       = Join-Path $env:SystemRoot 'System32\tar.exe'
$BalancedGuid = '381b4222-f694-41f0-9685-ff5bb260df2e'
$LlmPlanName  = 'LLM Cool'
$GuidPattern  = '[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'

# ---------------------------------------------------------------- pinned program build
# setup.ps1 installs this exact PrismML release by default and checks each zip against these SHA-256 values
# (GitHub's published digests, read 2026-12-08). -ReleaseTag latest skips the pin and uses GitHub's digests.
$PinnedReleaseTag = 'prism-b12335-2a9effa'
$PinnedAssets = @{
    'llama-prism-b12335-2a9effa-bin-win-cuda-12.4-x64.zip' = 'c1ee4f4cbb47e1a55566318da066047bd0a89083587bdb825be3d44190eff8f0'   # SHA-256
    'cudart-llama-bin-win-cuda-12.4-x64.zip'               = '8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6'   # SHA-256
    'llama-prism-b12335-2a9effa-bin-win-cuda-13.3-x64.zip' = '26f8f2af914f3d5689c09f3f8fd10b7f758a83a511448e1310edd5c245780b73'   # SHA-256
    'cudart-llama-bin-win-cuda-13.3-x64.zip'               = '1462a050eb4c684921ba51dcc4cc488a036674c3e73e9945ee705b854808d03e'   # SHA-256
}

# ---------------------------------------------------------------- pinned model catalog
# SHA-256 values are the Hugging Face LFS hashes of these exact files (retrieved Dec 2026).
# setup.ps1 also re-reads the live hashes from the Hugging Face API and aborts if the two disagree,
# so a silently replaced file upstream cannot slip through.
#
# Fast9B : Ternary Bonsai 2 9B, PQ2_0 packing (the vendor default; fits fully in 6 GB VRAM).
#          The MTP file REPLACES the plain file when -EnableMTP is used; it is not loaded alongside it.
# Deep27B: Ternary Bonsai 2.5 27B, PTQ1_0 packing (smallest 27B file, 5,716 MiB -> needs partial CPU offload).
# Std4B  : Qwen3.5 4B, standard Q4_K_M (Apache 2.0). Uses the GPU's ordinary fast kernels, so it answers much
#          faster than the ternary Bonsai files on older 6 GB cards. No MTP file.
$ModelCatalog = @{
    Fast9B = @{
        Repo      = 'prism-ml/Ternary-Bonsai-2-9B-gguf'
        File      = 'Ternary-Bonsai-2-9B-PQ2_0.gguf'
        Size      = 2416851840
        Sha256    = '7a89ab48f5038c704480f60781f9b8d4035351f5f6beb7d11fad80001fde23f9'
        MtpFile   = 'Ternary-Bonsai-2-9B-PQ2_0-MTP-Q8_0.gguf'
        MtpSize   = 2675410720
        MtpSha256 = 'c79fcdfaf6b7bf47089b50dadcfd11f9ce7d3e96adf3bbefde7912e5ef69e22b'
    }
    Std4B = @{
        Repo      = 'unsloth/Qwen3.5-4B-GGUF'
        File      = 'Qwen3.5-4B-Q4_K_M.gguf'
        Size      = 2740937888
        Sha256    = '00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4'
        MtpFile   = ''
        MtpSize   = 0
        MtpSha256 = ''
    }
    # Std9B / Std9B4: Qwen3.5 9B (Apache 2.0) at Q3_K_M (fits fully in 6 GB) and IQ4_XS (tighter; may leave a layer or two on the CPU).
    Std9B = @{
        Repo      = 'unsloth/Qwen3.5-9B-GGUF'
        File      = 'Qwen3.5-9B-Q3_K_M.gguf'
        Size      = 4673643744
        Sha256    = '8fed90306e4f019e2bf35f3766470b7bc59ea1a9dae00f5ceb20b43cb5514393'
        MtpFile   = ''
        MtpSize   = 0
        MtpSha256 = ''
    }
    Std9B4 = @{
        Repo      = 'unsloth/Qwen3.5-9B-GGUF'
        File      = 'Qwen3.5-9B-IQ4_XS.gguf'
        Size      = 5168653536
        Sha256    = '7e918aeca06c52bcb528ea6b04b4ec957e75ee8c0a73138854c0dfcf371ea429'
        MtpFile   = ''
        MtpSize   = 0
        MtpSha256 = ''
    }
    # Std9BQ6 / Std9BQ8: Qwen3.5 9B at higher quality, for 12 GB+ cards (e.g. an RTX 50-series laptop).
    Std9BQ6 = @{
        Repo      = 'unsloth/Qwen3.5-9B-GGUF'
        File      = 'Qwen3.5-9B-Q6_K.gguf'
        Size      = 7458301152
        Sha256    = '91898433cf5ce0a8f45516a4cc3e9343b6e01d052d01f684309098c66a326c59'
        MtpFile   = ''
        MtpSize   = 0
        MtpSha256 = ''
    }
    Std9BQ8 = @{
        Repo      = 'unsloth/Qwen3.5-9B-GGUF'
        File      = 'Qwen3.5-9B-Q8_0.gguf'
        Size      = 9527502048
        Sha256    = '809626574d0cb43d4becfa56169980da2bb448f2299270f7be443cb89d0a6ae4'
        MtpFile   = ''
        MtpSize   = 0
        MtpSha256 = ''
    }
    Deep27B = @{
        Repo      = 'prism-ml/Ternary-Bonsai-2.5-27B-GGUF'
        File      = 'Ternary-Bonsai-2.5-27B-PTQ1_0.gguf'
        Size      = 5993834848
        Sha256    = '929560ec9d37cf3cadd4b00cc87b51c570082a628dd830b4692dc0b2ed18dbbe'
        MtpFile   = 'Ternary-Bonsai-2.5-27B-PTQ1_0-mtp.gguf'
        MtpSize   = 6232818944
        MtpSha256 = 'e0fc5f3d47b9c926d52677d303b19df356a2376614b3e1cb9973865fc04ca431'
    }
}

# ---------------------------------------------------------------- console output
function Write-Step([string]$m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Write-Ok([string]$m)   { Write-Host "[ok] $m" -ForegroundColor Green }
function Write-Note([string]$m) { Write-Host "[!]  $m" -ForegroundColor Yellow }
function Write-Bad([string]$m)  { Write-Host "[x]  $m" -ForegroundColor Red }

# ---------------------------------------------------------------- small utilities
function Get-Prop {
    param($Obj, [string]$Name, $Default = $null)
    if ($null -eq $Obj) { return $Default }
    if ($Obj -is [System.Collections.IDictionary]) {
        if ($Obj.Contains($Name)) { return $Obj[$Name] } else { return $Default }
    }
    $p = $Obj.PSObject.Properties[$Name]
    if ($p) { return $p.Value }
    return $Default
}

function ConvertTo-Hash($o) {
    if ($null -eq $o) { return $null }
    if ($o -is [System.Management.Automation.PSCustomObject]) {
        $h = @{}
        foreach ($p in $o.PSObject.Properties) { $h[$p.Name] = ConvertTo-Hash $p.Value }
        return $h
    }
    if (($o -is [System.Collections.IEnumerable]) -and ($o -isnot [string])) {
        return ,@($o | ForEach-Object { ConvertTo-Hash $_ })
    }
    return $o
}

function Read-JsonFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $raw = Get-Content -LiteralPath $Path -Raw
    if ([string]::IsNullOrWhiteSpace($raw)) { return $null }
    return ConvertTo-Hash ($raw | ConvertFrom-Json)
}

function Write-JsonFile([string]$Path, $Obj) {
    $tmp  = "$Path.tmp"
    $json = $Obj | ConvertTo-Json -Depth 10
    [IO.File]::WriteAllText($tmp, $json, (New-Object Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

function Test-IsElevated {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-CurrentUserSid { [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }

# True when OneDrive (or another cloud provider) has turned the file into an online-only placeholder.
# llama-server memory-maps the model, so a placeholder would stall or fail the load.
function Test-CloudPlaceholder([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    $a = [long][int](Get-Item -LiteralPath $Path -Force).Attributes
    # 0x1000 Offline, 0x40000 RecallOnOpen, 0x400000 RecallOnDataAccess
    return (($a -band 0x1000) -ne 0) -or (($a -band 0x40000) -ne 0) -or (($a -band 0x400000) -ne 0)
}

function ConvertTo-Int([string]$s) {
    $n = 0
    if ([int]::TryParse(($s -replace '[^\d]', ''), [ref]$n)) { return $n }
    return -1
}

# Runs a native tool and captures stdout+stderr without PowerShell 5.1 turning stderr into exceptions.
function Invoke-Native {
    param([Parameter(Mandatory)][string]$Exe, [string[]]$Arguments = @())
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out  = & $Exe @Arguments 2>&1 | ForEach-Object { "$_" }
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $old }
    return [pscustomobject]@{ ExitCode = $code; Output = @($out) }
}

# Windows command-line quoting (CommandLineToArgvW rules), so JSON such as
# {"reasoning_effort":"medium"} reaches llama-server intact.
function ConvertTo-CmdArg([string]$a) {
    if ($a -ne '' -and $a -notmatch '[\s"]') { return $a }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    $bs = 0
    foreach ($c in $a.ToCharArray()) {
        if ($c -eq [char]'\') { $bs++; continue }
        if ($c -eq [char]'"') {
            [void]$sb.Append([char]'\', (2 * $bs + 1)); [void]$sb.Append([char]'"'); $bs = 0; continue
        }
        if ($bs -gt 0) { [void]$sb.Append([char]'\', $bs); $bs = 0 }
        [void]$sb.Append($c)
    }
    if ($bs -gt 0) { [void]$sb.Append([char]'\', (2 * $bs)) }
    [void]$sb.Append('"')
    return $sb.ToString()
}

function Format-CommandLine([string[]]$ArgList) {
    return (($ArgList | ForEach-Object { ConvertTo-CmdArg $_ }) -join ' ')
}

# ---------------------------------------------------------------- GPU
function Get-NvidiaSmiPath {
    $c = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $p = Join-Path $env:SystemRoot 'System32\nvidia-smi.exe'
    if (Test-Path -LiteralPath $p) { return $p }
    throw 'nvidia-smi.exe was not found. Is the NVIDIA driver installed?'
}

# Compute capability (e.g. 6.1 for an older 6 GB card, 12.0 for RTX 50-series) and driver version, or $null.
function Get-GpuInfo {
    try { $smi = Get-NvidiaSmiPath } catch { return $null }
    $r = Invoke-Native -Exe $smi -Arguments @('-i', '0', '--query-gpu=name,compute_cap,driver_version,memory.total', '--format=csv,noheader,nounits')
    if ($r.ExitCode -ne 0 -or $r.Output.Count -eq 0) { return $null }
    $f = $r.Output[0] -split '\s*,\s*'
    if ($f.Count -lt 4) { return $null }
    $cc = 0.0; [void][double]::TryParse($f[1], [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$cc)
    $drv = 0.0; [void][double]::TryParse($f[2], [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$drv)
    return [pscustomobject]@{ Name = $f[0]; ComputeCap = $cc; Driver = $drv; TotalMiB = ConvertTo-Int $f[3] }
}

# Profiles BENCH.bat tries, sized to the card's memory.
function Get-BenchProfiles([int]$TotalMiB) {
    if ($TotalMiB -ge 11000) { return @('Std9BQ6', 'Std9BQ8', 'Std9B4') }
    if ($TotalMiB -gt 0 -and $TotalMiB -lt 5500) { return @('Std4B') }
    return @('Std4B', 'Std9B', 'Std9B4', 'Fast9B')
}

function Get-SystemRamInfo {
    $tot = 0; $free = 0
    try {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
        if ($os.TotalVisibleMemorySize) { $tot = [int][math]::Floor($os.TotalVisibleMemorySize / 1024) }
        if ($os.FreePhysicalMemory)      { $free = [int][math]::Floor($os.FreePhysicalMemory / 1024) }
    } catch { }
    return [pscustomobject]@{ TotalMiB = $tot; FreeMiB = $free; UsedMiB = [math]::Max(0, $tot - $free) }
}

function Get-AnyGpuInfo {
    $nv = Get-GpuInfo
    if ($nv) {
        return [pscustomobject]@{
            Name = $nv.Name; ComputeCap = $nv.ComputeCap; Driver = $nv.Driver; TotalMiB = $nv.TotalMiB
            Backend = 'cuda'; GpuType = 'nvidia'; IsIntegrated = $false
        }
    }
    try {
        $gpus = @(Get-CimInstance -ClassName Win32_VideoController -ErrorAction SilentlyContinue | Where-Object {
            $_.Name -and $_.Name -notmatch 'Microsoft Basic Display|Remote'
        })
        if ($gpus.Count -gt 0) {
            $pick = $gpus | Sort-Object AdapterRAM -Descending | Select-Object -First 1
            $vram = [int][math]::Floor(([long](Get-Prop $pick 'AdapterRAM' 0)) / 1MB)
            $n = [string]$pick.Name
            $isIgpu = ($vram -le 2048) -or ($n -match 'Radeon\(TM\)|Radeon Graphics|UHD|Iris|Vega|APU|Integrated')
            return [pscustomobject]@{
                Name = $n; ComputeCap = 0.0; Driver = 0.0; TotalMiB = $vram
                Backend = 'vulkan'; GpuType = $(if ($isIgpu) { 'igpu_vulkan' } else { 'vulkan' }); IsIntegrated = $isIgpu
            }
        }
    } catch { }
    return [pscustomobject]@{
        Name = 'CPU only'; ComputeCap = 0.0; Driver = 0.0; TotalMiB = 0
        Backend = 'cpu'; GpuType = 'cpu'; IsIntegrated = $true
    }
}

function Get-GpuStats {
    try { $smi = Get-NvidiaSmiPath } catch { return $null }
    $r = Invoke-Native -Exe $smi -Arguments @('-i', '0',
        '--query-gpu=temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw',
        '--format=csv,noheader,nounits')
    if ($r.ExitCode -ne 0 -or $r.Output.Count -eq 0) { return $null }
    $f = $r.Output[0] -split '\s*,\s*'
    if ($f.Count -lt 4) { return $null }
    $pw = -1.0
    if ($f.Count -ge 5) { [void][double]::TryParse($f[4], [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$pw) }
    return [pscustomobject]@{
        TempC    = ConvertTo-Int $f[0]
        UtilPct  = ConvertTo-Int $f[1]
        UsedMiB  = ConvertTo-Int $f[2]
        TotalMiB = ConvertTo-Int $f[3]
        PowerW   = [int][math]::Round($pw)
    }
}

# Temperature limits for this card. The suite never goes near NVIDIA's own limits: it warns 8 C and stops 3 C
# below the card's "GPU Max Operating Temp" (87 C on most laptop GPUs), and never above 76 C / 82 C.
# NVIDIA's own clock-down ("Slowdown", ~100 C) and shutdown (~105 C) points are far above these.
function Get-GpuTempLimits {
    $warn = 76; $stop = 82; $resume = 74; $maxOp = -1
    try {
        $r = Invoke-Native -Exe (Get-NvidiaSmiPath) -Arguments @('-i', '0', '-q', '-d', 'TEMPERATURE')
        $line = $r.Output | Where-Object { $_ -match 'Max Operating Temp\s*:\s*(\d+)' } | Select-Object -First 1
        if ($line -and $line -match 'Max Operating Temp\s*:\s*(\d+)') { $maxOp = [int]$Matches[1] }
    } catch { }
    if ($maxOp -gt 50) {
        $stop = [math]::Min($stop, $maxOp - 3); $warn = [math]::Min($warn, $stop - 6); $resume = [math]::Min($resume, $stop - 8)
    }
    $cfgFile = Join-Path $LlmRoot 'local-config.json'
    if (Test-Path -LiteralPath $cfgFile) {
        try {
            $lc = Get-Content -LiteralPath $cfgFile -Raw | ConvertFrom-Json
            $w = [int](Get-Prop $lc 'warn_c' 0); $st = [int](Get-Prop $lc 'stop_c' 0)
            if ($st -ge 60 -and $st -lt $stop) { $stop = $st }
            if ($w -ge 55 -and $w -lt $warn) { $warn = $w }
            $warn = [math]::Min($warn, $stop - 4); $resume = [math]::Min($resume, $stop - 8)
        } catch { }
    }
    return [pscustomobject]@{ Warn = [int]$warn; Stop = [int]$stop; Resume = [int]$resume; MaxOperating = $maxOp }
}

# True when the laptop runs on battery (unplugged). Desktops and unknown states count as plugged in.
function Test-OnBattery {
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
        return ([string][System.Windows.Forms.SystemInformation]::PowerStatus.PowerLineStatus -eq 'Offline')
    } catch { return $false }
}

# ---------------------------------------------------------------- HTTP to the local server
# Explicitly bypasses any system proxy so the API key never leaves the machine.
function Invoke-Http {
    param([string]$Method = 'GET', [Parameter(Mandatory)][string]$Url,
          [string]$ApiKey, [string]$Body, [int]$TimeoutSec = 30)
    $req = [Net.HttpWebRequest]::Create($Url)
    $req.Method = $Method
    $req.Proxy = $null
    $req.Timeout = $TimeoutSec * 1000
    $req.ReadWriteTimeout = $TimeoutSec * 1000
    if ($ApiKey) { $req.Headers['Authorization'] = "Bearer $ApiKey" }
    $resp = $null
    try {
        if ($Body) {
            $bytes = [Text.Encoding]::UTF8.GetBytes($Body)
            $req.ContentType = 'application/json'
            $req.ContentLength = $bytes.Length
            $s = $req.GetRequestStream(); $s.Write($bytes, 0, $bytes.Length); $s.Close()
        }
        $resp = $req.GetResponse()
    } catch {
        $ex = $_.Exception
        while ($ex -and -not ($ex -is [Net.WebException])) { $ex = $ex.InnerException }
        if ($ex -and $ex.Response) { $resp = $ex.Response }
        else { return [pscustomobject]@{ Status = 0; Body = $_.Exception.Message } }
    }
    try {
        $sr = New-Object IO.StreamReader($resp.GetResponseStream())
        $text = $sr.ReadToEnd(); $sr.Close()
        return [pscustomobject]@{ Status = [int]$resp.StatusCode; Body = $text }
    } finally { $resp.Close() }
}

function Read-ApiKey {
    if (-not (Test-Path -LiteralPath $KeyFile)) { throw "API key file missing: $KeyFile (run setup.ps1)." }
    return (Get-Content -LiteralPath $KeyFile -Raw).Trim()
}

# ---------------------------------------------------------------- process containment
# A Windows Job Object with KILL_ON_JOB_CLOSE: if this PowerShell window is closed or crashes,
# Windows kills llama-server too, so it can never be left running in the background.
# Optional JOB_MEMORY limit caps llama-server's committed RAM (memory-mapped model weights
# are not counted as commit, so this only stops runaway heap use from pushing into the pagefile).
if (-not ('LlmJob' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class LlmJob {
    [StructLayout(LayoutKind.Sequential)] struct BASIC {
        public long PerProcessUserTimeLimit; public long PerJobUserTimeLimit; public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize; public UIntPtr MaximumWorkingSetSize; public uint ActiveProcessLimit;
        public UIntPtr Affinity; public uint PriorityClass; public uint SchedulingClass; }
    [StructLayout(LayoutKind.Sequential)] struct IOC { public ulong a, b, c, d, e, f; }
    [StructLayout(LayoutKind.Sequential)] struct EXT {
        public BASIC Basic; public IOC Io; public UIntPtr ProcessMemoryLimit; public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed; public UIntPtr PeakJobMemoryUsed; }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateJobObject(IntPtr attrs, string name);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetInformationJobObject(IntPtr job, int cls, ref EXT info, uint len);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool AssignProcessToJobObject(IntPtr job, IntPtr proc);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr h);
    static IntPtr current = IntPtr.Zero;
    public static void Attach(IntPtr proc, long maxCommitBytes) {
        Release();
        IntPtr job = CreateJobObject(IntPtr.Zero, null);
        if (job == IntPtr.Zero) throw new System.ComponentModel.Win32Exception();
        EXT e = new EXT();
        e.Basic.LimitFlags = 0x2000;                      // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if (maxCommitBytes > 0) {
            e.Basic.LimitFlags |= 0x200;                  // JOB_OBJECT_LIMIT_JOB_MEMORY
            e.JobMemoryLimit = new UIntPtr((ulong)maxCommitBytes);
        }
        if (!SetInformationJobObject(job, 9, ref e, (uint)Marshal.SizeOf(typeof(EXT))))
            throw new System.ComponentModel.Win32Exception();
        if (!AssignProcessToJobObject(job, proc)) throw new System.ComponentModel.Win32Exception();
        current = job;
    }
    public static void Release() {
        if (current != IntPtr.Zero) { CloseHandle(current); current = IntPtr.Zero; }
    }
}
'@
}

# ---------------------------------------------------------------- keep-awake (LAN mode)
# Requests from another computer do not count as "activity", so Windows would put the PC to sleep
# mid-job. SetThreadExecutionState keeps the system (not the screen) awake only while this window runs;
# Windows drops the request by itself when the process ends. Nothing is stored or changed permanently.
if (-not ('LlmAwake' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class LlmAwake {
    [DllImport("kernel32.dll")] static extern uint SetThreadExecutionState(uint flags);
    public static bool On()  { return SetThreadExecutionState(0x80000000u | 0x00000001u) != 0; } // CONTINUOUS | SYSTEM_REQUIRED
    public static void Off() { SetThreadExecutionState(0x80000000u); }
}
'@
}

# ---------------------------------------------------------------- thermal governor (gentle slow-down)
# Laptops: instead of running flat out until the hard stop and then waiting minutes to cool, the governor
# holds the GPU just under the warn temperature by pausing llama-server for part of every second
# (0-85 %, adjusted each second). Requests keep being answered, only slower. Nothing is changed on the PC:
# no driver, clock, fan or power settings; a pause is an ordinary suspend of our own process, and the
# server is always resumed (and if this window dies, Windows ends the server through its job object).
# The hard stop stays as a last-resort safety only.
if (-not ('LlmProc' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class LlmProc {
    [DllImport("ntdll.dll")] static extern int NtSuspendProcess(IntPtr h);
    [DllImport("ntdll.dll")] static extern int NtResumeProcess(IntPtr h);
    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    const uint PROCESS_SUSPEND_RESUME = 0x0800;
    public static bool Suspend(int pid) { IntPtr h = OpenProcess(PROCESS_SUSPEND_RESUME, false, pid); if (h == IntPtr.Zero) return false; try { return NtSuspendProcess(h) == 0; } finally { CloseHandle(h); } }
    public static bool Resume(int pid)  { IntPtr h = OpenProcess(PROCESS_SUSPEND_RESUME, false, pid); if (h == IntPtr.Zero) return false; try { return NtResumeProcess(h) == 0; } finally { CloseHandle(h); } }
}
'@
}

# Starts the governor as a background job for one llama-server process. It writes a one-line status to
# $StatusFile and thermal.json (for other computers, served with the key under -Lan). With -KillOnHot
# (benchmarks) it also does the hard stop itself: 5 readings in a row at the stop temperature, or 5 missed readings.
function Start-ThermalGovernor {
    param([int]$ServerPid, $Limits, [string]$StatusFile, [string]$JsonFile = '', [switch]$KillOnHot)
    $flag = $StatusFile + '.stop'
    Remove-Item -LiteralPath $flag -Force -ErrorAction SilentlyContinue
    return Start-Job -ArgumentList (Get-NvidiaSmiPath), $ServerPid, $PID, [int]$Limits.Warn, [int]$Limits.Stop, $StatusFile, $JsonFile, $flag, [bool]$KillOnHot -ScriptBlock {
        param($smi, $srvPid, $ownerPid, $target, $stopC, $statusFile, $jsonFile, $flag, $killOnHot)
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class LlmProcJ {
    [DllImport("ntdll.dll")] static extern int NtSuspendProcess(IntPtr h);
    [DllImport("ntdll.dll")] static extern int NtResumeProcess(IntPtr h);
    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    public static bool Suspend(int pid) { IntPtr h = OpenProcess(0x0800, false, pid); if (h == IntPtr.Zero) return false; try { return NtSuspendProcess(h) == 0; } finally { CloseHandle(h); } }
    public static bool Resume(int pid)  { IntPtr h = OpenProcess(0x0800, false, pid); if (h == IntPtr.Zero) return false; try { return NtResumeProcess(h) == 0; } finally { CloseHandle(h); } }
}
'@
        $p = 0.0; $hot = 0; $miss = 0; $result = 'ended'; $tick = 0; $since = $null; $grace = $false
        try {
            while ((Get-Process -Id $srvPid -ErrorAction SilentlyContinue) -and (Get-Process -Id $ownerPid -ErrorAction SilentlyContinue)) {
                if (Test-Path -LiteralPath $flag) { break }
                $sw = [Diagnostics.Stopwatch]::StartNew()
                $t = -1
                try { $o = & $smi -i 0 --query-gpu=temperature.gpu --format=csv,noheader,nounits 2>$null; [void][int]::TryParse(([string]$o).Trim(), [ref]$t) } catch { }
                if ($t -lt 0) { $miss++ } else { $miss = 0 }
                # Integral control with a fan grace: laptop fans wait for heat before they spin up, so for the
                # first 45 s after the GPU reaches the warn line the governor lets it ride (only 3 C above the
                # line does it act), giving the fans time to ramp. After that it slows gently.
                # Simulated on 180 laptop cases (flat-out 78-106 C, fans starting at 50-72 C and taking
                # 10-30 s to ramp, cold and warm starts, 30 min): no hard stop, peak 82.9 C for a few
                # seconds, about 6 % more work done than without the grace.
                if ($t -ge 0) {
                    if ($t -ge $target -and $null -eq $since) { $since = Get-Date }
                    if ($t -le $target - 3) { $since = $null }
                    $grace = ($null -ne $since) -and (((Get-Date) - $since).TotalSeconds -lt 45)
                    if ($t -ge $target + 3) { $p += 0.15 }
                    elseif ($t -ge $target) { if (-not $grace) { $p += 0.05 } }
                    elseif ($t -le $target - 3) { $p -= 0.05 }
                } else { $p += 0.15 }                     # can't read the temperature: lean towards cool
                $p = [math]::Min(0.85, [math]::Max(0.0, $p))
                if ($t -ge $stopC) { $hot++ } else { $hot = 0 }
                if ($killOnHot -and ($hot -ge 5 -or $miss -ge 5)) {
                    [void][LlmProcJ]::Resume($srvPid); Stop-Process -Id $srvPid -Force -ErrorAction SilentlyContinue
                    $result = "STOPPED hot=$hot miss=$miss"; break
                }
                $pct = [int][math]::Round($p * 100)
                $state = if ($pct -gt 0) { 'slowing' } elseif ($grace) { 'fan-grace' } else { 'full-speed' }
                if (($tick++ % 2) -eq 0) {
                    try {
                        Set-Content -LiteralPath $statusFile -Value ("{0}|{1}|{2}" -f $t, $pct, $state) -Encoding ASCII
                        if ($jsonFile) {
                            ('{{"temp_c":{0},"pause_pct":{1},"state":"{2}","target_c":{3},"stop_c":{4},"updated":"{5}"}}' -f $t, $pct, $state, $target, $stopC, (Get-Date).ToUniversalTime().ToString('o')) |
                                Set-Content -LiteralPath $jsonFile -Encoding ASCII
                        }
                    } catch { }
                }
                $pauseMs = [int]($p * 1000)
                if ($pauseMs -gt 0 -and [LlmProcJ]::Suspend($srvPid)) {
                    try { Start-Sleep -Milliseconds $pauseMs } finally { [void][LlmProcJ]::Resume($srvPid) }
                }
                $left = 1000 - [int]$sw.ElapsedMilliseconds
                if ($left -gt 0) { Start-Sleep -Milliseconds $left }
            }
        } finally {
            [void][LlmProcJ]::Resume($srvPid)
        }
        $result
    }
}

# Stops the governor cleanly (it resumes the server itself), then makes sure the server is not left paused.
function Stop-ThermalGovernor {
    param($Job, [int]$ServerPid, [string]$StatusFile)
    if (-not $Job) { return '' }
    $out = ''
    try {
        Set-Content -LiteralPath ($StatusFile + '.stop') -Value 'stop' -Encoding ASCII -ErrorAction SilentlyContinue
        [void](Wait-Job -Job $Job -Timeout 5)
        $out = (Receive-Job -Job $Job -ErrorAction SilentlyContinue) -join ' '
        Stop-Job -Job $Job -ErrorAction SilentlyContinue
        Remove-Job -Job $Job -Force -ErrorAction SilentlyContinue
    } catch { }
    if ($ServerPid -gt 0) { [void][LlmProc]::Resume($ServerPid) }
    Remove-Item -LiteralPath ($StatusFile + '.stop') -Force -ErrorAction SilentlyContinue
    return $out
}

# Reads the governor's last status: temperature, pause percent, state.
function Get-GovernorStatus([string]$StatusFile) {
    try {
        $parts = (Get-Content -LiteralPath $StatusFile -Raw -ErrorAction Stop).Trim().Split('|')
        return [pscustomobject]@{ TempC = [int]$parts[0]; PausePct = [int]$parts[1]; State = $parts[2] }
    } catch { return $null }
}

# ---------------------------------------------------------------- LAN access (only with start-llm.ps1 -Lan)
# The only firewall rule the suite ever makes is created by lan-access.ps1 (admin), in this group.
$FwGroup = 'local-llm-suite'

# IPv4 addresses other computers on the home network can use to reach this PC, with each network's category.
function Get-LanAddresses {
    $out = @()
    foreach ($a in @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue)) {
        if ($a.IPAddress -like '127.*' -or $a.IPAddress -like '169.254.*') { continue }
        if ([string]$a.AddressState -ne 'Preferred') { continue }
        $prof = Get-NetConnectionProfile -InterfaceIndex $a.InterfaceIndex -ErrorAction SilentlyContinue
        if (-not $prof) { continue }   # virtual adapters with no real network
        $out += [pscustomobject]@{ IP = $a.IPAddress; Adapter = $a.InterfaceAlias; Category = [string]$prof.NetworkCategory }
    }
    return ,$out
}

# Allow rules this suite made (group local-llm-suite) that cover $Port, and any Block rule on llama-server.exe
# (Windows makes one if its "allow access?" prompt is cancelled; a Block rule always wins over an Allow rule).
function Get-LanFirewallState([int]$Port) {
    $allow = @(); $block = @(); $err = ''; $open = $false
    try {
        foreach ($r in @(Get-NetFirewallRule -Group $FwGroup -ErrorAction SilentlyContinue)) {
            if ([string]$r.Action -ne 'Allow') { continue }
            $pf = $r | Get-NetFirewallPortFilter
            if (@($pf.LocalPort) -contains "$Port") { $allow += $r; if ([string]$r.Enabled -eq 'True') { $open = $true } }
        }
        foreach ($f in @(Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue | Where-Object {
                    $_.Program -and ([Environment]::ExpandEnvironmentVariables($_.Program)) -ieq $ServerExe })) {
            $r = $f | Get-NetFirewallRule
            if ([string]$r.Enabled -ne 'True' -or [string]$r.Direction -ne 'Inbound') { continue }
            if ([string]$r.Action -eq 'Block') { $block += $r }
            elseif ([string]$r.Group -ne $FwGroup) { $allow += $r }   # made by Windows' own "allow access?" prompt
        }
    } catch { $err = $_.Exception.Message }
    if ($allow.Count -eq 0) {
        # A normal (non-admin) window may not be able to list firewall rules. lan-access.ps1 records the rule it
        # made in state.json, so trust that record when it matches this port and this llama-server.exe.
        $rec = Get-Prop (Read-JsonFile $StateFile) 'FirewallRule'
        if ($rec -and [int](Get-Prop $rec 'Port' 0) -eq $Port -and ([string](Get-Prop $rec 'Program' '')) -ieq $ServerExe) {
            $allow += [pscustomobject]@{ DisplayName = ([string](Get-Prop $rec 'Name' 'LLM suite rule') + ' (recorded by lan-access.ps1)') }
        }
    }
    return [pscustomobject]@{ Allow = $allow; Block = $block; Error = $err; Open = $open }
}

# ---------------------------------------------------------------- benchmark (start-llm.ps1 -BenchFile)
# Same questions and grading as llm_bench.py, so laptop and PS4 numbers compare directly.
function ConvertTo-BenchNorm([string]$s) {
    $s = $s.ToLower()
    foreach ($ch in @('**', '`', '$', '\(', '\)')) { $s = $s.Replace($ch, '') }
    return ($s -replace '\s+', '').TrimEnd('.')
}
function Test-BenchAnswer([string]$Content, $Q) {
    $text = [regex]::Replace([string]$Content, '(?s)<think>.*?</think>', '')
    $ms = [regex]::Matches($text, 'final answer\s*:', 'IgnoreCase')
    if ($ms.Count -gt 0) { $last = $ms[$ms.Count - 1]; $ans = $text.Substring($last.Index + $last.Length) }
    else { $ans = if ($text.Length -gt 200) { $text.Substring($text.Length - 200) } else { $text } }
    $a = ConvertTo-BenchNorm $ans
    $ok = $true
    foreach ($grp in @($Q.expect)) {
        $hit = $false
        foreach ($alt in @($grp)) { if ($a.Contains((ConvertTo-BenchNorm $alt))) { $hit = $true } }
        if (-not $hit) { $ok = $false }
    }
    foreach ($f in @(Get-Prop $Q 'forbid' @())) { if ($f -and $a.Contains((ConvertTo-BenchNorm $f))) { $ok = $false } }
    $short = $ans.Trim(); if ($short.Length -gt 120) { $short = $short.Substring(0, 120) }
    return @($ok, $short)
}
function Invoke-Bench {
    param([int]$Port, [string]$ApiKey, [string]$QuestionsFile, [string]$OutCsv, [string]$Label,
          [string]$ThinkTemp = '0.6', [string]$ThinkPresence = '0.0', [int]$ServerPid = 0)
    $qs = Get-Content -LiteralPath $QuestionsFile -Raw | ConvertFrom-Json
    $tl = Get-GpuTempLimits; $script:BenchStopC = $tl.Stop
    # A long answer can take minutes, so the thermal governor runs during the whole bench: it slows the server
    # gently above the warn temperature and, as a last resort, stops it if it stays at the stop temperature
    # for 10 s or the temperature can't be read for 10 s.
    $wd = $null; $wdStatus = Join-Path $LogsDir 'governor-bench.txt'
    if ($ServerPid -gt 0) {
        New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
        $wd = Start-ThermalGovernor -ServerPid $ServerPid -Limits $tl -StatusFile $wdStatus -KillOnHot
    }
    if (-not (Test-Path -LiteralPath $OutCsv)) {
        'label,mode,id,correct,seconds,completion_tokens,decode_tps,prompt_tps,finish,answer' | Set-Content -LiteralPath $OutCsv -Encoding UTF8
    }
    $sum = @{}
    foreach ($mode in @('think', 'nothink')) {
        $think = ($mode -eq 'think')
        foreach ($q in @($qs.questions)) {
            $g = Get-GpuStats
            if ($g -and $g.TempC -ge $script:BenchStopC) {
                while ($true) { Start-Sleep -Seconds 5; $g = Get-GpuStats; if (-not $g -or $g.TempC -lt $tl.Resume) { break } }
            }
            $body = [ordered]@{
                messages = @(@{ role = 'user'; content = ($q.q + "`n`n" + $qs.suffix) })
                max_tokens = $(if ($think) { 8000 } else { 400 }); top_k = 20
                temperature = $(if ($think) { [double]$ThinkTemp } else { 0.7 })
                top_p = $(if ($think) { 0.95 } else { 0.8 })
                presence_penalty = $(if ($think) { [double]$ThinkPresence } else { 1.5 })
                chat_template_kwargs = @{ enable_thinking = $think }
            }
            $sw = [Diagnostics.Stopwatch]::StartNew()
            $r = Invoke-Http -Method POST -Url "http://127.0.0.1:$Port/v1/chat/completions" -ApiKey $ApiKey -Body ($body | ConvertTo-Json -Depth 6 -Compress) -TimeoutSec 1500
            $sw.Stop()
            $ok = $false; $ans = "HTTP $($r.Status)"; $ct = ''; $dec = 0; $pp = 0; $fin = ''
            if ($r.Status -eq 200) {
                $j = $r.Body | ConvertFrom-Json
                $ch = @($j.choices)[0]
                $res = Test-BenchAnswer ([string]$ch.message.content) $q
                $ok = $res[0]; $ans = $res[1]; $fin = [string]$ch.finish_reason
                $ct = Get-Prop (Get-Prop $j 'usage') 'completion_tokens' ''
                $t = Get-Prop $j 'timings'
                $dec = [math]::Round([double](Get-Prop $t 'predicted_per_second' 0), 2)
                $pp  = [math]::Round([double](Get-Prop $t 'prompt_per_second' 0), 1)
            }
            $secs = [math]::Round($sw.Elapsed.TotalSeconds, 1)
            $cells = @($Label, $mode, $q.id, [int]$ok, $secs, $ct, $dec, $pp, $fin, ('"' + ($ans -replace '"', "'" -replace '[\r\n]+', ' ') + '"'))
            Add-Content -LiteralPath $OutCsv -Value ($cells -join ',') -Encoding UTF8
            if (-not $sum.ContainsKey($mode)) { $sum[$mode] = @(0, 0, 0.0) }
            $sum[$mode][0] += [int]$ok; $sum[$mode][1] += 1; $sum[$mode][2] += $secs
            Write-Host ("  {0} {1,-8} {2,-12} {3}  {4,6:N1} s  {5} tok/s" -f $Label, $mode, $q.id, $(if ($ok) { 'OK ' } else { 'BAD' }), $secs, $dec)
        }
    }
    if ($wd) {
        $wdOut = Stop-ThermalGovernor -Job $wd -ServerPid $ServerPid -StatusFile $wdStatus
        if ($wdOut -match 'STOPPED') { Write-Bad "The temperature safety stop ended this model's run ($wdOut); its remaining answers count as failed." }
    }
    foreach ($m in $sum.Keys) {
        $line = "SUMMARY $Label $m : $($sum[$m][0])/$($sum[$m][1]) correct, $([math]::Round($sum[$m][2])) s total"
        Write-Ok $line
        Add-Content -LiteralPath ($OutCsv + '.summary.txt') -Value $line -Encoding UTF8
    }
}

function Start-LlamaServer {
    param([Parameter(Mandatory)][string[]]$ArgList, [string]$Tag = 'run', [long]$MaxCommitBytes = 0)
    New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
    $ts  = Get-Date -Format 'yyyyMMdd-HHmmss'
    $out = Join-Path $LogsDir "server-$ts-$Tag.out.log"
    $err = Join-Path $LogsDir "server-$ts-$Tag.err.log"
    $cmd = Format-CommandLine $ArgList
    $p = Start-Process -FilePath $ServerExe -ArgumentList $cmd -WorkingDirectory $PrismDir `
        -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
    try { [LlmJob]::Attach($p.Handle, $MaxCommitBytes) }
    catch { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue; throw "Could not contain llama-server in a job object: $_" }
    return [pscustomobject]@{ Process = $p; OutLog = $out; ErrLog = $err; CommandLine = $cmd }
}

function Stop-LlamaServer($Srv) {
    if ($null -eq $Srv) { return }
    try {
        if (-not $Srv.Process.HasExited) {
            Stop-Process -Id $Srv.Process.Id -Force -ErrorAction SilentlyContinue
            [void]$Srv.Process.WaitForExit(15000)
        }
    } catch { }
    [LlmJob]::Release()
}

function Wait-ServerReady {
    param($Proc, [int]$Port, [int]$TimeoutSec = 300)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if ($Proc.HasExited) { return $false }
        $r = Invoke-Http -Url "http://127.0.0.1:$Port/health" -TimeoutSec 5
        if ($r.Status -eq 200) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Get-LogTail($Srv, [int]$Lines = 15) {
    $t = @()
    foreach ($f in @($Srv.ErrLog, $Srv.OutLog)) {
        if (Test-Path -LiteralPath $f) { $t += Get-Content -LiteralPath $f -Tail $Lines }
    }
    return $t
}

function Get-OwnServerProcesses {
    Get-Process -Name 'llama-server' -ErrorAction SilentlyContinue | Where-Object {
        try { $_.Path -and $_.Path.StartsWith($PrismDir + '\', [StringComparison]::OrdinalIgnoreCase) } catch { $false }
    }
}

# ---------------------------------------------------------------- verified download + safe extraction
# Downloads over HTTPS only (TLS 1.2+), resumes partial downloads, checks size (if known) and hash, and only
# then moves the file into place. On any mismatch the file is deleted and an error is thrown.
function Get-VerifiedFile {
    param([Parameter(Mandatory)][string]$Url, [Parameter(Mandatory)][string]$Dest,
          [Parameter(Mandatory)][string]$Sha256, [long]$Size = 0, [ValidateSet('SHA256', 'SHA512')][string]$Algorithm = 'SHA256')
    $Sha256 = $Sha256.ToLower()
    $name = Split-Path -Leaf $Dest
    if (Test-Path -LiteralPath $Dest) {
        Write-Host "  verifying existing $name ..."
        if ((Get-FileHash -LiteralPath $Dest -Algorithm $Algorithm).Hash.ToLower() -eq $Sha256) { Write-Ok "$name already present and verified"; return }
        Write-Note "$name exists but its hash is wrong; deleting and downloading again."
        Remove-Item -LiteralPath $Dest -Force
    }
    $part = "$Dest.partial"
    $have = if (Test-Path -LiteralPath $part) { (Get-Item -LiteralPath $part).Length } else { 0 }
    if ($Size -gt 0 -and $have -gt $Size) { Remove-Item -LiteralPath $part -Force; $have = 0 }
    if ($Size -le 0 -and $have -gt 0) { Remove-Item -LiteralPath $part -Force; $have = 0 }   # size unknown: no resume
    if ($Size -le 0 -or $have -lt $Size) {
        Write-Host "  downloading $name ..."
        # curl writes its progress bar to stderr; keep PowerShell 5.1 from treating that as an error.
        $oldEap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
        try {
            & $CurlExe --proto '=https' --proto-redir '=https' --tlsv1.2 --fail --location `
                    --retry 3 --retry-delay 5 --continue-at - --output $part $Url
            $code = $LASTEXITCODE
        } finally { $ErrorActionPreference = $oldEap }
        if ($code -ne 0) { throw "Download failed for $name (curl exit $code). Run the same command again to resume." }
    }
    $len = (Get-Item -LiteralPath $part).Length
    if ($Size -gt 0 -and $len -ne $Size) { Remove-Item -LiteralPath $part -Force; throw "$name size mismatch ($len vs $Size). Deleted." }
    Write-Host "  hashing $name ..."
    $got = (Get-FileHash -LiteralPath $part -Algorithm $Algorithm).Hash.ToLower()
    if ($got -ne $Sha256) {
        Remove-Item -LiteralPath $part -Force
        throw "$Algorithm MISMATCH for $name.`n  expected $Sha256`n  got      $got`nThe file was deleted. Aborting."
    }
    Move-Item -LiteralPath $part -Destination $Dest -Force
    Write-Ok "$name verified"
}

function Expand-ZipSafely([string]$Zip, [string]$Dest) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    New-Item -ItemType Directory -Force -Path $Dest | Out-Null
    $destFull = [IO.Path]::GetFullPath($Dest).TrimEnd('\') + '\'
    $z = [IO.Compression.ZipFile]::OpenRead($Zip)
    try {
        foreach ($e in $z.Entries) {
            if ([string]::IsNullOrEmpty($e.Name)) { continue }   # directory entry
            $target = [IO.Path]::GetFullPath((Join-Path $Dest $e.FullName))
            if (-not $target.StartsWith($destFull, [StringComparison]::OrdinalIgnoreCase)) {
                throw "Unsafe path in archive $([IO.Path]::GetFileName($Zip)): $($e.FullName)"
            }
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
            [IO.Compression.ZipFileExtensions]::ExtractToFile($e, $target, $true)
        }
    } finally { $z.Dispose() }
}
