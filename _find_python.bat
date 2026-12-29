@echo off
rem Shared Python 3.11+ resolver for PolyOffice Studio Windows launchers.
rem Verifies each candidate actually executes Python >= 3.11 (fixes broken `py -3` stubs)
rem and resolves PO_PYW_EXE (console-free pythonw.exe) without using Windows Script Host.
set "PO_PY_EXE="
set "PO_PY_PREFIX="
set "PO_PYW_EXE="
set "PO_PYW_PREFIX="

if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "PO_PY_EXE=%~dp0.venv\Scripts\python.exe"
        if exist "%~dp0.venv\Scripts\pythonw.exe" set "PO_PYW_EXE=%~dp0.venv\Scripts\pythonw.exe"
        goto :resolve_pyw
    )
)

where py >nul 2>nul
if not errorlevel 1 (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "PO_PY_EXE=py"
        set "PO_PY_PREFIX=-3"
        goto :resolve_pyw
    )
)

where python >nul 2>nul
if not errorlevel 1 (
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "PO_PY_EXE=python"
        goto :resolve_pyw
    )
)

where python3 >nul 2>nul
if not errorlevel 1 (
    python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 (
        set "PO_PY_EXE=python3"
        goto :resolve_pyw
    )
)

echo [PolyOffice Studio] Python 3.11 veya uzeri calisan bir yorumlayici bulunamadi.
echo Lutfen https://www.python.org/downloads/ adresinden Python 3.11+ kurup tekrar deneyin.
exit /b 9009

:resolve_pyw
if defined PO_PYW_EXE exit /b 0
set "PO_PY_DIR="
if defined PO_PY_PREFIX goto :resolve_pyw_prefixed
for /f "usebackq delims=" %%I in (`call "%PO_PY_EXE%" -c "import os,sys;print(os.path.dirname(sys.executable))" 2^>nul`) do set "PO_PY_DIR=%%~I"
goto :resolve_pyw_check

:resolve_pyw_prefixed
for /f "usebackq delims=" %%I in (`call "%PO_PY_EXE%" %PO_PY_PREFIX% -c "import os,sys;print(os.path.dirname(sys.executable))" 2^>nul`) do set "PO_PY_DIR=%%~I"

:resolve_pyw_check
if defined PO_PY_DIR if exist "%PO_PY_DIR%\pythonw.exe" set "PO_PYW_EXE=%PO_PY_DIR%\pythonw.exe"
if defined PO_PYW_EXE exit /b 0
for /f "usebackq delims=" %%I in (`where pyw.exe 2^>nul`) do (
    if not defined PO_PYW_EXE (
        set "PO_PYW_EXE=%%~I"
        set "PO_PYW_PREFIX=-3"
    )
)
exit /b 0
