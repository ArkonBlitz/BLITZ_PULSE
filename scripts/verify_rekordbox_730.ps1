# Launch once with admin rights. Each pass uses a separate rekordbox process.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$Verifier = Join-Path $PSScriptRoot "verify_master_provider.py"
$Run = Join-Path $Root ("build\verify_730\" + (Get-Date -Format "yyyyMMdd_HHmmss"))
$Previous = $null
foreach ($Pass in 1,2) {
    if ($Pass -eq 2) {
        Write-Host "1回目の測定が完了しました。ここでrekordboxを終了し、7.3.0を起動し直してください。"
    }
    do {
        Read-Host "7.3.0の左右に1曲ずつロードし、両方停止、左MASTERにしてEnter"
        $Processes = @(Get-Process -Name rekordbox -ErrorAction SilentlyContinue)
        $Ready = $Processes.Count -eq 1 -and $Processes[0].Id -ne $Previous -and
                 $Processes[0].ProductVersion -match '^7\.3\.0(\.|$)'
        if (-not $Ready) { Write-Host "新しい7.3.0のプロセスを1つだけ起動してください。" }
    } until ($Ready)
    $Previous = $Processes[0].Id
    $Report = Join-Path $Run "pass$Pass.json"
    Write-Host "保存先 $Report"
    & $Python -X utf8 $Verifier --test-version 7.3.0 --output $Report
    if ($LASTEXITCODE -ne 0) { throw "検証を中断しました。結果を確認してください。" }
    $Result = Get-Content -LiteralPath $Report -Raw | ConvertFrom-Json
    if ($Result.discovery.pid -ne $Previous) { throw "測定中にプロセスが変わりました。再測定が必要です。" }
}
Write-Host "測定完了。結果の確認後にレイアウトの採否を判断します。"
