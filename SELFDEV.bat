@echo off
setlocal
cd /d "%~dp0"
set "RUNNER=python"
where py >nul 2>nul
if %errorlevel%==0 set "RUNNER=py -3"
if exist ".venv\Scripts\python.exe" set "RUNNER=.venv\Scripts\python.exe"
%RUNNER% -B -m polyoffice.selfdev %*
exit /b %ERRORLEVEL%
