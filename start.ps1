param(
    [switch]$Train,
    [string]$Csv,
    [int]$Port = 8787
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (Test-Path -LiteralPath .deps) {
    $env:PYTHONPATH = (Resolve-Path -LiteralPath .deps).Path
}
if ($Train -or -not (Test-Path -LiteralPath output/measurements.sqlite3)) {
    $csvArguments = @()
    if ($Csv) { $csvArguments = @('--csv', $Csv) }
    python -X utf8 pipeline.py @csvArguments
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
if ($Train -or -not (Test-Path -LiteralPath output/best.pt) -or -not (Test-Path -LiteralPath output/evaluation.json)) {
    python -X utf8 modeling.py
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
python -X utf8 app.py --port $Port
exit $LASTEXITCODE
