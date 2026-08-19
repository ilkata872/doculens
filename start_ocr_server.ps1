$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$runtimeDir = Join-Path $projectRoot ".run"
$llamaRoot = Join-Path $projectRoot "runtime\llama"
$modelDir = Join-Path $projectRoot "models\deepseek-ocr-2"
$modelPath = Join-Path $modelDir "deepseek-ocr-2-Q4_K_M.gguf"
$projectorPath = Join-Path $modelDir "mmproj-deepseek-ocr-2-q8_0.gguf"
$pidFile = Join-Path $runtimeDir "ocr.pid"
$healthUrl = "http://127.0.0.1:8080/health"

New-Item -ItemType Directory -Path $runtimeDir -Force | Out-Null

try {
    $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
    if ($health.status -eq "ok") {
        Write-Host "DeepSeek OCR is already running on port 8080."
        exit 0
    }
} catch {
    # No server is listening yet; start the project-owned instance below.
}

$server = Get-ChildItem -LiteralPath $llamaRoot -Recurse -Filter "llama-server.exe" -File -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $server) {
    throw "llama-server.exe was not found under $llamaRoot"
}
if (-not (Test-Path -LiteralPath $modelPath)) {
    throw "DeepSeek OCR model was not found: $modelPath"
}
if (-not (Test-Path -LiteralPath $projectorPath)) {
    throw "DeepSeek OCR vision projector was not found: $projectorPath"
}

$runtimeDirectories = @($server.DirectoryName) + @(
    Get-ChildItem -LiteralPath $llamaRoot -Directory -Recurse |
        Select-Object -ExpandProperty FullName
)
$env:Path = ($runtimeDirectories -join ";") + ";" + $env:Path

$ocrOut = Join-Path $runtimeDir "ocr.log"
$ocrErr = Join-Path $runtimeDir "ocr-error.log"
$arguments = @(
    "--model", $modelPath,
    "--mmproj", $projectorPath,
    "--alias", "deepseek-ocr-2",
    "--host", "127.0.0.1",
    "--port", "8080",
    "--ctx-size", "4096",
    "--parallel", "1",
    "--n-gpu-layers", "99",
    "--mmproj-offload",
    "--flash-attn", "off",
    "--no-warmup",
    "--chat-template", "deepseek-ocr",
    "--no-jinja",
    "--temp", "0",
    "--dry-multiplier", "0.8",
    "--dry-base", "1.75",
    "--dry-allowed-length", "2",
    "--dry-penalty-last-n", "4096",
    "--repeat-penalty", "1.1",
    "--predict", "2048"
)

Write-Host "Starting DeepSeek OCR. Initial model loading can take a minute..."
$ocr = Start-Process -FilePath $server.FullName `
    -ArgumentList $arguments `
    -WorkingDirectory $projectRoot `
    -RedirectStandardOutput $ocrOut `
    -RedirectStandardError $ocrErr `
    -WindowStyle Hidden `
    -PassThru
$ocr.Id | Set-Content -LiteralPath $pidFile

for ($attempt = 0; $attempt -lt 120; $attempt++) {
    if ($ocr.HasExited) {
        $details = Get-Content -LiteralPath $ocrErr -Tail 25 -ErrorAction SilentlyContinue
        throw "DeepSeek OCR stopped while loading.`n$details"
    }
    try {
        $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
        if ($health.status -eq "ok") {
            Write-Host "DeepSeek OCR is ready."
            exit 0
        }
    } catch {
        Start-Sleep -Seconds 1
    }
}

Stop-Process -Id $ocr.Id -Force -ErrorAction SilentlyContinue
throw "DeepSeek OCR did not become ready within two minutes. See $ocrErr"
