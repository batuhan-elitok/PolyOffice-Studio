@echo off
rem Shared Python 3.11+ resolver for PolyOffice Studio Windows launchers.
rem Verifies each candidate actually executes Python >= 3.11 (fixes broken `py -3` stubs).
set "PO_PY_EXE="
set "PO_PY_PREFIX="

if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "PO_PY_EXE=%~dp0.venv\Scripts\python.exe"
        exit /b 0
    )
)

where py >nul 2>nul
if not errorlevel 1 (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "PO_PY_EXE=py"
        set "PO_PY_PREFIX=-3"
        exit /b 0
    )
)

where python >nul 2>nul
if not errorlevel 1 (
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "PO_PY_EXE=python"
        exit /b 0
    )
)

where python3 >nul 2>nul
if not errorlevel 1 (
    python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "PO_PY_EXE=python3"
        exit /b 0
    )
)

echo [PolyOffice Studio] Python 3.11 veya uzeri calisan bir yorumlayici bulunamadi.
echo Lutfen https://www.python.org/downloads/ adresinden Python 3.11+ kurup tekrar deneyin.
exit /b 9009
