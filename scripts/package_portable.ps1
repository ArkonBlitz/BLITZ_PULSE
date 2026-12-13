<#
  Build a tester-facing Windows portable folder with Python bundled.

  This is deliberately separate from package_dist.ps1. The source ZIP keeps
  its existing no-EXE/no-DLL clean-room gate unchanged; this builder accepts
  only binaries produced by PyInstaller from the current first-party entry
  point and separately audits the analyzed module list and staged files.
#>

param([ValidatePattern('^[A-Za-z0-9_-]*$')][string]$Suffix = "")

$ErrorActionPreference = "Stop"
$Root = (Split-Path -Parent $PSScriptRoot)
$Stamp = Get-Date -Format "yyyyMMdd"
$Name = "BLITZ_PULSE_Win1.0.0_Portable_rekordbox7.2.18_7.3.0-MASTER_$Stamp"
if ($Suffix) { $Name += "_$Suffix" }
$Dist = Join-Path $Root "dist"
$Stage = Join-Path $Dist $Name
$BuildRoot = Join-Path $Root "build\portable"
$PyInstallerDist = Join-Path $BuildRoot "dist"
$PyInstallerWork = Join-Path $BuildRoot "work"
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$Spec = Join-Path $Root "scripts\BLITZ_PULSE.spec"

function Assert-ChildPath([string]$Path, [string]$Parent) {
    $full = [System.IO.Path]::GetFullPath($Path)
    $base = [System.IO.Path]::GetFullPath($Parent).TrimEnd('\') + '\'
    if (-not $full.StartsWith($base, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "unsafe build path outside expected parent: $full"
    }
}

Assert-ChildPath $Stage $Dist
Assert-ChildPath $BuildRoot $Root
Assert-ChildPath $PyInstallerDist $BuildRoot
Assert-ChildPath $PyInstallerWork $BuildRoot

if (-not (Test-Path $Python)) { throw "portable build requires .venv\Scripts\python.exe" }
& $Python -c "import PyInstaller; print('PyInstaller', PyInstaller.__version__)"
if ($LASTEXITCODE -ne 0) { throw "install requirements-build.txt before packaging" }

Write-Host "BLITZ PULSE portable builder" -ForegroundColor Cyan
Write-Host "  source : $Root"
Write-Host "  output : $Dist\$Name.zip`n"

if (Test-Path $BuildRoot) { Remove-Item -LiteralPath $BuildRoot -Recurse -Force }
if (Test-Path $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
New-Item -ItemType Directory -Path $PyInstallerDist, $PyInstallerWork, $Stage -Force | Out-Null

Push-Location $Root
try {
    & $Python -m PyInstaller --noconfirm --clean `
        --distpath $PyInstallerDist --workpath $PyInstallerWork $Spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }
}
finally {
    Pop-Location
}

$Built = Join-Path $PyInstallerDist "BLITZ_PULSE"
$BuiltExe = Join-Path $Built "BLITZ_PULSE.exe"
if (-not (Test-Path $BuiltExe)) { throw "portable executable was not produced" }

# Audit the exact analyzed module/file list before accepting generated binaries.
$analysisFiles = Get-ChildItem $PyInstallerWork -Recurse -File -Filter "Analysis-00.toc"
if (-not $analysisFiles) { throw "PyInstaller analysis manifest is missing" }
$forbidden = @('rkbx', 'grufkork', '3gg\.se', '[\\/]tools[\\/]', 'scripts[\\/]observe_')
$analysisHits = $analysisFiles | Select-String -Pattern $forbidden -AllMatches
if ($analysisHits) {
    $analysisHits | ForEach-Object { Write-Host "  $($_.Path):$($_.LineNumber) $($_.Line.Trim())" -ForegroundColor Red }
    throw "portable clean-room audit failed: forbidden analyzed input"
}

Copy-Item (Join-Path $Built "*") -Destination $Stage -Recurse -Force
Copy-Item -LiteralPath (Join-Path $Root "docs/Readme_Portable.txt") -Destination $Stage
foreach ($file in @(
    "LICENSE", "THIRD_PARTY_NOTICES.md",
    "requirements.txt", "config.example.yaml", ".env.example"
)) {
    Copy-Item (Join-Path $Root $file) -Destination (Join-Path $Stage $file) -Force
}
# mapping.json / blacklist.json are deliberately not shipped. An empty template
# looks harmless but overwrites the tester's own mapping the moment they extract
# a new version over the folder they have been using (reported 2026-09-02). Both
# files are read as empty when absent and written on first save.
foreach ($directory in @("videos", "assets", "data", "logs", "output")) {
    $path = Join-Path $Stage $directory
    New-Item -ItemType Directory -Path $path -Force | Out-Null
    New-Item -ItemType File -Path (Join-Path $path ".gitkeep") -Force | Out-Null
}

$forbiddenStagePaths = Get-ChildItem $Stage -Recurse -Force | Where-Object {
    $_.FullName -match '[\\/]tools[\\/]|[\\/]tests[\\/]|scripts[\\/]observe_' -or
    $_.Extension -in @(".py", ".pyc", ".pyo")
}
if ($forbiddenStagePaths) {
    $forbiddenStagePaths | ForEach-Object { Write-Host "  $($_.FullName)" -ForegroundColor Red }
    throw "portable stage contains source or development files"
}

$textLike = @(".md", ".txt", ".yaml", ".yml", ".json", ".cfg")
$textHits = foreach ($file in Get-ChildItem $Stage -Recurse -File -Force) {
    if ($file.Extension -notin $textLike) { continue }
    Select-String -LiteralPath $file.FullName -Pattern $forbidden -AllMatches -ErrorAction SilentlyContinue
}
if ($textHits) {
    $textHits | ForEach-Object { Write-Host "  $($_.Path):$($_.LineNumber) $($_.Line.Trim())" -ForegroundColor Red }
    throw "portable stage clean-room text audit failed"
}

$required = @(
    "BLITZ_PULSE.exe",
    "_internal\bridge\layouts\7.2.18.json",
    "_internal\bridge\layouts\7.3.0.json",
    "_internal\bridge\web\diagnostic.html",
    "_internal\server\web\static\admin.html",
    "_internal\server\web\static\fader_mix.js",
    "_internal\server\web\static\youtube_preview.js",
    "_internal\server\web\static\niconico.js",
    "_internal\server\web\static\loopback.js",
    "config.example.yaml",
    "Readme_Portable.txt"
)
foreach ($relative in $required) {
    if (-not (Test-Path (Join-Path $Stage $relative))) {
        throw "portable stage is missing $relative"
    }
}

Write-Host "  running frozen self-test..." -ForegroundColor DarkCyan
# Pin the data root to the stage. The frozen build otherwise resolves it from
# the machine's remembered pointer, and the self-test would write into whatever
# folder this developer picked for their own runs.
$env:BLITZ_PULSE_DATA_ROOT = $Stage
$selfTestOutput = & (Join-Path $Stage "BLITZ_PULSE.exe") --self-test 2>&1
Remove-Item Env:\BLITZ_PULSE_DATA_ROOT -ErrorAction SilentlyContinue
$selfTestOutput | ForEach-Object { Write-Host "  $_" }
if ($LASTEXITCODE -ne 0) { throw "portable self-test failed" }
# The self-test runs the real application, so anything it wrote on the way
# through has to go before the folder is zipped.
foreach ($generated in Get-ChildItem $Stage -Recurse -File -Force | Where-Object {
    $_.Name -in @("config.yaml", ".env", "mapping.json", "blacklist.json", "deck_swap.json") -or
    $_.Extension -in @(".db", ".log")
}) {
    Remove-Item -LiteralPath $generated.FullName -Force
}

# Nothing the tester grows may be in the ZIP. Even an empty mapping.json wipes
# their own the moment a new version is extracted over the folder they have been
# using (reported 2026-09-02). Both files read as empty when absent and are
# created on first save.
$userData = Get-ChildItem $Stage -Recurse -File -Force | Where-Object {
    $_.Name -in @("mapping.json", "blacklist.json", "config.yaml", ".env", "deck_swap.json") -or
    $_.Extension -in @(".db", ".log")
}
if ($userData) {
    $userData | ForEach-Object { Write-Host "  $($_.FullName)" -ForegroundColor Red }
    throw "portable stage contains files that an upgrade would overwrite"
}

$Zip = Join-Path $Dist "$Name.zip"
if (Test-Path $Zip) { Remove-Item -LiteralPath $Zip -Force }
Compress-Archive -Path (Join-Path $Stage "*") -DestinationPath $Zip -Force

$size = [math]::Round((Get-Item $Zip).Length / 1MB, 2)
Write-Host "`n[OK] Portable package created:" -ForegroundColor Green
Write-Host "  $Zip ($size MB)"
Write-Host "  Python installation is not required on the tester PC."
