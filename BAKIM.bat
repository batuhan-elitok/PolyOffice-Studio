@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    .venv\Scripts\python.exe -B -m polyoffice.maintenance_ui
) else (
    py -3 -B -c "import tkinter" >nul 2>nul
    if errorlevel 1 (
        python -B -m polyoffice.maintenance_ui
    ) else (
        py -3 -B -m polyoffice.maintenance_ui
    )
)
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" pause
endlocal & exit /b %RESULT%
