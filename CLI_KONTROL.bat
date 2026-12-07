@echo off
call "%~dp0CLI_PILOT.bat" --metadata-only
exit /b %ERRORLEVEL%
