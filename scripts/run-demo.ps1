param([int]$Port = 8000)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw 'Create .venv and install requirements.txt first. See README.md.'
}
$previousDemo = $env:MATCHDAY_DEMO
Push-Location -LiteralPath $projectRoot
try {
    $env:MATCHDAY_DEMO = '1'
    Write-Host "Demo: http://127.0.0.1:$Port/?date=2026-12-19&tz=Asia%2FYekaterinburg"
    & $pythonPath -m uvicorn backend.main:app --host 127.0.0.1 --port $Port
    $serverExit = $LASTEXITCODE
} finally {
    $env:MATCHDAY_DEMO = $previousDemo
    Pop-Location
}
exit $serverExit
