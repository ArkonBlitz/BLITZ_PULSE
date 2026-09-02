$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'observe_owner_fields.py'
$source = Join-Path $projectRoot 'logs\observations\deck_attribution_latest.json'
$output = Join-Path $projectRoot 'logs\observations\owner_fields_latest.json'

if (Test-Path -LiteralPath $output) {
    $previous = Get-Content -LiteralPath $output -Raw | ConvertFrom-Json
    $previousPid = if ($previous.comparison.pid) {
        $previous.comparison.pid
    } elseif ($previous.comparisons.Count -gt 0) {
        $previous.comparisons[0].comparison.pid
    }
    if ($previousPid) {
        $archive = Join-Path $projectRoot "logs\observations\owner_fields_pid$previousPid.json"
        Copy-Item -LiteralPath $output -Destination $archive -Force
    }
}

Set-Location -LiteralPath $projectRoot
& $pythonExe $observer --source $source --output $output
if ($LASTEXITCODE -ne 0) {
    throw "Owner field observation failed with exit code $LASTEXITCODE"
}

Write-Host "静的フィールド観測を保存しました: $output"
