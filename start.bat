@echo off
setlocal
cd /d "%~dp0"

rem ASCII only, deliberately. cmd.exe reads a batch file in blocks, and a UTF-8
rem character straddling a block boundary splits the line: the tail is then run
rem as a command, which is where "'...' is not recognized" came from. Which line
rem breaks depends on its byte offset, so it moves every time the file is
rem edited. Japanese belongs in the Python side, which prints it correctly a few
rem seconds later; here the URLs are ASCII anyway.

rem Deck link reads rekordbox memory (READ ONLY) and needs administrator rights.
rem Forgetting silently costs the feature, so ask for elevation here. Declining
rem still starts BLITZ PULSE, with History detection instead.
net session >nul 2>&1
if %errorlevel% equ 0 goto :elevated
echo.
echo Deck link needs administrator rights. Requesting elevation...
powershell -NoProfile -Command "try { Start-Process -FilePath '%~f0' -Verb RunAs; exit 0 } catch { exit 1 }"
if %errorlevel% equ 0 exit /b
echo.
echo [NOTE] Continuing without administrator rights.
echo        Deck link will be off; track detection falls back to rekordbox
echo        History, which lags by a few seconds.
echo.
:elevated

set "PYEXE=%~dp0.venv\Scripts\python.exe"
set "PYTHONUTF8=1"

if not exist "%PYEXE%" (
    echo venv not found. Run setup.bat first.
    pause
    exit /b 1
)

rem setup.bat may have been interrupted after creating .venv but before all
rem packages were installed. The checker is fast when everything is ready and
rem repairs a partial environment before imports such as PyYAML can fail.
if exist "scripts\setup_dependencies.py" (
    "%PYEXE%" scripts\setup_dependencies.py
    if errorlevel 1 (
        echo.
        echo Dependency setup failed. Run setup.bat and check the error above.
        pause
        exit /b 1
    )
)

if not exist "config.yaml" (
    echo config.yaml not found; copying from config.example.yaml...
    copy /y "config.example.yaml" "config.yaml" >nul
)

if not exist ".env" (
    echo [WARN] .env not found. YouTube search will be disabled ^(see README^).
)

echo.
echo ==========================================================
echo    BLITZ PULSE
echo ==========================================================
echo.
echo    OBS Browser Source:
echo.
echo        http://127.0.0.1:8765/output
echo.
echo    Admin page:
echo.
echo        http://127.0.0.1:8765/admin
echo.
echo    Bridge diagnostics:  http://127.0.0.1:8766/
echo.
echo    Press Ctrl+C in this window to stop.
echo ==========================================================
echo.

"%PYEXE%" -m server.launcher

pause
