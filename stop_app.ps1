$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$runtimeDir = Join-Path $projectRoot ".run"

function Stop-ProcessTree([int]$ParentId) {
    $children = Get-CimInstance Win32_Process -Filter "ParentProcessId = $ParentId" -ErrorAction SilentlyContinue
    foreach ($child in $children) {
        Stop-ProcessTree -ParentId $child.ProcessId
    }
    if (Get-Process -Id $ParentId -ErrorAction SilentlyContinue) {
        Stop-Process -Id $ParentId -Force
    }
}

foreach ($name in @("backend", "frontend", "ocr")) {
    $pidFile = Join-Path $runtimeDir "$name.pid"
    if (-not (Test-Path -LiteralPath $pidFile)) { continue }

    $processId = Get-Content -LiteralPath $pidFile -ErrorAction SilentlyContinue
    if ($processId -and (Get-Process -Id $processId -ErrorAction SilentlyContinue)) {
        Stop-ProcessTree -ParentId ([int]$processId)
    }
}

Write-Host "DocuLens has stopped."
