$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = '1'

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'observe_master_pointer.py'
$selfObserver = Join-Path $PSScriptRoot 'observe_self_pointers.py'
$masterReport = Join-Path $projectRoot 'logs\observations\master_state_confirmation_latest.json'
$deckReport = Join-Path $projectRoot 'logs\observations\deck_attribution_pid19404.json'
$deck2Report = Join-Path $projectRoot 'logs\observations\missing_deck2_pid19404.json'
$output = Join-Path $projectRoot 'logs\observations\master_pointer_latest.json'
$selfOutput = Join-Path $projectRoot 'logs\observations\self_pointers_latest.json'

# Every address in the source reports belongs to PID 19404. If rekordbox has been
# restarted the whole chain has to be re-observed, so fail before the operator
# spends eight prompts on addresses that no longer exist.
$rekordbox = Get-Process -Name rekordbox -ErrorAction SilentlyContinue
if (-not $rekordbox -or $rekordbox.Id -ne 19404) {
    throw "rekordbox PID 19404 is gone (found: $($rekordbox.Id)). The observed addresses are void; re-run the discovery chain first."
}

Set-Location -LiteralPath $projectRoot

# The operator is at the keyboard, so take the interactive measurement first and
# let the unattended heap scan run afterwards.
& $pythonExe $observer `
    --master-report $masterReport `
    --deck-report $deckReport `
    --deck2-report $deck2Report `
    --output $output
if ($LASTEXITCODE -ne 0) {
    throw "MASTER pointer classification failed with exit code $LASTEXITCODE"
}
Write-Host "観測結果を保存しました: $output"

Write-Host ""
Write-Host "続けて自己参照スキャンを実行します（操作不要・数秒）..."
& $pythonExe $selfObserver `
    --master-report $masterReport `
    --deck-report $deckReport `
    --deck2-report $deck2Report `
    --output $selfOutput
if ($LASTEXITCODE -ne 0) {
    throw "self-pointer scan failed with exit code $LASTEXITCODE"
}
Write-Host "観測結果を保存しました: $selfOutput"
