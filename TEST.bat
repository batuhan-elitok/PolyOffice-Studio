@echo off
setlocal
cd /d "%~dp0"
set POLYOFFICE_UI_TEST=1
if not defined POLYOFFICE_LOOPBACK_TEST set POLYOFFICE_LOOPBACK_TEST=0
set "RUNNER=python"
where py >nul 2>nul
if %errorlevel%==0 set "RUNNER=py -3"
if exist ".venv\Scripts\python.exe" set "RUNNER=.venv\Scripts\python.exe"
set "LOG=%TEMP%\PolyOffice_TEST_%RANDOM%_%RANDOM%.txt"
%RUNNER% -B -m unittest discover -v > "%LOG%" 2>&1
set "RESULT=%ERRORLEVEL%"
type "%LOG%"
echo.
echo Exit code: %RESULT%. Results saved in "%LOG%"
pause
exit /b %RESULT%
