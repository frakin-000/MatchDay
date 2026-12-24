param([Parameter(Mandatory)][string]$Config)
. "$PSScriptRoot/Cloud-Common.ps1"
Invoke-MatchDayDeployment -Action all -Config $Config
