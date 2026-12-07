@echo off
setlocal
cd /d "%~dp0"
set "RUNNER=python"
where py >nul 2>nul
if %errorlevel%==0 set "RUNNER=py -3"
if exist ".venv\Scripts\python.exe" set "RUNNER=.venv\Scripts\python.exe"
%RUNNER% -B -m polyoffice.cli_team_pilot %*
set "RESULT=%ERRORLEVEL%"
echo Exit code: %RESULT%
pause
exit /b %RESULT%
