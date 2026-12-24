param([int]$Port = 8001)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$previousDemo = $env:MATCHDAY_DEMO
$previousEndpoint = $env:YDB_ENDPOINT
$previousDatabase = $env:YDB_DATABASE
Push-Location -LiteralPath $projectRoot
try {
    $env:MATCHDAY_DEMO = '0'
    if (-not $env:YDB_ENDPOINT) { $env:YDB_ENDPOINT = 'grpc://localhost:2136' }
    if (-not $env:YDB_DATABASE) { $env:YDB_DATABASE = '/local' }
    Write-Host "Saved schedule: http://127.0.0.1:$Port/"
    & $pythonPath -m uvicorn backend.main:app --host 127.0.0.1 --port $Port
    $serverExit = $LASTEXITCODE
} finally {
    $env:MATCHDAY_DEMO = $previousDemo
    $env:YDB_ENDPOINT = $previousEndpoint
    $env:YDB_DATABASE = $previousDatabase
    Pop-Location
}
exit $serverExit
