@echo off
rem BLITZ PULSE - build distribution zip (double-click launcher)
rem .ps1 files do not run on double-click, so launch via this .bat.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\package_dist.ps1"
echo.
echo ============================================
echo   Done. Check the "dist" folder for the zip.
echo ============================================
pause
