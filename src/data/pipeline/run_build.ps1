param(
    [string]$Python = 'python',
    [string]$Config = 'configs/electronics.json',
    [string]$Out = 'artifacts/a-electronics-20261209-v1'
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$runtimeDir = Join-Path $PSScriptRoot '.runtime'
New-Item -ItemType Directory -Force $runtimeDir | Out-Null
$env:TEMP = $runtimeDir
$env:TMP = $runtimeDir
$env:SPARK_LOCAL_DIRS = $runtimeDir
$env:SPARK_LOCAL_IP = '127.0.0.1'
$env:PYSPARK_PYTHON = (Get-Command $Python).Source
& $Python -X utf8 -m data_pipeline.build --config $Config --out $Out
exit $LASTEXITCODE
