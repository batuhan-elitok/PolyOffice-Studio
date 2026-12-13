@echo off
setlocal
cd /d "%~dp0"
set "PO_CONSOLE=0"
if /i "%~1"=="--console" (
    set "PO_CONSOLE=1"
    shift
)
call "%~dp0_find_python.bat"
if errorlevel 1 (
    set "RC=%ERRORLEVEL%"
    pause
    exit /b %RC%
)
if "%PO_CONSOLE%"=="0" if defined PO_PYW_EXE (
    rem Direct console-free pythonw.exe launch (no Windows Script Host required)
    if defined PO_PYW_PREFIX (
        start "" /D "%~dp0" "%PO_PYW_EXE%" %PO_PYW_PREFIX% -B -m polyoffice.web_server %*
    ) else (
        start "" /D "%~dp0" "%PO_PYW_EXE%" -B -m polyoffice.web_server %*
    )
    endlocal & exit /b 0
)
if defined PO_PY_PREFIX (
    "%PO_PY_EXE%" %PO_PY_PREFIX% -B -m polyoffice.web_server %*
) else (
    "%PO_PY_EXE%" -B -m polyoffice.web_server %*
)
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
endlocal & exit /b %RC%
