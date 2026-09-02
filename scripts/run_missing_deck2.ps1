$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'observe_missing_deck2.py'
$output = Join-Path $projectRoot 'logs\observations\missing_deck2_latest.json'

Set-Location -LiteralPath $projectRoot
& $pythonExe $observer --output $output
if ($LASTEXITCODE -ne 0) {
    throw "Deck 2 follow-up observation failed with exit code $LASTEXITCODE"
}

Write-Host "観測結果を保存しました: $output"
