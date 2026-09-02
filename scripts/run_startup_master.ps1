$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'observe_startup_master.py'
$output = Join-Path $projectRoot 'logs\observations\startup_master_latest.json'
$logFile = Join-Path $projectRoot 'logs\observations\run_startup_master.log'

# No address is carried in from an earlier session, so any running rekordbox
# will do; the script pins whichever process it finds on its first pass.
$rekordbox = Get-Process -Name rekordbox -ErrorAction SilentlyContinue
if (-not $rekordbox) {
    throw "rekordbox is not running."
}
Write-Host "rekordbox PID: $($rekordbox.Id)"

Set-Location -LiteralPath $projectRoot
"=== run_startup_master $(Get-Date -Format o) ===" | Out-File -FilePath $logFile -Encoding utf8

Write-Host "ログ: $logFile"
Write-Host "このウィンドウは閉じないでください。閉じると観測プロセスが即座に落ちます。"
Write-Host "両デッキに曲をロードした状態にしてから始めてください。"
Write-Host ""

& $pythonExe $observer --output $output 2>&1 | Tee-Object -FilePath $logFile -Append
$exitCode = $LASTEXITCODE

"=== exit code: $exitCode ===" | Out-File -FilePath $logFile -Encoding utf8 -Append
if ($exitCode -ne 0) {
    throw "startup discovery failed with exit code $exitCode (log: $logFile)"
}

Write-Host "観測結果を保存しました: $output"
