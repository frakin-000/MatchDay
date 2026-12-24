param([Parameter(Mandatory)][string]$Config, [Parameter(Mandatory)][string]$File)
. "$PSScriptRoot/Cloud-Common.ps1"
Invoke-MatchDayDeployment -Action catalog -Config $Config -File $File
