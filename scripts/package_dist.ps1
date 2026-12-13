<#
  BLITZ PULSE 配布パッケージ生成スクリプト
  --------------------------------------
  「身内配布」用のクリーンな zip を dist\ に生成します。
  あなたのローカル作業環境（.env / config.yaml / 動画など）は
  一切変更しません。ホワイトリスト方式で「配布に必要なものだけ」を集めます。

  除外されるもの（意図的に配布物へ含めない）:
    - 秘密情報:  .env, config.yaml
    - 個人データ: mapping.json / blacklist.json（同梱しない。上書き展開で
                  利用者のマッピングを消さないため。無ければ初回保存時に作られる）,
                  videos\*, assets\*, data\*.db, logs\, output\*.txt, backup\
    - 開発用外部資料: tools\（配布物には含めない）, data\, *.log
    - 外部実行ファイル: *.exe / *.dll
    - 生成物:    __pycache__, *.pyc, .venv, .git, .claude

  クリーンルーム検査:
    第三者製ツールに由来する記述・オフセットが残っていないか、stage の
    テキストを内容まで走査して検出します。1件でも見つかれば packaging を中止します。

  使い方:  PowerShell で  ->  .\scripts\package_dist.ps1
#>

param(
    # What this bundle is for. It contains both start.bat and start.command and
    # runs from source on either platform, but the Windows deliverable is the
    # frozen EXE from package_portable.ps1 — so in practice this is the macOS
    # route, and the name says so rather than "Win", which read as the wrong
    # platform to a Mac tester.
    [string]$Version = "Mac1.0.0a"
)

$ErrorActionPreference = "Stop"
$Root  = Split-Path -Parent $PSScriptRoot          # E:\AutoVJ
$Stamp = Get-Date -Format "yyyyMMdd"
$Name  = "BLITZ_PULSE_${Version}_rekordbox7.2.18_7.3.0-MASTER_${Stamp}"
$Dist  = Join-Path $Root "dist"
$Stage = Join-Path $Dist $Name

# Verify the resolved target before removing any previous staged directory.
$Stage = [System.IO.Path]::GetFullPath($Stage)
$distBoundary = [System.IO.Path]::GetFullPath($Dist).TrimEnd('\') + '\'
if ($Version -notmatch '^[A-Za-z0-9_.-]+$' -or
    -not $Stage.StartsWith($distBoundary, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "unsafe package version or staging path"
}
if ((Test-Path -LiteralPath $Stage) -and
    ((Get-Item -LiteralPath $Stage).Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
    throw "refusing to replace a linked staging directory"
}

Write-Host "BLITZ PULSE package builder" -ForegroundColor Cyan
Write-Host "  source : $Root"
Write-Host "  output : $Dist\$Name.zip`n"

# --- クリーンな stage を作り直す ---
if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
New-Item -ItemType Directory -Path $Stage -Force | Out-Null

# --- 1) そのままコピーする単体ファイル（存在するもののみ） ---
$files = @(
    "README.md", "LICENSE", "THIRD_PARTY_NOTICES.md",
    "requirements.txt", "config.example.yaml", ".env.example",
    "setup.bat", "start.bat",
    "setup.command", "start.command", "build_mac.command", "mac_main.py",
    "requirements-build.txt",
    ".gitignore"
)
foreach ($f in $files) {
    $src = Join-Path $Root $f
    if (Test-Path $src) { Copy-Item $src -Destination (Join-Path $Stage $f) }
    else { Write-Host "  (skip, not found) $f" -ForegroundColor DarkYellow }
}

# Only ship public guides and reference material, not internal working notes.
$docs = Join-Path $Stage "docs"
New-Item -ItemType Directory -Path $docs | Out-Null
foreach ($guide in @(
    "README.md", "SETUP.md", "ADVANCED.md", "ARCHITECTURE.md", "REKORDBOX_BRIDGE_REPORT.md",
    "Readme_Portable.txt", "Readme_Mac_App.txt", "MAC_MASTER_REVIEW.md", "Readme_Master_Screen.txt"
)) {
    Copy-Item -LiteralPath (Join-Path $Root "docs/$guide") -Destination $docs
}

# --- 2) コード一式（__pycache__ を除いて再帰コピー） ---
foreach ($d in @("server", "bridge", "scripts", "tests")) {
    $src = Join-Path $Root $d
    if (-not (Test-Path $src)) { continue }
    Copy-Item $src -Destination (Join-Path $Stage $d) -Recurse
}
# コピー後に生成物を除去
Get-ChildItem $Stage -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force
Get-ChildItem $Stage -Recurse -Include "*.pyc", "*.pyo" -ErrorAction SilentlyContinue |
    Remove-Item -Force

# --- 3) 空のデータ置き場（個人データは入れない） ---
# mapping.json / blacklist.json は同梱しない。空テンプレを同梱すると、新しい版を
# 既存フォルダへ上書き展開したときに利用者のマッピングが `{}` で消える。
# どちらも存在しなければ空として読み、保存時に自動生成される
# （server\matching\mapping_store.py / blacklist.py）。
foreach ($d in @("videos", "assets", "data", "logs", "output")) {
    $p = Join-Path $Stage $d
    New-Item -ItemType Directory -Path $p -Force | Out-Null
    New-Item -ItemType File -Path (Join-Path $p ".gitkeep") -Force | Out-Null
}

# --- 4a) 秘密・外部ツール・外部実行ファイルが紛れ込んでいないか最終チェック ---
# 利用者が育てるファイルを配布物に入れてはいけない。中身が空でも、上書き展開で
# 既存のマッピングを消してしまう（2026-09-02 実報告）。
$leaks = Get-ChildItem $Stage -Recurse -File -Force |
    Where-Object {
        $_.Name -in @(".env", "config.yaml", "mapping.json", "blacklist.json") -or
        $_.Extension -in @(".db", ".log", ".exe", ".dll") -or
        $_.FullName -match '[\\/]tools[\\/]'
    }
if ($leaks) {
    Write-Host "`n[ABORT] 配布してはいけないファイルが stage に混入しています:" -ForegroundColor Red
    $leaks | ForEach-Object { Write-Host "   $($_.FullName)" -ForegroundColor Red }
    throw "packaging aborted"
}

# --- 4b) クリーンルーム検査: 第三者ツール由来の記述が残っていないか内容を走査 ---
# 配布物は独自クリーンルーム実装であり、第三者製ツールの名前・入手先・
# オフセット定義が残っていてはいけない。
# 'offsets' 単体は "block offsets" のような一般語と衝突するのでパス形式でのみ検出する。
$forbidden = @('rkbx', 'grufkork', '3gg\.se', 'osc\.destination', '[\\/]offsets')
$textLike = @(".py", ".md", ".txt", ".yaml", ".yml", ".json", ".bat", ".ps1", ".js", ".mjs", ".css", ".html", ".cfg", ".command", ".spec")
$tainted = @()
foreach ($file in Get-ChildItem $Stage -Recurse -File -Force) {
    if ($file.Extension -notin $textLike) { continue }
    # 検査スクリプト自身はパターン定義を含むので対象外。package_portable.ps1 も
    # 後から同じ検査を持つようになり、そのパターン定義でここに引っかかっていた。
    # 除外するのはこの2本だけ。拡張子での一括除外にはしない
    # （それでは本来検出すべき .ps1 まで素通りする）。
    if ($file.Name -in @("package_dist.ps1", "package_portable.ps1")) { continue }
    $hits = Select-String -LiteralPath $file.FullName -Pattern $forbidden -AllMatches -ErrorAction SilentlyContinue
    foreach ($hit in $hits) {
        $tainted += [pscustomobject]@{
            File = $file.FullName.Substring($Stage.Length + 1)
            Line = $hit.LineNumber
            Text = $hit.Line.Trim()
        }
    }
}
if ($tainted) {
    Write-Host "`n[ABORT] クリーンルーム違反: 第三者ツール由来の記述が残っています:" -ForegroundColor Red
    $tainted | ForEach-Object { Write-Host "   $($_.File):$($_.Line)  $($_.Text)" -ForegroundColor Red }
    throw "packaging aborted (clean-room check failed)"
}
Write-Host "  clean-room check: OK (第三者ツール由来の記述なし)" -ForegroundColor DarkGreen

# --- 4c) macOS 用スクリプトの改行コード検査 ---
# CRLF や BOG が混ざった .command は macOS で
#   "bad interpreter: /bin/bash^M"
# としか出ず、原因が分かりません。zip に入れる前にここで落とします。
# ループ変数に $name は使わないこと。PowerShell の変数は大文字小文字を区別しないため、
# zip 名を持つ $Name を上書きしてしまう。
foreach ($script in @("setup.command", "start.command", "build_mac.command")) {
    $path = Join-Path $Stage $script
    if (-not (Test-Path $path)) { throw "packaging aborted: $script が stage にありません" }
    $bytes = [System.IO.File]::ReadAllBytes($path)
    if ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) {
        throw "packaging aborted: $script に BOM があります（macOSで実行できません）"
    }
    for ($i = 0; $i -lt $bytes.Length - 1; $i++) {
        if ($bytes[$i] -eq 13 -and $bytes[$i + 1] -eq 10) {
            throw "packaging aborted: $script が CRLF 改行です（macOSで実行できません）"
        }
    }
}
Write-Host "  macOS script check: OK (LF改行・BOMなし)" -ForegroundColor DarkGreen

# --- 4d) Windows batch が ASCII のみか検査 ---
# cmd.exe はバッチをブロック単位で読むため、UTF-8のマルチバイト文字が境界に
# またがると行が途中で切れ、残りが別コマンドとして実行される
#   'ドレスを表示します。' is not recognized as an internal or external command
# どの行が壊れるかはバイト位置次第なので、編集のたびに別の場所で再発する。
foreach ($batchName in @("start.bat", "setup.bat")) {
    $batchPath = Join-Path $Stage $batchName
    $nonAscii = [System.IO.File]::ReadAllBytes($batchPath) | Where-Object { $_ -gt 0x7F }
    if ($nonAscii) {
        throw "packaging aborted: $batchName に非ASCII文字があります（cmd.exeが行を分断します）"
    }
}
Write-Host "  Windows batch check: OK (ASCIIのみ)" -ForegroundColor DarkGreen

# --- 4e) 配布用 config.example.yaml の構文検査 ---
# setup.bat はこのファイルを config.yaml へコピーする。壊れたYAMLを配布すると
# セットアップ自体は完了しても start.bat が起動直後に落ちるため、ZIP化前に止める。
$venvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    throw "packaging aborted: YAML検査用の .venv\Scripts\python.exe がありません"
}
$env:BLITZ_CONFIG_CHECK_PATH = Join-Path $Stage "config.example.yaml"
try {
    & $venvPython -c "import os, pathlib, yaml; data = yaml.safe_load(pathlib.Path(os.environ['BLITZ_CONFIG_CHECK_PATH']).read_text(encoding='utf-8')); assert isinstance(data, dict) and isinstance(data.get('youtube'), dict)"
    if ($LASTEXITCODE -ne 0) {
        throw "packaging aborted: config.example.yaml が有効なYAMLではありません"
    }
}
finally {
    Remove-Item Env:BLITZ_CONFIG_CHECK_PATH -ErrorAction SilentlyContinue
}
Write-Host "  config.example.yaml check: OK" -ForegroundColor DarkGreen

# --- 5) zip 化 ---
$Zip = Join-Path $Dist "$Name.zip"
if (Test-Path $Zip) { Remove-Item $Zip -Force }
Compress-Archive -Path (Join-Path $Stage "*") -DestinationPath $Zip -Force

$sizeMB = [math]::Round((Get-Item $Zip).Length / 1MB, 2)
Write-Host "`n[OK] 配布パッケージを作成しました:" -ForegroundColor Green
Write-Host "   $Zip  ($sizeMB MB)"
if ($Version -match 'AppBuild') {
    Write-Host "`nMacでビルドする方へ:" -ForegroundColor Cyan
    Write-Host "  docs/Readme_Mac_App.txt に従って準備し、bash build_mac.command を実行してください。"
    Write-Host "  このZIPはビルド用ソースです。Mac上で生成された.appを実機確認して配布してください。"
    return
}
Write-Host "`n配布前チェック:" -ForegroundColor Cyan
Write-Host "  1. 受け取った人は docs/SETUP.md の手順でセットアップ"
Write-Host "  2. zip を展開して start.bat（Mac は start.command）で起動できることを別環境で確認"
Write-Host "  3. 配布するのは今回生成した zip のみ。古い成果物が dist\ に残っていれば配布しない"
Write-Host "`nMacのテスターへ伝えること:" -ForegroundColor Cyan
Write-Host "  zip は実行権限を保持しないので、展開後にターミナルで一度だけ必要です:"
Write-Host "    chmod +x *.command && xattr -dr com.apple.quarantine ." -ForegroundColor Yellow
Write-Host "  MASTER連動はWindows専用です。Macは「ロードした瞬間に切り替え」で動作します。"
