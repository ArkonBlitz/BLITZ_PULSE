$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'observe_master_state.py'
$deckReport = Join-Path $projectRoot 'logs\observations\deck_attribution_pid19404.json'
$deck2Report = Join-Path $projectRoot 'logs\observations\missing_deck2_pid19404.json'
$confirmationSource = Join-Path $projectRoot 'logs\observations\master_state_pid19404_initial.json'
$output = Join-Path $projectRoot 'logs\observations\master_state_confirmation_latest.json'

Set-Location -LiteralPath $projectRoot
& $pythonExe $observer `
    --deck-report $deckReport `
    --deck2-report $deck2Report `
    --confirmation-source $confirmationSource `
    --output $output
if ($LASTEXITCODE -ne 0) {
    throw "MASTER confirmation failed with exit code $LASTEXITCODE"
}

Write-Host "観測結果を保存しました: $output"
