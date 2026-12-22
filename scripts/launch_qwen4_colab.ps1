param(
    [string]$Gpu = "G4",
    [string]$Session = "qwen4",
    [string]$Model = "hf.co/nokeepai/Qwen4-35B-A3B-Unbound-GGUF:Q4_K_M"
)

$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$remotePyWin = Join-Path $scriptDir "colab_qwen4_remote.py"
$opencodeJson = Join-Path $env:USERPROFILE ".config\opencode\opencode.json"

$remotePyFwd = $remotePyWin -replace '\\', '/'
$remotePyWsl = (& wsl -d Ubuntu -e wslpath -u "$remotePyFwd").Trim()
if (-not $remotePyWsl) {
    throw "Failed to translate path to WSL: $remotePyWin"
}

Write-Host "=== Starting Colab $Gpu session '$Session' ===" -ForegroundColor Cyan
Write-Host "Model: $Model"
Write-Host "Press Ctrl+C at any time to stop and release the Colab VM." -ForegroundColor Yellow

try {
    & wsl -d Ubuntu -e bash -lc "colab new -s '$Session' --gpu '$Gpu'"
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create Colab session '$Session' on GPU '$Gpu'."
    }

    $baseUrl = $null
    & wsl -d Ubuntu -e bash -lc "colab exec -s '$Session' -f '$remotePyWsl' --timeout 0 --env 'QWEN_MODEL_NAME=$Model'" |
        ForEach-Object {
            Write-Host $_
            if ($_ -match '^OPENCODE_BASE_URL=(https://\S+/v1)$') {
                $baseUrl = $Matches[1]
            }
        }
    if ($LASTEXITCODE -ne 0) {
        throw "Remote setup exited with code $LASTEXITCODE."
    }

    if ($baseUrl -and (Test-Path $opencodeJson)) {
        $cfg = Get-Content -Path $opencodeJson -Raw | ConvertFrom-Json
        if (-not $cfg.provider.colab_qwen) {
            throw "provider.colab_qwen not found in $opencodeJson"
        }
        $cfg.provider.colab_qwen.options.baseURL = $baseUrl
        if (-not $cfg.provider.colab_qwen.models.PSObject.Properties[$Model]) {
            $cfg.provider.colab_qwen.models | Add-Member -NotePropertyName $Model -NotePropertyValue ([pscustomobject]@{
                name      = "Qwen4 35B-A3B Unbound (Colab $Gpu)"
                tool_call = $true
                reasoning = $true
                limit     = [pscustomobject]@{
                    context = 32768
                    output  = 8192
                }
            })
        }
        $cfg.model = "colab_qwen/$Model"
        $cfg | ConvertTo-Json -Depth 12 | Set-Content -Path $opencodeJson -Encoding UTF8
        Write-Host "`nUpdated $opencodeJson -> $baseUrl (model: colab_qwen/$Model)" -ForegroundColor Green
        Write-Host "Open/restart OpenCode Desktop to start using it!" -ForegroundColor Green
    }

    Write-Host "`n=== Server is LIVE on $Gpu ===" -ForegroundColor Green
    [void](Read-Host "Press ENTER (or Ctrl+C) to STOP the Colab VM and stop billing")
}
finally {
    Write-Host "`n=== Stopping Colab session '$Session' ===" -ForegroundColor Yellow
    & wsl -d Ubuntu -e bash -lc "colab stop -s '$Session' 2>&1 || true; colab usage 2>&1 || true"
    Write-Host "Done." -ForegroundColor Cyan
}
