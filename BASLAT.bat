@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    .venv\Scripts\python.exe -B -m polyoffice.desktop %*
) else (
    where py >nul 2>nul
    if errorlevel 1 (python -B -m polyoffice.desktop %*) else (py -3 -B -m polyoffice.desktop %*)
)
if errorlevel 1 pause
endlocal
