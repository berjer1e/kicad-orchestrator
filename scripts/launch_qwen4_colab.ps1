param(
    [string[]]$GpuOrder = @("G4", "A100", "L4"),
    [string]$Session = "qwen4",
    [string]$Model = "hf.co/nokeepai/Qwen4-35B-A3B-Unbound-GGUF:Q4_K_M",
    [int]$HealthTimeoutSec = 30
)

$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$remotePyWin = Join-Path $scriptDir "colab_qwen4_remote.py"
$opencodeJson = Join-Path $env:USERPROFILE ".config\opencode\opencode.json"

function Write-Step([string]$Msg, [string]$Color = "Cyan") {
    Write-Host "`n[$((Get-Date).ToString('HH:mm:ss'))] $Msg" -ForegroundColor $Color
}

function Test-EndpointModels([string]$BaseUrl, [int]$TimeoutSec = 10) {
    $modelsUrl = "$($BaseUrl.TrimEnd('/'))/models"
    try {
        $resp = Invoke-RestMethod -Uri $modelsUrl -TimeoutSec $TimeoutSec -ErrorAction Stop
        $ids = @($resp.data | ForEach-Object { $_.id })
        return [pscustomobject]@{ Ok = $true; Models = $ids; Error = $null }
    } catch {
        return [pscustomobject]@{ Ok = $false; Models = @(); Error = $_.Exception.Message }
    }
}

Write-Step "1/5 Preflight checks"
if (-not (Test-Path $remotePyWin)) {
    throw "Missing remote script: $remotePyWin"
}
$remotePyFwd = $remotePyWin -replace '\\', '/'
$remotePyWsl = (& wsl -d Ubuntu -e wslpath -u "$remotePyFwd").Trim()
if ($LASTEXITCODE -ne 0 -or -not $remotePyWsl) {
    throw "WSL2 Ubuntu or wslpath check failed for: $remotePyWin"
}
Write-Host "  [OK] WSL2 path: $remotePyWsl" -ForegroundColor Green

$colabVer = (& wsl -d Ubuntu -e bash -lc "command -v colab && colab version" 2>&1) -join " "
if ($LASTEXITCODE -ne 0) {
    throw "colab CLI check failed in WSL2: $colabVer"
}
Write-Host "  [OK] $colabVer" -ForegroundColor Green

$usageOut = (& wsl -d Ubuntu -e bash -lc "colab usage" 2>&1)
if ($LASTEXITCODE -ne 0) {
    throw "Colab API auth/connectivity check failed:`n$($usageOut -join "`n")"
}
$usageOut | ForEach-Object { Write-Host "  $_" }

if (-not (Test-Path $opencodeJson)) {
    throw "OpenCode config not found: $opencodeJson"
}
$cfg = Get-Content -Path $opencodeJson -Raw | ConvertFrom-Json
if (-not $cfg.provider.colab_qwen) {
    throw "provider.colab_qwen missing in $opencodeJson"
}
Write-Host "  [OK] OpenCode config valid: $opencodeJson" -ForegroundColor Green

$existing = (& wsl -d Ubuntu -e bash -lc "colab sessions" 2>&1) -join "`n"
Write-Host "  Active sessions:`n$existing"

$allocatedGpu = $null
$createdSession = $false

try {
    Write-Step "2/5 Allocating Colab GPU (order: $($GpuOrder -join ' -> '))"
    foreach ($gpu in $GpuOrder) {
        Write-Host "  Trying GPU '$gpu' (timeout 60s)..." -ForegroundColor Yellow
        $createLines = New-Object System.Collections.Generic.List[string]
        & wsl -d Ubuntu -e bash -lc "timeout 60 colab new -s '$Session' --gpu '$gpu'" 2>&1 |
            ForEach-Object {
                $line = "$_"
                $createLines.Add($line)
                Write-Host "    $line"
            }
        $rc = $LASTEXITCODE
        if ($rc -eq 0) {
            $allocatedGpu = $gpu
            $createdSession = $true
            Write-Host "  [OK] Allocated $gpu for session '$Session'" -ForegroundColor Green
            break
        }
        $joined = $createLines -join " "
        if ($rc -eq 124 -or $joined -match "503|capacity|unavailable") {
            Write-Host "  [WARN] $gpu unavailable/timed out, cleaning up & trying next GPU..." -ForegroundColor Yellow
            & wsl -d Ubuntu -e bash -lc "colab stop -s '$Session' >/dev/null 2>&1 || true"
            continue
        }
        throw "Unexpected error allocating $gpu (exit $rc): $joined"
    }

    if (-not $allocatedGpu) {
        throw "No GPU available in order: $($GpuOrder -join ', ')."
    }

    Write-Step "3/5 Bootstrapping Ollama + $Model + cloudflared on $allocatedGpu"
    $baseUrl = $null
    & wsl -d Ubuntu -e bash -lc "colab exec -s '$Session' -f '$remotePyWsl' --timeout 0 --env 'QWEN_MODEL_NAME=$Model'" |
        ForEach-Object {
            Write-Host $_
            if ($_ -match '^OPENCODE_BASE_URL=(https://\S+/v1)$') {
                $baseUrl = $Matches[1]
            }
        }
    if ($LASTEXITCODE -ne 0) {
        throw "Remote setup failed with exit code $LASTEXITCODE."
    }
    if (-not $baseUrl) {
        throw "Remote setup finished without printing OPENCODE_BASE_URL."
    }

    Write-Step "4/5 Verifying tunnel connectivity from Windows ($baseUrl/models)"
    $deadline = (Get-Date).AddSeconds($HealthTimeoutSec)
    $check = $null
    do {
        $check = Test-EndpointModels -BaseUrl $baseUrl -TimeoutSec 8
        if ($check.Ok) { break }
        Write-Host "  Waiting for tunnel... ($($check.Error))" -ForegroundColor DarkGray
        Start-Sleep -Seconds 3
    } while ((Get-Date) -lt $deadline)

    if (-not $check.Ok) {
        throw "Tunnel did not respond within ${HealthTimeoutSec}s: $($check.Error)"
    }
    Write-Host "  [OK] Tunnel LIVE! Models: $($check.Models -join ', ')" -ForegroundColor Green

    Write-Step "5/5 Updating OpenCode config"
    Copy-Item -Path $opencodeJson -Destination "$opencodeJson.bak" -Force
    $cfg.provider.colab_qwen.options.baseURL = $baseUrl
    $modelDisplay = "Qwen4 35B-A3B Unbound (Colab $allocatedGpu)"
    if (-not $cfg.provider.colab_qwen.models.PSObject.Properties[$Model]) {
        $cfg.provider.colab_qwen.models | Add-Member -NotePropertyName $Model -NotePropertyValue ([pscustomobject]@{
            name      = $modelDisplay
            tool_call = $true
            reasoning = $true
            limit     = [pscustomobject]@{ context = 32768; output = 8192 }
        })
    } else {
        $cfg.provider.colab_qwen.models.$Model.name = $modelDisplay
    }
    $cfg.model = "colab_qwen/$Model"
    $cfg | ConvertTo-Json -Depth 12 | Set-Content -Path $opencodeJson -Encoding UTF8
    Write-Host "  [OK] Saved $opencodeJson (backup: $opencodeJson.bak)" -ForegroundColor Green
    Write-Host "  Model: colab_qwen/$Model" -ForegroundColor Green
    Write-Host "  URL:   $baseUrl" -ForegroundColor Green

    while ($true) {
        Write-Host "`n[H] Health check  |  [U] Colab usage  |  [Q] Stop VM & exit" -ForegroundColor Cyan
        $cmd = (Read-Host "Choice").Trim().ToUpper()
        if ($cmd -eq "H") {
            $h = Test-EndpointModels -BaseUrl $baseUrl -TimeoutSec 8
            if ($h.Ok) {
                Write-Host "  [OK] UP -> $($h.Models -join ', ')" -ForegroundColor Green
            } else {
                Write-Host "  [DOWN] $($h.Error)" -ForegroundColor Red
            }
        } elseif ($cmd -eq "U") {
            & wsl -d Ubuntu -e bash -lc "colab usage"
        } elseif ($cmd -eq "Q") {
            break
        }
    }
}
finally {
    if ($createdSession) {
        Write-Step "Stopping Colab session '$Session'" "Yellow"
        & wsl -d Ubuntu -e bash -lc "colab stop -s '$Session' 2>&1 || true; colab usage 2>&1 || true"
    }
    Write-Host "Done." -ForegroundColor Cyan
}
