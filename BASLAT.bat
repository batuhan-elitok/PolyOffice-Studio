@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
    if exist "%~dp0BASLAT.vbs" (
        start "" wscript.exe //nologo "%~dp0BASLAT.vbs"
        endlocal & exit /b 0
    )
)
if /i "%~1"=="--console" shift
call "%~dp0_find_python.bat"
if errorlevel 1 (
    set "RC=%ERRORLEVEL%"
    pause
    exit /b %RC%
)
if defined PO_PY_PREFIX (
    "%PO_PY_EXE%" %PO_PY_PREFIX% -B -m polyoffice.web_server %*
) else (
    "%PO_PY_EXE%" -B -m polyoffice.web_server %*
)
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
endlocal & exit /b %RC%
