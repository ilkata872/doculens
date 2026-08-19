$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$runtimeDir = Join-Path $projectRoot ".run"
$venvDir = Join-Path $projectRoot ".venv"
$pythonExe = Join-Path $venvDir "Scripts\python.exe"
$frontendDir = Join-Path $projectRoot "frontend"

New-Item -ItemType Directory -Path $runtimeDir -Force | Out-Null

& (Join-Path $projectRoot "start_ocr_server.ps1")
if ($LASTEXITCODE -ne 0) {
    throw "The DeepSeek OCR server could not be started."
}

if (-not (Test-Path -LiteralPath $pythonExe)) {
    Write-Host "Preparing DocuLens for first use..."
    python -m venv $venvDir
    & $pythonExe -m pip install --quiet --disable-pip-version-check -r (Join-Path $projectRoot "requirements.txt")
}

if (-not (Test-Path -LiteralPath (Join-Path $frontendDir "node_modules"))) {
    Push-Location $frontendDir
    try { npm install --no-audit --no-fund } finally { Pop-Location }
}

$backendOut = Join-Path $runtimeDir "backend.log"
$backendErr = Join-Path $runtimeDir "backend-error.log"
$frontendOut = Join-Path $runtimeDir "frontend.log"
$frontendErr = Join-Path $runtimeDir "frontend-error.log"

$backend = Start-Process -FilePath $pythonExe `
    -ArgumentList @("server.py", "--host", "127.0.0.1", "--port", "8001") `
    -WorkingDirectory $projectRoot `
    -RedirectStandardOutput $backendOut `
    -RedirectStandardError $backendErr `
    -WindowStyle Hidden `
    -PassThru

$frontend = Start-Process -FilePath "npm.cmd" `
    -ArgumentList @("run", "dev") `
    -WorkingDirectory $frontendDir `
    -RedirectStandardOutput $frontendOut `
    -RedirectStandardError $frontendErr `
    -WindowStyle Hidden `
    -PassThru

$backend.Id | Set-Content (Join-Path $runtimeDir "backend.pid")
$frontend.Id | Set-Content (Join-Path $runtimeDir "frontend.pid")

for ($attempt = 0; $attempt -lt 30; $attempt++) {
    try {
        $response = Invoke-WebRequest -Uri "http://localhost:3000" -UseBasicParsing -TimeoutSec 1
        if ($response.StatusCode -eq 200) { break }
    } catch {
        Start-Sleep -Milliseconds 500
    }
}

Start-Process "http://localhost:3000"
Write-Host "DocuLens is open with DeepSeek OCR. Run .\stop_app.ps1 when you are finished."
