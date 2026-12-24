Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
function Invoke-MatchDayDeployment {
    param([string]$Action, [string]$Config, [string]$File = '')
    $projectRoot = Split-Path $PSScriptRoot -Parent
    $pythonPath = Join-Path $projectRoot '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $pythonPath)) { $pythonPath = 'python' }
    $configPath = (Resolve-Path -LiteralPath $Config).Path
    $commandArgs = @('-m', 'scripts.cloud', $Action, '--config', $configPath)
    if ($File) { $commandArgs += @('--file', (Resolve-Path -LiteralPath $File).Path) }
    Push-Location $projectRoot
    try {
        & $pythonPath @commandArgs
        if ($LASTEXITCODE -ne 0) { throw "MatchDay step '$Action' failed with exit $LASTEXITCODE" }
    } finally { Pop-Location }
}
