$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'observe_track_id.py'
$fingerprints = Join-Path $projectRoot 'logs\observations\fingerprints.json'
$identityReport = Join-Path $projectRoot 'logs\observations\master_identity_latest.json'
$output = Join-Path $projectRoot 'logs\observations\track_id_latest.json'
$logFile = Join-Path $projectRoot 'logs\observations\run_track_id.log'

# Every address in the source report belongs to PID 19404.
$rekordbox = Get-Process -Name rekordbox -ErrorAction SilentlyContinue
if (-not $rekordbox -or $rekordbox.Id -ne 19404) {
    throw "rekordbox PID 19404 is gone (found: $($rekordbox.Id)). The observed addresses are void; re-run the discovery chain first."
}

Set-Location -LiteralPath $projectRoot
"=== run_track_id $(Get-Date -Format o) ===" | Out-File -FilePath $logFile -Encoding utf8

Write-Host "ログ: $logFile"
Write-Host "このウィンドウは閉じないでください。閉じると観測プロセスが即座に落ちます。"
Write-Host ""

& $pythonExe $observer `
    --fingerprints $fingerprints `
    --identity-report $identityReport `
    --output $output 2>&1 | Tee-Object -FilePath $logFile -Append
$exitCode = $LASTEXITCODE

"=== exit code: $exitCode ===" | Out-File -FilePath $logFile -Encoding utf8 -Append
if ($exitCode -ne 0) {
    throw "track-id search failed with exit code $exitCode (log: $logFile)"
}

Write-Host "観測結果を保存しました: $output"
