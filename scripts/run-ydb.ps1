param(
    [int]$Port = 8001,
    [string]$ReplicaId = $env:REPLICA_ID,
    [string]$BackendVersion = $env:BACKEND_VERSION
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$previousDemo = $env:MATCHDAY_DEMO
$previousEndpoint = $env:YDB_ENDPOINT
$previousDatabase = $env:YDB_DATABASE
$previousReplica = $env:REPLICA_ID
$previousVersion = $env:BACKEND_VERSION
Push-Location -LiteralPath $projectRoot
try {
    $env:MATCHDAY_DEMO = '0'
    if (-not $env:YDB_ENDPOINT) { $env:YDB_ENDPOINT = 'grpc://localhost:2136' }
    if (-not $env:YDB_DATABASE) { $env:YDB_DATABASE = '/local' }
    $env:REPLICA_ID = if ($ReplicaId) { $ReplicaId } else { 'A' }
    $env:BACKEND_VERSION = if ($BackendVersion) { $BackendVersion } else { 'dev' }
    Write-Host "Saved schedule: http://127.0.0.1:$Port/"
    & $pythonPath -m uvicorn backend.main:app --host 127.0.0.1 --port $Port
    $serverExit = $LASTEXITCODE
} finally {
    $env:MATCHDAY_DEMO = $previousDemo
    $env:YDB_ENDPOINT = $previousEndpoint
    $env:YDB_DATABASE = $previousDatabase
    $env:REPLICA_ID = $previousReplica
    $env:BACKEND_VERSION = $previousVersion
    Pop-Location
}
exit $serverExit
