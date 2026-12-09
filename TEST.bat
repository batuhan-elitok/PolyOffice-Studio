@echo off
setlocal
cd /d "%~dp0"
set POLYOFFICE_UI_TEST=1
if not defined POLYOFFICE_LOOPBACK_TEST set POLYOFFICE_LOOPBACK_TEST=0
call "%~dp0_find_python.bat"
if errorlevel 1 (
    set "RC=%ERRORLEVEL%"
    pause
    exit /b %RC%
)
set "LOG=%TEMP%\PolyOffice_TEST_%RANDOM%_%RANDOM%.txt"
if defined PO_PY_PREFIX (
    "%PO_PY_EXE%" %PO_PY_PREFIX% -B -m unittest discover -v %* > "%LOG%" 2>&1
) else (
    "%PO_PY_EXE%" -B -m unittest discover -v %* > "%LOG%" 2>&1
)
set "RESULT=%ERRORLEVEL%"
type "%LOG%"
echo.
echo Exit code: %RESULT%. Results saved in "%LOG%"
pause
endlocal & exit /b %RESULT%
