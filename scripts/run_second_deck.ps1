$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'observe_second_deck.py'
$output = Join-Path $projectRoot 'logs\observations\second_deck_latest.json'
$logFile = Join-Path $projectRoot 'logs\observations\run_second_deck.log'

# Discovery runs from rules in whatever process is up; no address is carried in.
$rekordbox = Get-Process -Name rekordbox -ErrorAction SilentlyContinue
if (-not $rekordbox) {
    throw "rekordbox is not running."
}
Write-Host "rekordbox PID: $($rekordbox.Id)"

Set-Location -LiteralPath $projectRoot
"=== run_second_deck $(Get-Date -Format o) ===" | Out-File -FilePath $logFile -Encoding utf8

Write-Host "ログ: $logFile"
Write-Host "このウィンドウは閉じないでください。"
Write-Host "探索のあと、両方のデッキを再生する操作が1回あります。"
Write-Host ""

& $pythonExe $observer --output $output 2>&1 | Tee-Object -FilePath $logFile -Append
$exitCode = $LASTEXITCODE

"=== exit code: $exitCode ===" | Out-File -FilePath $logFile -Encoding utf8 -Append
if ($exitCode -ne 0) {
    throw "second deck search failed with exit code $exitCode (log: $logFile)"
}

Write-Host "観測結果を保存しました: $output"
