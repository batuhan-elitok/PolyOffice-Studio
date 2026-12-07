@echo off
setlocal
cd /d "%~dp0"
set "TESTDATA=%LOCALAPPDATA%\PolyOfficeDemo_Test_v099"
if /i "%~1"=="fresh" set "TESTDATA=%TESTDATA%_%RANDOM%_%RANDOM%"
set "RUNNER=python"
where py >nul 2>nul
if %errorlevel%==0 set "RUNNER=py -3"
if exist ".venv\Scripts\python.exe" set "RUNNER=.venv\Scripts\python.exe"
%RUNNER% -B -m polyoffice.desktop --data-dir "%TESTDATA%"
if errorlevel 1 pause
endlocal
