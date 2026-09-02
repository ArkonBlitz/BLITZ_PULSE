$ErrorActionPreference = "Stop"
$Root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$Python = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Python environment not found: $Python"
}

$listeners = Get-NetTCPConnection -State Listen -LocalPort 8765,8766 -ErrorAction SilentlyContinue
foreach ($listener in $listeners) {
    # The targets are resolved directly from BLITZ PULSE's two fixed localhost listening ports.
    # Elevated Python command lines are hidden from WMI on some Windows configurations.
    Stop-Process -Id $listener.OwningProcess -Force
}

$deadline = (Get-Date).AddSeconds(10)
do {
    Start-Sleep -Milliseconds 250
    $remaining = Get-NetTCPConnection -State Listen -LocalPort 8765,8766 -ErrorAction SilentlyContinue
} while ($remaining -and (Get-Date) -lt $deadline)

if ($remaining) {
    throw "BLITZ PULSE ports did not close cleanly"
}

$env:PYTHONUTF8 = "1"
Start-Process -FilePath $Python -ArgumentList @("-m", "server.launcher") -WorkingDirectory $Root -WindowStyle Hidden
