$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'verify_master_provider.py'
$output = Join-Path $projectRoot 'logs\observations\verify_master_latest.json'
$logFile = Join-Path $projectRoot 'logs\observations\run_verify_master.log'

# No address is carried in: the provider discovers from rules in this process.
$rekordbox = Get-Process -Name rekordbox -ErrorAction SilentlyContinue
if (-not $rekordbox) {
    throw "rekordbox is not running."
}
Write-Host "rekordbox PID: $($rekordbox.Id)"

Set-Location -LiteralPath $projectRoot
"=== run_verify_master $(Get-Date -Format o) ===" | Out-File -FilePath $logFile -Encoding utf8

Write-Host "ログ: $logFile"
Write-Host "このウィンドウは閉じないでください。"
Write-Host "両デッキに曲をロードした状態で始めてください。途中で再生・停止・MASTER切替を行います。"
Write-Host ""

& $pythonExe $observer --output $output 2>&1 | Tee-Object -FilePath $logFile -Append
$exitCode = $LASTEXITCODE

"=== exit code: $exitCode ===" | Out-File -FilePath $logFile -Encoding utf8 -Append
if ($exitCode -ne 0) {
    throw "master provider verification failed with exit code $exitCode (log: $logFile)"
}

Write-Host "観測結果を保存しました: $output"
