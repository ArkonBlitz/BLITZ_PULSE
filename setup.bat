@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo === BLITZ PULSE Setup ===
echo.

rem BLITZ PULSE 1.0.0 is tested with 64-bit CPython 3.11 through 3.13.
rem Newer Python versions do not have binary wheels for every pinned package.
set "PYEXE="
for %%V in (313 312 311) do call :consider "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
for %%V in (313 312 311) do call :consider "C:\Program Files\Python%%V\python.exe"
for %%V in (3.13 3.12 3.11) do call :consider_launcher %%V
for /f "delims=" %%P in ('where python 2^>nul') do call :consider "%%P"

if not defined PYEXE (
    echo [ERROR] A supported 64-bit Python was not found.
    echo         Install Python 3.11, 3.12, or 3.13 ^(64-bit^) from:
    echo         https://www.python.org/downloads/
    echo         Python 3.14 is not supported by BLITZ PULSE 1.0.0.
    pause
    exit /b 1
)
echo Python: %PYEXE%

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
if exist ".venv" (
    if not exist "%VENV_PY%" goto :replace_venv
    "%VENV_PY%" -c "import struct,sys; raise SystemExit(0 if sys.version_info[:2] in ((3,11),(3,12),(3,13)) and struct.calcsize('P') == 8 else 1)" >nul 2>nul
    if errorlevel 1 goto :replace_venv
)
goto :venv_checked

:replace_venv
echo [1/6] The existing .venv is incomplete or uses an unsupported Python.
if exist ".venv-unsupported" (
    echo [ERROR] .venv-unsupported already exists.
    echo         Rename or remove it, then run setup.bat again.
    pause
    exit /b 1
)
ren ".venv" ".venv-unsupported"
echo       It was preserved as .venv-unsupported.

:venv_checked
if not exist ".venv" (
    echo [1/6] Creating the Python environment...
    "%PYEXE%" -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Could not create .venv.
        pause
        exit /b 1
    )
) else (
    echo [1/6] The Python environment is already present.
)

if not exist "%VENV_PY%" (
    echo [ERROR] .venv\Scripts\python.exe was not created.
    pause
    exit /b 1
)

"%VENV_PY%" scripts\setup_dependencies.py
if errorlevel 1 (
    echo [ERROR] Dependency setup failed. Check the error above.
    pause
    exit /b 1
)

if not exist "config.yaml" (
    echo [3/6] Creating config.yaml...
    copy /y "config.example.yaml" "config.yaml" >nul
) else (
    echo [3/6] config.yaml is already present.
)

if not exist ".env" (
    echo [4/6] Creating .env...
    copy /y ".env.example" ".env" >nul
) else (
    echo [4/6] .env is already present.
)

echo [5/6] Checking the rekordbox database...
"%VENV_PY%" scripts\dump_rekordbox_history.py
if errorlevel 1 echo [WARN] Database check failed. Start rekordbox once and try again.

echo [6/6] Checking folders...
if not exist "videos" mkdir videos
if not exist "assets" mkdir assets
if not exist "output" mkdir output
if not exist "data" mkdir data
if not exist "logs" mkdir logs

echo.
echo === Setup complete ===
echo Run start.bat next.
echo.
pause
exit /b 0

:consider
if defined PYEXE exit /b 0
if not exist "%~1" exit /b 0
"%~1" -c "import struct,sys; raise SystemExit(0 if sys.version_info[:2] in ((3,11),(3,12),(3,13)) and struct.calcsize('P') == 8 else 1)" >nul 2>nul
if not errorlevel 1 set "PYEXE=%~1"
exit /b 0

:consider_launcher
if defined PYEXE exit /b 0
for /f "delims=" %%P in ('py -%1 -c "import sys; print(sys.executable)" 2^>nul') do call :consider "%%P"
exit /b 0
