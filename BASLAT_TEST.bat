@echo off
setlocal
cd /d "%~dp0"
set "TESTDATA=%LOCALAPPDATA%\PolyOfficeStudio_Test"
if /i "%~1"=="fresh" (
    set "TESTDATA=%TESTDATA%_%RANDOM%_%RANDOM%"
    shift
)
call "%~dp0_find_python.bat"
if errorlevel 1 (
    set "RC=%ERRORLEVEL%"
    pause
    exit /b %RC%
)
if defined PO_PY_PREFIX (
    "%PO_PY_EXE%" %PO_PY_PREFIX% -B -m polyoffice.web_server --data-dir "%TESTDATA%" %1 %2 %3 %4 %5 %6 %7 %8 %9
) else (
    "%PO_PY_EXE%" -B -m polyoffice.web_server --data-dir "%TESTDATA%" %1 %2 %3 %4 %5 %6 %7 %8 %9
)
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
endlocal & exit /b %RC%
