$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'observe_deck_filename.py'
$filenames = Join-Path $projectRoot 'logs\observations\filenames.json'
$output = Join-Path $projectRoot 'logs\observations\deck_filename_latest.json'
$logFile = Join-Path $projectRoot 'logs\observations\run_deck_filename.log'

$rekordbox = Get-Process -Name rekordbox -ErrorAction SilentlyContinue
if (-not $rekordbox) {
    throw "rekordbox is not running."
}
Write-Host "rekordbox PID: $($rekordbox.Id)"

Set-Location -LiteralPath $projectRoot
"=== run_deck_filename $(Get-Date -Format o) ===" | Out-File -FilePath $logFile -Encoding utf8

Write-Host "ログ: $logFile"
Write-Host "操作は不要です。両デッキに別々の曲がロードされた状態で実行してください。"
Write-Host ""

& $pythonExe $observer --filenames $filenames --output $output 2>&1 | Tee-Object -FilePath $logFile -Append
$exitCode = $LASTEXITCODE

"=== exit code: $exitCode ===" | Out-File -FilePath $logFile -Encoding utf8 -Append
if ($exitCode -ne 0) {
    throw "deck filename scan failed with exit code $exitCode (log: $logFile)"
}

Write-Host "観測結果を保存しました: $output"
