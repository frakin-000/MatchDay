# Restarts only this project's local YDB. Does not remove its volume.
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$previousPrefix = $env:YDB_TABLE_PREFIX
$previousEndpoint = $env:YDB_ENDPOINT
$previousDatabase = $env:YDB_DATABASE
Push-Location -LiteralPath $projectRoot
function Invoke-DbPython {
    param([string[]]$Arguments)
    & $pythonPath @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Database check failed: $Arguments" }
}
try {
    $env:YDB_ENDPOINT = 'grpc://localhost:2136'
    $env:YDB_DATABASE = '/local'
    $env:YDB_TABLE_PREFIX = 'verify_' + [guid]::NewGuid().ToString('N')
    Write-Host "Isolated verification namespace: $env:YDB_TABLE_PREFIX"
    Invoke-DbPython -Arguments @('-m', 'db.manage', 'schema')
    Invoke-DbPython -Arguments @('-m', 'data.import_schedule', '--fixture', 'data/fixtures/storage-matches.json', '--league', 'PL', '--league', 'BL1')
    Invoke-DbPython -Arguments @('-m', 'data.import_schedule', '--fixture', 'data/fixtures/storage-matches.json', '--league', 'PL', '--league', 'BL1')
    Invoke-DbPython -Arguments @('-m', 'db.manage', 'catalog', '--file', 'data/fixtures/broadcasts.ru.json')
    $before = (Invoke-DbPython -Arguments @('-m', 'db.manage', 'stats')) -join "`n"
    docker compose restart ydb
    if ($LASTEXITCODE -ne 0) { throw 'Could not restart local YDB' }
    $ready = $false
    for ($attemptNumber = 0; $attemptNumber -lt 12; $attemptNumber++) {
        & $pythonPath -m db.manage ping 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $ready = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'Local YDB did not recover after restart' }
    $after = (Invoke-DbPython -Arguments @('-m', 'db.manage', 'stats')) -join "`n"
    if ($before -cne $after) { throw "Counts changed across restart: $before -> $after" }
    # This API read resolves the stored direct link by primary key as well as guide data.
    Invoke-DbPython -Arguments @('-c', 'from db.ydb_store import YdbSchedule,YdbSettings; from backend.main import utc_day_range; r=YdbSchedule(YdbSettings.from_env()); data=r.read_schedule(*utc_day_range("2026-12-19","Asia/Yekaterinburg"),("PL","BL1")); assert len(data[0])==4; assert data[3][12345]["kind"]=="match"; assert data[3][12346]["kind"]=="guide"; r.close(); print("Persistence and links OK")')
    Write-Host "Before and after: $after"
} finally {
    $env:YDB_TABLE_PREFIX = $previousPrefix
    $env:YDB_ENDPOINT = $previousEndpoint
    $env:YDB_DATABASE = $previousDatabase
    Pop-Location
}
