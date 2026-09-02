$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'observe_master_identity.py'
$masterReport = Join-Path $projectRoot 'logs\observations\master_state_confirmation_latest.json'
$pointerReport = Join-Path $projectRoot 'logs\observations\master_pointer_latest.json'
$titlesFile = Join-Path $projectRoot 'logs\observations\titles.txt'
$output = Join-Path $projectRoot 'logs\observations\master_identity_latest.json'
$logFile = Join-Path $projectRoot 'logs\observations\run_master_identity.log'

if (-not (Test-Path -LiteralPath $titlesFile)) {
    throw "titles file not found: $titlesFile"
}

# Every address in the source reports belongs to PID 19404.
$rekordbox = Get-Process -Name rekordbox -ErrorAction SilentlyContinue
if (-not $rekordbox -or $rekordbox.Id -ne 19404) {
    throw "rekordbox PID 19404 is gone (found: $($rekordbox.Id)). The observed addresses are void; re-run the discovery chain first."
}

Set-Location -LiteralPath $projectRoot
"=== run_master_identity $(Get-Date -Format o) ===" | Out-File -FilePath $logFile -Encoding utf8

Write-Host "ログ: $logFile"
Write-Host "このウィンドウは閉じないでください。閉じると観測プロセスが即座に落ちます。"
Write-Host ""

# Tee both streams so the run is diagnosable even if this window goes away.
& $pythonExe $observer `
    --master-report $masterReport `
    --pointer-report $pointerReport `
    --titles-file $titlesFile `
    --output $output 2>&1 | Tee-Object -FilePath $logFile -Append
$exitCode = $LASTEXITCODE

"=== exit code: $exitCode ===" | Out-File -FilePath $logFile -Encoding utf8 -Append
if ($exitCode -ne 0) {
    throw "MASTER identity chase failed with exit code $exitCode (log: $logFile)"
}

Write-Host "観測結果を保存しました: $output"
