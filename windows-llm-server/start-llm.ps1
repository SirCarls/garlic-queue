# local-llm-suite (identifies this file as part of the suite; uninstall.ps1 deletes only files carrying it)
<#
.SYNOPSIS
  Unprivileged launcher for PrismML llama-server, tuned for a laptop with a 6 GB NVIDIA graphics card driving Cline.

.DESCRIPTION
  * Refuses to run elevated. llama-server runs as you, bound to 127.0.0.1 only, key read from a file.
  * -Lan: binds 0.0.0.0 instead so other PCs on your home network can use it (key still required).
    Needs the firewall rule from lan-access.ps1 -Action Allow (admin, once) and keeps the PC awake
    while this window is open.
  * First launch per profile calibrates and saves the result to calibration.json (next to the scripts):
      - Flash Attention smoke test (falls back to -fa off + f16 KV cache if Pascal rejects it)
      - Deep27B: finds the largest -ngl that keeps total VRAM <= 5,650 MiB (starts at 50, steps of 2)
      - -EnableMTP: if the MTP build fails to start, falls back to the plain model and says so
  * Thermal governor (nvidia-smi every second): from the warn temperature (76 C by default) it pauses
    llama-server for part of each second (up to 85 %), so the GPU settles just under the warn line and
    requests keep being answered, only slower. No driver, clock, fan or power setting is touched.
    Last-resort safety: RED >= 82 C for 10 s stops the server, waits for < 74 C, and (with -AutoRelaunch)
    restarts with -ub 64 -t 3. Under -Lan, other PCs can read the state at /thermal.json (key required).
  * Cleanup is guaranteed: try/finally (Ctrl+C, errors), a PowerShell.Exiting handler, and a Windows Job
    Object that kills llama-server if this window is closed. The original power plan is restored.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\start-llm.ps1 -Profile Fast9B -DryRun
  powershell -ExecutionPolicy Bypass -File .\start-llm.ps1 -Profile Fast9B -EnableMTP
  powershell -ExecutionPolicy Bypass -File .\start-llm.ps1 -Profile Deep27B -AutoRelaunch
#>
[CmdletBinding()]
param(
    [ValidateSet('Fast9B', 'Deep27B', 'Std4B', 'Std9B', 'Std9B4', 'Std9BQ6', 'Std9BQ8')][string]$Profile = 'Fast9B',
    [switch]$UseBest,                                     # use the model BENCH.bat picked (best-profile.txt), if any
    [switch]$EnableMTP,
    [ValidateSet('thinking', 'instruct')][string]$Mode = 'thinking',
    [ValidateRange(0, 262144)][int]$ContextSize = 0,      # 0 = profile default (Fast9B 32768, Deep27B 16384)
    [ValidateRange(-1, 99)][int]$GpuLayers = -1,          # -1 = profile default / calibrated
    [switch]$Recalibrate,
    [switch]$CoolMode,                                    # -ub 64 -t 3 from the start
    [ValidateRange(1024, 65535)][int]$Port = 8080,
    [ValidateRange(50, 100)][int]$MaxCpuPercent = 99,
    [switch]$NoPowerPlan,
    [switch]$RemovePowerPlanOnExit,
    [switch]$AutoRelaunch,
    [ValidateRange(-1, 256)][int]$MaxCommitGB = -1,       # -1 = auto safe RAM cap (<=55% iGPU / <=70% laptop GPU); 0 = no cap; N = N GB.
                                                          # On Windows (WDDM) GPU memory can count against this cap, so a cap
                                                          # can make cudaMalloc fail as if the card were full.
    [ValidateRange(0, 98304)][int]$VramCeilingMiB = 0,   # 0 = card memory minus about 8% (5650 on a 6 GB card)
    [ValidateRange(0, 86400)][int]$IdleSleepSeconds = 180, # 0 = never unload the model when idle
    [switch]$ForRea,                                      # bigger context so REA's tool list fits (see setup-rea.ps1)
    [switch]$Lan,                                         # serve other PCs on the home network (see lan-access.ps1)
    [switch]$SkipFirewallCheck,                           # -Lan: start even if the rule check finds nothing
    [switch]$KeepAwake,                                   # stop Windows sleeping while ON (always on with -Lan)
    [switch]$Fast,                                        # bigger GPU batches for faster prompt reading; laptop-safe (CPU cap and watchdog stay on)
    [switch]$AllowBattery,                                # run even when unplugged (otherwise it refuses, and stops if unplugged)
    [string]$BenchFile = '',                              # run this question set, save results, then turn OFF
    [string]$BenchOut = '',
    [string]$ServeDir = '',                               # also serve the files in this folder (e.g. bench results), key required
    [switch]$DryRun
)

. (Join-Path $PSScriptRoot 'common.ps1')
$transcript = $false
try { New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null; Start-Transcript -LiteralPath (Join-Path $LogsDir 'last-start.log') -Force | Out-Null; $transcript = $true } catch { }

if ($env:GARLIC_MASTER_OFF -in @('1','true','yes') -or $env:GARLIC_SUITE_OFF -in @('1','true','yes') -or
    (Test-Path -LiteralPath (Join-Path $LlmRoot 'MASTER_OFF')) -or
    (Test-Path -LiteralPath (Join-Path (Split-Path -Parent $LlmRoot) 'SUITE_OFF.flag'))) {
    Write-Bad '[KILLSWITCH ON] Master Emergency OFF is active - refusing to start local LLM.'
    if ($transcript) { try { Stop-Transcript | Out-Null } catch { } }
    exit 3
}

$gpuAny = Get-AnyGpuInfo
$HasNvidia = ($gpuAny.Backend -eq 'cuda')
$ramInfo0 = Get-SystemRamInfo
$MachineType = if (-not $HasNvidia -and $gpuAny.Backend -eq 'vulkan' -and $gpuAny.IsIntegrated) { 'laptop_igpu' }
               elseif (-not $HasNvidia -and $gpuAny.Backend -eq 'cpu') { 'cpu' }
               else { 'laptop_gpu' }

# ------------------------------------------------------------------ profile definitions
# Sampling and MTP values come from each model card:
#   Bonsai 2 9B   : thinking presence_penalty 1.0; MTP draft depth 2 works best, p-min 0.
#   Bonsai 2.5 27B: thinking presence_penalty 0.0; reasoning_effort medium|xhigh ('low' acts like xhigh).
$ProfileCfg = @{
    Fast9B  = @{ Ctx = 32768; MinCtx = 16384; StartNgl = 99; AutoNgl = $false; Alias = 'bonsai-2-9b'
                 Effort = ''; ThinkPresence = '1.0'; ThinkTemp = '1.0'; MtpNMax = '2'; MtpPMin = '0'; LoadTimeoutSec = 240 }
    # Qwen3.5 4B: thinking sampling for precise math/code from the Qwen model card (temp 0.6, top-p 0.95, top-k 20).
    Std4B   = @{ Ctx = 32768; MinCtx = 16384; StartNgl = 99; AutoNgl = $false; Alias = 'qwen3.5-4b'
                 Effort = ''; ThinkPresence = '0.0'; ThinkTemp = '0.6'; MtpNMax = '2'; MtpPMin = '0'; LoadTimeoutSec = 240 }
    Std9B   = @{ Ctx = 16384; MinCtx = 8192;  StartNgl = 99; AutoNgl = $false; Alias = 'qwen3.5-9b'
                 Effort = ''; ThinkPresence = '0.0'; ThinkTemp = '0.6'; MtpNMax = '2'; MtpPMin = '0'; LoadTimeoutSec = 300 }
    Std9BQ6 = @{ Ctx = 32768; MinCtx = 16384; StartNgl = 99; AutoNgl = $false; Alias = 'qwen3.5-9b'
                 Effort = ''; ThinkPresence = '0.0'; ThinkTemp = '0.6'; MtpNMax = '2'; MtpPMin = '0'; LoadTimeoutSec = 300 }
    Std9BQ8 = @{ Ctx = 32768; MinCtx = 16384; StartNgl = 99; AutoNgl = $false; Alias = 'qwen3.5-9b'
                 Effort = ''; ThinkPresence = '0.0'; ThinkTemp = '0.6'; MtpNMax = '2'; MtpPMin = '0'; LoadTimeoutSec = 300 }
    # IQ4_XS is 5.2 GB: auto-calibrate layers (Qwen3.5 9B has 32 layers + output = 33).
    Std9B4  = @{ Ctx = 16384; MinCtx = 8192;  StartNgl = 33; AutoNgl = $true;  MaxNgl = 33; Alias = 'qwen3.5-9b'
                 Effort = ''; ThinkPresence = '0.0'; ThinkTemp = '0.6'; MtpNMax = '2'; MtpPMin = '0'; LoadTimeoutSec = 300 }
    Deep27B = @{ Ctx = 16384; MinCtx = 8192;  StartNgl = 50; AutoNgl = $true;  Alias = 'bonsai-2.5-27b'
                 Effort = 'medium'; ThinkPresence = '0.0'; ThinkTemp = '1.0'; MtpNMax = '3'; MtpPMin = '0.1'; LoadTimeoutSec = 600 }
}
if ($UseBest) {
    $bestFile = Join-Path $LlmRoot 'best-profile.txt'
    if (Test-Path -LiteralPath $bestFile) {
        $bp = (Get-Content -LiteralPath $bestFile -Raw).Trim()
        if ($ProfileCfg.ContainsKey($bp) -and (Test-Path -LiteralPath (Join-Path $ModelsDir $ModelCatalog[$bp].File))) { $Profile = $bp }
    }
}
if ($VramCeilingMiB -eq 0) {
    $gtot = if ($HasNvidia) { Get-GpuStats } else { $null }
    $VramCeilingMiB = if ($gtot -and $gtot.TotalMiB -gt 0) { [int]($gtot.TotalMiB * 0.92) }
                      elseif (-not $HasNvidia -and $ramInfo0.TotalMiB -gt 0) { [int]($ramInfo0.TotalMiB * 0.50) }
                      else { 5650 }
}
$cfg = $ProfileCfg[$Profile]
if ($MaxCommitGB -lt 0) {
    $mf = Join-Path $ModelsDir $ModelCatalog[$Profile].File
    $mGB = if (Test-Path -LiteralPath $mf) { [math]::Ceiling((Get-Item -LiteralPath $mf).Length / 1GB) } else { 6 }
    $ramGB = if ($ramInfo0.TotalMiB -gt 0) { [math]::Floor($ramInfo0.TotalMiB / 1024) } else { 16 }
    $frac = if ($MachineType -in @('laptop_igpu', 'cpu')) { 0.55 } else { 0.72 }
    $MaxCommitGB = [int][math]::Max(4, [math]::Min($mGB + 6, [math]::Floor($ramGB * $frac)))
}
if ($ramInfo0.FreeMiB -gt 0 -and $ramInfo0.FreeMiB -lt 2500 -and ($ContextSize -eq 0 -or $ContextSize -gt 8192)) {
    Write-Note "Low free RAM ($($ramInfo0.FreeMiB) MiB free): clamping context to <= 8192 tokens."
    $ContextSize = 8192
}
if ($ramInfo0.TotalMiB -gt 0 -and $ramInfo0.TotalMiB -le 9000 -and ($ContextSize -eq 0 -or $ContextSize -gt 4096)) {
    Write-Note "System RAM <= 8 GB: clamping context to 4096 tokens."
    $ContextSize = 4096
}
if ($GpuLayers -ge 0) { $cfg.AutoNgl = $false; $cfg.StartNgl = $GpuLayers }
$ctx     = if ($ContextSize -gt 0) { $ContextSize } else { $cfg.Ctx }
$ctxAuto = ($ContextSize -eq 0)   # only shrink the context automatically when you did not choose it
if ($ForRea -and $ContextSize -eq 0) {
    # REA's scoped tool list is about 21-23k tokens; Cline needs its own prompt and room to work on top.
    if ($Profile -eq 'Fast9B') { $ctx = 65536; $cfg.MinCtx = 65536 }
    else {
        $ctx = 32768; $cfg.MinCtx = 32768
        Write-Note 'Deep27B with REA: 32K context leaves only ~10K tokens after REA''s tools, and costs GPU layers. Fast9B -ForRea is the better fit.'
    }
}
$BindHost = if ($Lan) { '0.0.0.0' } else { '127.0.0.1' }
$threads = if ($CoolMode) { 3 } else { 4 }
$ubatch  = if ($CoolMode) { 64 } else { 128 }
if ($Fast -and -not $CoolMode) {
    # Laptop-safe: the model runs on the GPU, so more CPU threads add heat, not speed. Use half the cores, 4 to 8.
    $cores = 0
    try { $cores = [int](@(Get-CimInstance Win32_Processor) | Measure-Object -Property NumberOfCores -Sum).Sum } catch { }
    $threads = [int][math]::Max(4, [math]::Min(8, [math]::Floor($cores / 2)))
    $ubatch  = 512                                       # faster prompt reading on the GPU (short bursts)
    # The "LLM Cool" power plan (no CPU Turbo Boost) stays on, as without -Fast.
}
$cat     = $ModelCatalog[$Profile]

# ------------------------------------------------------------------ guards
if (Test-IsElevated) {
    Write-Bad 'start-llm.ps1 must run as a standard user. Open a normal (non-admin) PowerShell window.'
    exit 1
}
$manifest  = Read-JsonFile $ManifestFile
$flagsOk   = @(Get-Prop $manifest 'SupportedFlags' @())
$binaryTag = [string](Get-Prop (Get-Prop $manifest 'Release') 'Tag' 'unknown')
function Test-Flag([string]$f) { if ($flagsOk.Count -eq 0) { return $true }; return ($flagsOk -contains $f) }
$buildNum = 0
if ($binaryTag -match '^prism-b(\d+)') { $buildNum = [int]$Matches[1] }

function Get-ModelPath([bool]$Mtp) {
    if ($Mtp) { return (Join-Path $ModelsDir $cat.MtpFile) } else { return (Join-Path $ModelsDir $cat.File) }
}

$problems = @()
if (-not (Test-Path -LiteralPath $ServerExe)) { $problems += "missing $ServerExe" }
if (-not (Test-Path -LiteralPath $KeyFile))   { $problems += "missing $KeyFile" }
if (-not (Test-Path -LiteralPath (Get-ModelPath $EnableMTP.IsPresent))) {
    $problems += "missing model $(Get-ModelPath $EnableMTP.IsPresent) (run setup.ps1 -Profile $Profile$(if ($EnableMTP) { ' -IncludeMTP' }))"
}
if ($problems -and -not $DryRun) { foreach ($p in $problems) { Write-Bad $p }; exit 1 }

if ($EnableMTP -and -not $cat.MtpFile) { Write-Bad "$Profile has no MTP file; start it without -EnableMTP."; exit 1 }
if ($Profile -eq 'Deep27B' -and $EnableMTP) {
    Write-Note 'MTP adds ~230 MB of weights to a model that already does not fit in VRAM, so more layers go to the CPU. Benchmark with and without; it is often slower here.'
}

# ------------------------------------------------------------------ command line
function New-ServerArgs($s) {
    $a = New-Object System.Collections.Generic.List[string]
    $a.AddRange([string[]]@(
        '-m', (Get-ModelPath $s.Mtp),
        '--host', $BindHost, '--port', "$Port",            # 127.0.0.1 unless -Lan
        '--api-key-file', $KeyFile,                         # key never appears in the process list
        '-np', '1',                                         # one slot: no duplicated KV cache
        '-c', "$($s.Ctx)",
        '-ngl', "$($s.Ngl)",
        '-t', "$($s.Threads)", '-tb', "$($s.Threads)",      # 4 of 6 physical cores, no hyperthread thrash
        '-b', "$([math]::Max(256, [int]$s.UBatch))", '-ub', "$($s.UBatch)"))   # small micro-batches = lower prefill power spikes (unless -Fast)
    if (Test-Flag '--alias')              { $a.AddRange([string[]]@('--alias', $cfg.Alias)) }
    if (Test-Flag '--jinja')              { $a.Add('--jinja') }
    if ($ServeDir) { $a.AddRange([string[]]@('--path', $ServeDir)) }
    elseif (Test-Flag '--no-webui')       { $a.Add('--no-webui') }
    if (Test-Flag '--poll')               { $a.AddRange([string[]]@('--poll', '0')) }
    if (Test-Flag '--cache-ram')          { $a.AddRange([string[]]@('--cache-ram', '0')) }
    if ($IdleSleepSeconds -gt 0 -and (Test-Flag '--sleep-idle-seconds')) {
        $a.AddRange([string[]]@('--sleep-idle-seconds', "$IdleSleepSeconds"))
    }
    if ($s.FlashAttn) {
        $a.AddRange([string[]]@('-fa', 'on', '-ctk', 'q8_0'))
        # Quantized V cache together with MTP needs fork build b10776+ on CUDA; older builds keep V at f16.
        if (-not ($s.Mtp -and $buildNum -gt 0 -and $buildNum -lt 10776)) { $a.AddRange([string[]]@('-ctv', 'q8_0')) }
    } else {
        $a.AddRange([string[]]@('-fa', 'off'))   # quantized V cache requires flash attention
    }
    if ($Mode -eq 'thinking') {
        $a.AddRange([string[]]@('--temp', $cfg.ThinkTemp, '--top-p', '0.95', '--top-k', '20', '--min-p', '0',
                                '--presence-penalty', $cfg.ThinkPresence, '--repeat-penalty', '1.0'))
    } else {
        $a.AddRange([string[]]@('--temp', '0.7', '--top-p', '0.80', '--top-k', '20', '--min-p', '0',
                                '--presence-penalty', '1.5', '--repeat-penalty', '1.0'))
    }
    $kw = @()
    if ($cfg.Effort)        { $kw += ('"reasoning_effort":"{0}"' -f $cfg.Effort) }  # documented for Bonsai 2.5
    if ($Mode -eq 'instruct') { $kw += '"enable_thinking":false' }                   # Qwen-family template switch
    if ($kw.Count -gt 0 -and (Test-Flag '--chat-template-kwargs')) {
        $a.AddRange([string[]]@('--chat-template-kwargs', ('{' + ($kw -join ',') + '}')))
    }
    if ($s.Mtp) {
        $a.AddRange([string[]]@('--spec-type', 'draft-mtp', '--spec-draft-n-min', '0',
                                '--spec-draft-n-max', $cfg.MtpNMax, '--spec-draft-p-min', $cfg.MtpPMin))
    }
    return ,$a.ToArray()
}

function Copy-Settings($s) { $h = @{}; foreach ($k in $s.Keys) { $h[$k] = $s[$k] }; return $h }

# ------------------------------------------------------------------ calibration storage
$calKey = "v2|$Profile|ctx$ctx|mtp$([int]$EnableMTP.IsPresent)|ngl$GpuLayers"
function Get-SavedCalibration {
    $all = Read-JsonFile $CalibFile
    $c = Get-Prop $all $calKey
    if ($c -and (Get-Prop $c 'BinaryTag' '') -eq $binaryTag) { return $c }
    return $null
}
function Save-Calibration($s, [int]$UsedMiB) {
    $all = Read-JsonFile $CalibFile
    if (-not $all) { $all = @{} }
    $all[$calKey] = @{ Ngl = $s.Ngl; FlashAttn = $s.FlashAttn; Mtp = $s.Mtp; Ctx = $s.Ctx; UsedMiB = $UsedMiB
                       BinaryTag = $binaryTag; SavedUtc = (Get-Date).ToUniversalTime().ToString('o') }
    Write-JsonFile $CalibFile $all
}

# ------------------------------------------------------------------ launch + smoke test
$ApiKey = $null
function Get-FailureKind($Srv) {
    $text = (Get-LogTail $Srv 200) -join "`n"
    # Patterns match failure messages only: a normal start also prints lines such as
    # "CUDA_Host compute buffer size", so those words alone must not count as a failure.
    if ($text -match 'no kernel image is available|unsupported gpu architecture|invalid device function|the provided PTX was compiled with an unsupported toolchain') { return 'kernel' }
    if ($text -match 'cudaMalloc failed|CUDA error: out of memory|failed to allocate CUDA\d* buffer|unable to allocate CUDA\d* buffer|ErrorOutOfDeviceMemory') { return 'oom' }
    if ($text -match 'failed to allocate (CPU|CUDA_Host)\S* buffer|std::bad_alloc|not enough memory resources|paging file is too small') { return 'hostmem' }
    if ($text -match 'error: invalid argument|unknown argument|error while handling argument') { return 'arg' }
    return 'other'
}

function Invoke-Launch($s, [string]$Tag) {
    Write-Step ("Launching {0}: ngl={1} fa={2} mtp={3} ctx={4} ub={5} t={6}" -f $Profile, $s.Ngl, $s.FlashAttn, $s.Mtp, $s.Ctx, $s.UBatch, $s.Threads)
    $srv = Start-LlamaServer -ArgList (New-ServerArgs $s) -Tag $Tag -MaxCommitBytes ([long]$MaxCommitGB * 1GB)
    $ok = Wait-ServerReady -Proc $srv.Process -Port $Port -TimeoutSec $cfg.LoadTimeoutSec
    if ($ok) {
        # One-token generation exercises the CUDA kernels (catches Pascal/flash-attention failures).
        $body = '{"messages":[{"role":"user","content":"Reply with OK."}],"max_tokens":1}'
        $r = Invoke-Http -Method POST -Url "http://127.0.0.1:$Port/v1/chat/completions" -ApiKey $ApiKey -Body $body -TimeoutSec 300
        if ($r.Status -ne 200 -or $srv.Process.HasExited) { $ok = $false }
    }
    if (-not $ok) {
        Stop-LlamaServer $srv
        return @{ Ok = $false; Kind = (Get-FailureKind $srv); Srv = $srv }
    }
    Start-Sleep -Milliseconds 500
    $g = Get-GpuStats
    $used = -1; if ($g) { $used = $g.UsedMiB }
    Write-Ok "Ready. GPU memory in use: $used MiB (ceiling $VramCeilingMiB)"
    # Show where the model actually runs: layers on the GPU are fast, layers left on the CPU are slow.
    $logText = (Get-LogTail $srv 400) -join "`n"
    if ($logText -match 'offloaded (\d+)/(\d+) layers to GPU') {
        $on = [int]$Matches[1]; $all = [int]$Matches[2]
        if ($on -lt $all) { Write-Note "Only $on of $all layers are on the GPU; the rest run on the CPU (slower)." }
        else { Write-Ok "All $all layers are on the GPU." }
    }
    if ($logText -match '(?m)^.*CPU_REPACK.*$|^.*no CUDA kernel.*$') { Write-Note ("Log hint: " + $Matches[0].Trim()) }
    return @{ Ok = $true; Srv = $srv; UsedMiB = $used }
}

function Show-Failure($r) {
    Write-Bad "llama-server failed ($($r.Kind)). Last log lines:"
    Get-LogTail $r.Srv 12 | ForEach-Object { Write-Host "    $_" }
}

function Invoke-Calibration($base) {
    Write-Step "Calibrating $Profile (one-time; saved to $CalibFile)"
    $s = Copy-Settings $base
    $direction = 0; $lastGood = $null; $running = $null
    for ($attempt = 1; $attempt -le 14; $attempt++) {
        $r = Invoke-Launch $s "cal$attempt"
        if (-not $r.Ok) {
            # (if/elseif, not switch: inside a PowerShell switch, break/continue act on the switch, not the loop)
            if ($r.Kind -eq 'kernel') {
                Show-Failure $r
                throw 'This PrismML CUDA 12.4 build has no kernels for this GPU (Pascal sm_61). Try another -ReleaseTag in setup.ps1, or build the fork from source for sm_61.'
            }
            if ($r.Kind -eq 'hostmem') {
                Show-Failure $r
                throw "Host RAM allocation failed. Close other apps, lower -ContextSize, or raise -MaxCommitGB (now $MaxCommitGB)."
            }
            if ($r.Kind -eq 'arg') {
                Show-Failure $r
                throw 'This llama-server build rejected a command-line option. Re-run setup.ps1 so it re-detects the supported flags, or try another -ReleaseTag.'
            }
            if ($lastGood) { break }   # a step up failed: use the last good value
            if ($r.Kind -eq 'oom') {
                $why = @(Get-LogTail $r.Srv 200 | Where-Object { $_ -match 'out of memory|failed to allocate|cudaMalloc|ErrorOutOfDeviceMemory' } | Select-Object -First 1)
                if ($why.Count -gt 0) { Write-Note ("  log: " + $why[0].Trim()) }
                if (-not $cfg.AutoNgl -and $ctxAuto -and ($s.Ctx / 2) -ge $cfg.MinCtx) {
                    $s.Ctx = [int]($s.Ctx / 2)
                    Write-Note "VRAM allocation failed; retrying with context $($s.Ctx)"
                    continue
                }
                if ($s.Ngl -gt 60) { $s.Ngl = 60 }
                $s.Ngl -= 2; $direction = -1
                if ($s.Ngl -lt 0) { Show-Failure $r; throw 'Out of VRAM even with no layers on the GPU.' }
                Write-Note "VRAM allocation failed; retrying with -ngl $($s.Ngl)"
                continue
            }
            if ($s.FlashAttn) {
                Write-Note 'Launch failed with -fa on. Retrying with flash attention OFF (f16 KV cache, uses more VRAM).'
                $s.FlashAttn = $false; continue
            }
            if ($s.Mtp -and (Test-Path -LiteralPath (Get-ModelPath $false))) {
                Write-Note 'MTP build failed to start. Falling back to the plain model without speculative decoding.'
                $s.Mtp = $false; $s.FlashAttn = $true; continue
            }
            Show-Failure $r; throw 'llama-server could not start. See the log lines above.'
        }

        if (-not $cfg.AutoNgl) {
            if ($r.UsedMiB -gt $VramCeilingMiB) {
                if ($ctxAuto -and ($s.Ctx / 2) -ge $cfg.MinCtx) {
                    Stop-LlamaServer $r.Srv
                    $s.Ctx = [int]($s.Ctx / 2)
                    Write-Note "VRAM $($r.UsedMiB) MiB > $VramCeilingMiB MiB; retrying with context $($s.Ctx)"
                    continue
                }
                Write-Note "VRAM $($r.UsedMiB) MiB is above the $VramCeilingMiB MiB ceiling. Consider a smaller -ContextSize."
            }
            $lastGood = Copy-Settings $s; $lastGood.UsedMiB = $r.UsedMiB; $running = $r.Srv; break
        }
        if ($r.UsedMiB -gt $VramCeilingMiB) {
            Stop-LlamaServer $r.Srv
            if ($lastGood) { break }   # the step up overshot: go back to the last good value
            $s.Ngl -= 2; $direction = -1
            if ($s.Ngl -lt 0) { throw 'Cannot get under the VRAM ceiling.' }
            Write-Note "VRAM $($r.UsedMiB) MiB > $VramCeilingMiB MiB; stepping down to -ngl $($s.Ngl)"
            continue
        }
        $lastGood = Copy-Settings $s; $lastGood.UsedMiB = $r.UsedMiB
        $maxNgl = if ($cfg.ContainsKey('MaxNgl')) { [int]$cfg.MaxNgl } else { 65 }
        if ($direction -ge 0 -and ($VramCeilingMiB - $r.UsedMiB) -gt 250 -and $s.Ngl -lt $maxNgl) {
            Stop-LlamaServer $r.Srv
            $s.Ngl += 2; $direction = 1
            Write-Note "$($VramCeilingMiB - $r.UsedMiB) MiB headroom; trying -ngl $($s.Ngl)"
            continue
        }
        $running = $r.Srv; break
    }
    if (-not $lastGood) { throw 'Calibration did not find a working configuration.' }
    if (-not $running) {
        $r = Invoke-Launch $lastGood 'final'
        if (-not $r.Ok) { Show-Failure $r; throw 'The calibrated configuration failed to relaunch.' }
        $running = $r.Srv; $lastGood.UsedMiB = $r.UsedMiB
    }
    Save-Calibration $lastGood $lastGood.UsedMiB
    Write-Ok ("Calibrated: -ngl {0}, context {1}, flash attention {2}, MTP {3}, {4} MiB VRAM" -f $lastGood.Ngl, $lastGood.Ctx, $lastGood.FlashAttn, $lastGood.Mtp, $lastGood.UsedMiB)
    if ($EnableMTP -and -not $lastGood.Mtp) { Write-Note 'Running WITHOUT MTP: the MTP build would not start on this GPU.' }
    return @{ S = $lastGood; Srv = $running }
}

function Resolve-AndStart {
    $base = @{ Ngl = $cfg.StartNgl; FlashAttn = $true; Mtp = $EnableMTP.IsPresent
               Ctx = $ctx; Threads = $threads; UBatch = $ubatch }
    $cal = Get-SavedCalibration
    if ($cal -and -not $Recalibrate) {
        $s = Copy-Settings $base
        $s.Ngl = [int](Get-Prop $cal 'Ngl' $s.Ngl); $s.FlashAttn = [bool](Get-Prop $cal 'FlashAttn' $true); $s.Mtp = [bool](Get-Prop $cal 'Mtp' $s.Mtp); $s.Ctx = [int](Get-Prop $cal 'Ctx' $s.Ctx)
        $r = Invoke-Launch $s 'run'
        if ($r.Ok -and (-not $cfg.AutoNgl -or $r.UsedMiB -le $VramCeilingMiB)) { return @{ S = $s; Srv = $r.Srv } }
        if ($r.Ok) { Stop-LlamaServer $r.Srv }
        Write-Note 'Saved calibration no longer fits or failed; recalibrating.'
    }
    return Invoke-Calibration $base
}

# ------------------------------------------------------------------ dry run
if ($DryRun) {
    $s = @{ Ngl = $cfg.StartNgl; FlashAttn = $true; Mtp = $EnableMTP.IsPresent; Ctx = $ctx; Threads = $threads; UBatch = $ubatch }
    $cal = Get-SavedCalibration
    if ($cal -and -not $Recalibrate) {
        $s.Ngl = [int](Get-Prop $cal 'Ngl' $s.Ngl); $s.FlashAttn = [bool](Get-Prop $cal 'FlashAttn' $true); $s.Mtp = [bool](Get-Prop $cal 'Mtp' $s.Mtp); $s.Ctx = [int](Get-Prop $cal 'Ctx' $s.Ctx)
        Write-Ok "Using saved calibration for $calKey"
    } elseif ($cfg.AutoNgl) {
        Write-Note "No calibration yet: would start at -ngl $($cfg.StartNgl) and step by 2 to stay <= $VramCeilingMiB MiB."
    }
    foreach ($p in $problems) { Write-Note $p }
    Write-Step 'DRY RUN: nothing launched, power plan untouched. Command line:'
    Write-Host ("`"$ServerExe`" " + (Format-CommandLine (New-ServerArgs $s)))
    if (-not $NoPowerPlan) { Write-Host "Would apply power plan '$LlmPlanName' (max CPU $MaxCpuPercent%) and restore it on exit." }
    Write-Host "RAM commit cap for llama-server: $(if ($MaxCommitGB -gt 0) { "$MaxCommitGB GB" } else { 'off' })"
    Write-Host "Idle unload: $(if ($IdleSleepSeconds -gt 0) { "after $IdleSleepSeconds s" } else { 'off' })"
    if ($Lan) {
        $fw = Get-LanFirewallState $Port
        Write-Host "LAN mode: other PCs use http://<this PC's IP>:$Port/v1 with the key. Firewall allow rule: $(if ($fw.Allow.Count -gt 0) { 'present' } else { 'MISSING (run lan-access.ps1 -Action Allow as admin)' })"
        foreach ($a in (Get-LanAddresses)) { Write-Host "  this PC: $($a.IP) on '$($a.Adapter)' ($($a.Category))" }
    }
    exit 0
}

# ------------------------------------------------------------------ preflight
if (Get-OwnServerProcesses) { Write-Bad "The local LLM is already ON (llama-server from $PrismDir). Run status.ps1."; exit 1 }
foreach ($f in @($ServerExe, (Get-ModelPath $EnableMTP.IsPresent), $KeyFile)) {
    if (Test-CloudPlaceholder $f) {
        Write-Bad "OneDrive has made $f online-only. Right-click the folder > 'Always keep on this device' (or turn OneDrive off for it), then start again."
        exit 1
    }
}
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
    Write-Bad "Port $Port is already in use. Pick another with -Port."; exit 1
}
if ($Lan) {
    $fw = Get-LanFirewallState $Port
    if ($fw.Error) { Write-Note "Could not read firewall rules ($($fw.Error)); other PCs may not get through." }
    elseif ($fw.Allow.Count -eq 0 -and -not $SkipFirewallCheck) {
        # A normal window often cannot list firewall rules, so this is only a hint, never a stop.
        Write-Note 'Could not confirm the firewall rule from this window (normal if SETUP.bat ran fine).'
        Write-Note 'If Windows asks whether llama-server may use the network: tick Private networks and click Allow access.'
    }
    foreach ($b in $fw.Block) { Write-Bad "Firewall Block rule '$($b.DisplayName)' will stop other PCs. Fix: double-click SETUP.bat again (it removes it)." }
    $lanIps = Get-LanAddresses
    if ($lanIps.Count -eq 0) { Write-Note 'No network connection found; other PCs cannot reach this one until it is connected.' }
    elseif (@($lanIps | Where-Object { $_.Category -ne 'Public' }).Count -eq 0) {
        Write-Note 'Your network is marked Public, where the firewall rule does not apply. Set it to Private (Settings > Network & internet), or run lan-access.ps1 -Action Allow -SetPrivate as admin.'
    }
}
if ((Test-OnBattery) -and -not $AllowBattery) {
    Write-Bad 'This laptop is on battery. Plug it in, then start again (the AI drains a battery fast and heats the laptop).'
    exit 1
}
$g0 = if ($HasNvidia) { Get-GpuStats } else { $null }
if ($g0) {
    $free = $g0.TotalMiB - $g0.UsedMiB
    Write-Ok ("GPU memory before start: {0} MiB used of {1} MiB ({2} MiB free)" -f $g0.UsedMiB, $g0.TotalMiB, $free)
    $mfile = Join-Path $ModelsDir $cat.File
    $needMiB = if (Test-Path -LiteralPath $mfile) { [int]((Get-Item -LiteralPath $mfile).Length / 1MB) } else { 0 }
    if ($needMiB -gt 0 -and $free -lt ($needMiB + 500)) {
        Write-Note "Other programs are using GPU memory; the model ($needMiB MiB) may not fit. Programs on the GPU:"
        try {
            $apps = Invoke-Native -Exe (Get-NvidiaSmiPath) -Arguments @('--query-compute-apps=pid,process_name,used_memory', '--format=csv,noheader')
            foreach ($l in $apps.Output) { if ($l.Trim()) { Write-Host "      $l" } }
        } catch { }
        Write-Host '      (close games, browsers with hardware acceleration, or other AI tools, then start again)'
    }
} elseif (-not $HasNvidia) {
    Write-Ok ("Running in {0} mode ({1}); watching system RAM & ACPI thermal zone." -f $gpuAny.Backend, $gpuAny.Name)
}
$freeRamGB = [math]::Round($ramInfo0.FreeMiB / 1024, 1)
if ($Profile -eq 'Deep27B' -and $freeRamGB -lt 4) { Write-Note "Only $freeRamGB GB RAM free. Close browsers/IDEs before running Deep27B." }
$ApiKey = Read-ApiKey

# ------------------------------------------------------------------ watchdog
$TL = Get-GpuTempLimits
function Write-ThermalJson([int]$TempC, [int]$PausePct, [string]$State, $GpuSample = $null) {
    if (-not $govJson) { return }
    $govOn = if ($script:GovFailed) { 'off' } else { 'on' }
    $ri = Get-SystemRamInfo
    $vu = if ($GpuSample -and $GpuSample.UsedMiB -ge 0) { $GpuSample.UsedMiB } else { -1 }
    $vt = if ($GpuSample -and $GpuSample.TotalMiB -gt 0) { $GpuSample.TotalMiB } else { $gpuAny.TotalMiB }
    $obj = [ordered]@{
        temp_c = $TempC; pause_pct = $PausePct; state = $State; governor = $govOn
        target_c = $TL.Warn; stop_c = $TL.Stop
        ram_used_mb = $ri.UsedMiB; ram_total_mb = $ri.TotalMiB; ram_free_mb = $ri.FreeMiB
        vram_used_mb = $vu; vram_total_mb = $vt
        gpu_type = $gpuAny.GpuType; machine_type = $MachineType
        updated = (Get-Date).ToUniversalTime().ToString('o')
    }
    try { ($obj | ConvertTo-Json -Compress) | Set-Content -LiteralPath $govJson -Encoding ASCII } catch { }
}
function Test-Governor($Srv) {
    if ($script:GovFailed -or -not $HasNvidia) { return }
    $job = $script:Gov
    if ($job -and $job.State -eq 'Running') { return }
    $script:GovRestarts++
    if ($script:GovRestarts -ge 3) { $script:GovFailed = $true; $script:Gov = $null; return }
    $script:Gov = Start-ThermalGovernor -ServerPid $Srv.Process.Id -Limits $TL -StatusFile $script:GovStatus
    if (-not $script:Gov) { $script:GovFailed = $true }
}
function Watch-Server($Srv) {
    $yellowSince = $null; $redSince = $null; $battSince = $null; $missed = 0
    while ($true) {
        if ($Srv.Process.HasExited) { Write-Host ''; return 'exited' }
        if ($env:GARLIC_MASTER_OFF -in @('1','true','yes') -or (Test-Path -LiteralPath (Join-Path $LlmRoot 'MASTER_OFF')) -or
            (Test-Path -LiteralPath (Join-Path (Split-Path -Parent $LlmRoot) 'SUITE_OFF.flag'))) {
            Write-Host ''; return 'killswitch'
        }
        if (-not $AllowBattery) {
            if (Test-OnBattery) {
                if (-not $battSince) { $battSince = Get-Date }
                if (((Get-Date) - $battSince).TotalSeconds -ge 30) { Write-Host ''; return 'battery' }
            } else { $battSince = $null }
        }
        Test-Governor $Srv
        $ri = Get-SystemRamInfo
        if ($ri.FreeMiB -gt 0 -and $ri.FreeMiB -lt 600) {
            Write-ThermalJson (-1) 100 'stopped' $null
            Write-Host ''; return 'ram-low'
        }
        $g = if ($HasNvidia) { Get-GpuStats } else { $null }
        if ($HasNvidia -and (-not $g -or $g.TempC -lt 0)) {
            $missed++
            if ($missed -ge 5) { Write-Host ''; return 'blind' }
        } else { $missed = 0 }
        $tempNow = if ($g -and $g.TempC -ge 0) { $g.TempC } else { -1 }
        $now = Get-Date; $zone = 'GREEN'; $color = 'Green'
        if ($tempNow -ge $TL.Stop) {
            $zone = 'RED'; $color = 'Red'; $yellowSince = $null
            if (-not $redSince) { $redSince = $now }
            if (($now - $redSince).TotalSeconds -ge 10) { Write-Host ''; return 'red' }
        } elseif ($tempNow -ge $TL.Warn) {
            $zone = 'YELLOW'; $color = 'Yellow'; $redSince = $null
            if (-not $yellowSince) { $yellowSince = $now }
        } else { $redSince = $null; $yellowSince = $null }
        $gs = Get-GovernorStatus $script:GovStatus
        $pp = if ($gs -and $gs.PausePct -gt 0) { $gs.PausePct } else { 0 }
        $gst = if ($script:GovFailed) { 'unthrottled' } elseif ($pp -gt 0) { 'slowing' } elseif ($gs) { $gs.State } else { 'full-speed' }
        Write-ThermalJson $tempNow $pp $gst $g
        $pwTxt = if ($g -and $g.PowerW -ge 0) { "{0,3} W" -f $g.PowerW } else { '  ? W' }
        $tStr = if ($tempNow -ge 0) { "{0,3} C" -f $tempNow } else { '  ? C' }
        $vStr = if ($g) { "{0,5}/{1}" -f $g.UsedMiB, $g.TotalMiB } else { "iGPU/CPU" }
        $line = '{0:HH:mm:ss} [{5}] T:{1} RAM:{8}MB free VRAM:{3} {7} Ctrl+C stops' -f $now, $tStr, 0, $vStr, 0, $zone, $pwTxt, $(if ($pp -gt 0) { "slow $pp%" } else { 'full' }), $ri.FreeMiB
        Write-Host -NoNewline ("`r" + $line.PadRight(100)) -ForegroundColor $color
        Start-Sleep -Seconds 2
    }
}

function Wait-Cool([int]$BelowC) {
    while ($true) {
        $g = if ($HasNvidia) { Get-GpuStats } else { $null }
        if ($g -and $g.TempC -ge 0 -and $g.TempC -lt $BelowC) { Write-Host ''; return }
        if (-not $HasNvidia) { Start-Sleep -Seconds 5; return }
        $t = if ($g) { $g.TempC } else { '?' }
        Write-ThermalJson $t 100 'stopped' $g
        Write-Host -NoNewline ("`rCooling down: GPU {0} C, waiting for < {1} C ...   " -f $t, $BelowC) -ForegroundColor Yellow
        Start-Sleep -Seconds 5
    }
}

# ------------------------------------------------------------------ main
$srv = $null; $planApplied = $false; $exitCode = 0; $script:Gov = $null; $script:GovFailed = $false; $script:GovRestarts = 0
$script:GovStatus = Join-Path $LogsDir 'governor.txt'
if ($Lan -and -not $ServeDir) {
    # Under -Lan the share folder is served (key required) so other PCs can read thermal.json and bench results.
    $ServeDir = Join-Path $LogsDir 'share'
    New-Item -ItemType Directory -Force -Path $ServeDir | Out-Null
}
$govJson = if ($ServeDir) { Join-Path $ServeDir 'thermal.json' } else { '' }
$powerScript = Join-Path $PSScriptRoot 'power-plan.ps1'
$exitAction = if ($RemovePowerPlanOnExit) { 'Remove' } else { 'Restore' }
$exitEvt = Register-EngineEvent -SourceIdentifier PowerShell.Exiting -MessageData @{ Script = $powerScript; Action = $exitAction; Prism = $PrismDir } -Action {
    try {
        Get-Process llama-server -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -and $_.Path.StartsWith($event.MessageData.Prism + '\', [StringComparison]::OrdinalIgnoreCase) } |
            Stop-Process -Force -ErrorAction SilentlyContinue
        & $event.MessageData.Script -Action $event.MessageData.Action | Out-Null
    } catch { }
}

$origTitle = $Host.UI.RawUI.WindowTitle
function Show-Banner([string]$Text, [string]$Color) {
    $bar = '=' * 64
    Write-Host ''; Write-Host $bar -ForegroundColor $Color
    Write-Host ("  " + $Text) -ForegroundColor $Color
    Write-Host $bar -ForegroundColor $Color; Write-Host ''
}

$awake = $false
if ($Lan) {
    # One Windows Yes/No prompt: an admin helper opens the firewall rule now and closes it again as soon as this
    # window is gone (Ctrl+C, X or a crash). It is started from a hidden non-admin PowerShell so this window never
    # waits on the prompt.
    $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
    $lanLog = Join-Path $LogsDir 'lan-session.log'
    $inner = "Start-Process -FilePath '{0}' -Verb RunAs -WindowStyle Hidden -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File','`"{1}`"','-Action','Session','-Port','{2}','-WatchPid','{3}','-LogFile','`"{4}`"')" -f `
        $psExe.Replace("'", "''"), (Join-Path $PSScriptRoot 'lan-access.ps1').Replace("'", "''"), $Port, $PID, $lanLog.Replace("'", "''")
    $enc = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($inner))
    try {
        Start-Process -FilePath $psExe -WindowStyle Hidden -ArgumentList @('-NoProfile', '-EncodedCommand', $enc) | Out-Null
        Write-Note 'Windows will ask "Do you want to allow this app to make changes?" - click Yes to open the port while the AI runs.'
    } catch { Write-Note "Could not ask to open the firewall rule: $($_.Exception.Message)" }
}
try {
    if ($Lan -or $KeepAwake) { $awake = [LlmAwake]::On() }
    $Host.UI.RawUI.WindowTitle = "LLM STARTING - $Profile"
    if (-not $NoPowerPlan) {
        try { & $powerScript -Action Apply -MaxCpuPercent $MaxCpuPercent; $planApplied = ($LASTEXITCODE -eq 0) }
        catch { Write-Note "Power plan not applied ($($_.Exception.Message)). Continuing; use the battery slider for extra cooling." }
    }

    $res = Resolve-AndStart
    $s = $res.S; $srv = $res.Srv

    if ($BenchFile) {
        $out = if ($BenchOut) { $BenchOut } else { Join-Path $LogsDir 'bench-results.csv' }
        Write-Step "Benchmark: $Profile ($BenchFile -> $out)"
        Invoke-Bench -Port $Port -ApiKey $ApiKey -QuestionsFile $BenchFile -OutCsv $out -Label $Profile -ThinkTemp $cfg.ThinkTemp -ThinkPresence $cfg.ThinkPresence -ServerPid $srv.Process.Id
        throw 'BENCH_DONE'
    }
    $where = if ($Lan) { "LAN :$Port" } else { "127.0.0.1:$Port" }
    $Host.UI.RawUI.WindowTitle = "LLM ON - $Profile - $where - close this window or Ctrl+C to turn OFF"
    Show-Banner "LLM SERVER IS ON  ($Profile, $where)$(if ($planApplied) { "  |  power plan: $LlmPlanName" })" 'Green'
    Write-Host ("GPU temperature limits: warn {0} C, stop {1} C, resume below {2} C (card's own max operating temp: {3})" -f $TL.Warn, $TL.Stop, $TL.Resume, $(if ($TL.MaxOperating -gt 0) { "$($TL.MaxOperating) C" } else { 'not reported' })) -ForegroundColor Cyan
    if ($Lan) {
        Write-Host 'Other PCs on your home network (garlic-queue, any OpenAI-compatible client):' -ForegroundColor Cyan
        foreach ($a in (Get-LanAddresses)) {
            Write-Host ("  Base URL       : http://{0}:{1}/v1      ({2}, {3})" -f $a.IP, $Port, $a.Adapter, $a.Category)
        }
        Write-Host "  API key        : the same key (secrets\api.key). Model ID: $($cfg.Alias). Context: $($s.Ctx)"
        Write-Host "  garlic-queue   : base_url = `"http://<IP above>:$Port`"  (no /v1), api_key_env = your key variable"
        Write-Host "  Keep-awake     : $(if ($awake) { 'on while this window is open (closing the lid can still sleep it)' } else { 'could not be set; set Sleep to Never while plugged in' })"
        Write-Host ''
    }
    Write-Host 'Cline -> API Provider: "OpenAI Compatible"   (turn on "Use Compact Prompt")' -ForegroundColor Cyan
    Write-Host "  Base URL       : http://127.0.0.1:$Port/v1"
    Write-Host "  API Key        : contents of $KeyFile   (Get-Content $KeyFile | Set-Clipboard)"
    Write-Host "  Model ID       : $($cfg.Alias)"
    Write-Host "  Context window : $($s.Ctx)"
    Write-Host 'garlic-queue settings.toml' -ForegroundColor Cyan
    Write-Host "  base_url = `"http://127.0.0.1:$Port`"   model = `"`"   api_key_env = `"C_LLM_API_KEY`"   context_tokens = 0"
    Write-Host ('  (key for this terminal only: $env:C_LLM_API_KEY = (Get-Content "' + $KeyFile + '" -Raw).Trim() )')
    $reaSnippet = Join-Path $LlmRoot 'rea\cline-mcp-rea.json'
    if (Test-Path -LiteralPath $reaSnippet) {
        Write-Host "  REA for Cline  : entry in $reaSnippet$(if (-not $ForRea) { '   (start with -ForRea so its tools fit)' })"
    }
    Write-Host "  Logs           : $LogsDir"
    if ($IdleSleepSeconds -gt 0) { Write-Host "  Note: the model unloads after $IdleSleepSeconds s idle; the next request reloads it (-IdleSleepSeconds 0 keeps it loaded)." }
    Write-Host ''

    if ($HasNvidia) {
        $script:Gov = Start-ThermalGovernor -ServerPid $srv.Process.Id -Limits $TL -StatusFile $script:GovStatus
        if (-not $script:Gov) { $script:GovFailed = $true }
        Write-Host ("Thermal governor: above {0} C the AI is slowed gently; hard stop at {1} C." -f $TL.Warn, $TL.Stop) -ForegroundColor Cyan
    } else {
        Write-Host "RAM & Thermal watchdog active (iGPU/CPU mode, max commit $MaxCommitGB GB)." -ForegroundColor Cyan
    }
    while ($true) {
        $why = Watch-Server $srv
        if ($why -eq 'killswitch') {
            Write-Bad '[KILLSWITCH ON] Master Emergency OFF engaged - stopping llama-server immediately.'
            $exitCode = 3; break
        }
        if ($why -eq 'ram-low') {
            Write-Bad 'System free RAM dropped below 600 MB: stopped llama-server cleanly to prevent freeze.'
            $exitCode = 2; break
        }
        if ($why -eq 'blind') {
            Write-Bad 'The GPU temperature could not be read for 10 s: the AI was stopped for safety.'
            $exitCode = 1; break
        }
        if ($why -eq 'battery') {
            Write-Bad 'Unplugged for 30 s: the AI was stopped to protect the battery. Plug in and start again.'
            break
        }
        if ($why -eq 'exited') {
            Write-Bad "llama-server exited unexpectedly (code $($srv.Process.ExitCode)). Last log lines:"
            Get-LogTail $srv 12 | ForEach-Object { Write-Host "    $_" }
            $exitCode = 1; break
        }
        # RED
        Write-Bad "GPU at $($TL.Stop) C or more for 10 s: stopping llama-server (drivers and clocks are never touched)." 
        if ($script:Gov) { [void](Stop-ThermalGovernor -Job $script:Gov -ServerPid $srv.Process.Id -StatusFile $script:GovStatus); $script:Gov = $null }
        Write-ThermalJson (-1) 100 'stopped' $null
        Stop-LlamaServer $srv; $srv = $null
        Wait-Cool $TL.Resume
        if (-not $AutoRelaunch) { Write-Ok "Cooled below $($TL.Resume) C. Start again with -CoolMode when ready."; break }
        $s.UBatch = 64; $s.Threads = 3
        $r = Invoke-Launch $s 'cooldown'
        if (-not $r.Ok) { Show-Failure $r; $exitCode = 1; break }
        $srv = $r.Srv
        if ($HasNvidia -and -not $script:GovFailed) { $script:Gov = Start-ThermalGovernor -ServerPid $srv.Process.Id -Limits $TL -StatusFile $script:GovStatus }
        Write-Ok 'Relaunched in cool-down mode (-ub 64 -t 3).'
    }
} catch {
    if ($_.Exception.Message -eq 'BENCH_DONE') { $exitCode = 0 }
    else { Write-Bad $_.Exception.Message; $exitCode = 1 }
} finally {
    Write-Host ''
    if ($script:Gov) { [void](Stop-ThermalGovernor -Job $script:Gov -ServerPid $(if ($srv) { $srv.Process.Id } else { 0 }) -StatusFile $script:GovStatus); $script:Gov = $null }
    if ($govJson) { Remove-Item -LiteralPath $govJson -Force -ErrorAction SilentlyContinue }
    if ($srv) { Stop-LlamaServer $srv; Write-Ok 'llama-server stopped' }
    foreach ($p in @(Get-OwnServerProcesses)) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
    if ($planApplied) {
        try { & $powerScript -Action $exitAction } catch { Write-Note "Could not restore power plan: $($_.Exception.Message). Run power-plan.ps1 -Action Restore." }
    }
    if ($awake) { [LlmAwake]::Off() }
    if ($exitEvt) { Unregister-Event -SourceIdentifier PowerShell.Exiting -ErrorAction SilentlyContinue }
    if ($transcript) { try { Stop-Transcript | Out-Null } catch { } }
    $ApiKey = $null
    $stillRunning = @(Get-OwnServerProcesses).Count -gt 0
    if ($stillRunning) {
        Show-Banner 'WARNING: llama-server still appears to be running. Run status.ps1.' 'Red'
    } else {
        $planMsg = if ($planApplied) { 'power plan restored' } else { 'power plan was not changed' }
        Show-Banner "LLM SERVER IS OFF  |  GPU released  |  $planMsg" 'Cyan'
    }
    try { $Host.UI.RawUI.WindowTitle = $origTitle } catch { }
}
exit $exitCode
