@echo off
setlocal
cd /d "%~dp0"
call "%~dp0_find_python.bat"
if errorlevel 1 (
    set "RC=%ERRORLEVEL%"
    pause
    exit /b %RC%
)
if defined PO_PY_PREFIX (
    "%PO_PY_EXE%" %PO_PY_PREFIX% -B -m polyoffice.web_server --lan %*
) else (
    "%PO_PY_EXE%" -B -m polyoffice.web_server --lan %*
)
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
endlocal & exit /b %RC%
