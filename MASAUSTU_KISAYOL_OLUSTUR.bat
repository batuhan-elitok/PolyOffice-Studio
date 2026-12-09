@echo off
setlocal
cd /d "%~dp0"
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
set "ICO=%APP_DIR%\polyoffice\web_ui\favicon.ico"
set "VBS=%APP_DIR%\BASLAT_UYGULAMA.vbs"

rem Create silent standalone launcher (no persistent CMD window)
(
echo Set WshShell = CreateObject^("WScript.Shell"^)
echo WshShell.CurrentDirectory = "%APP_DIR%"
echo WshShell.Run "cmd.exe /c ""%APP_DIR%\BASLAT.bat""", 0, False
) > "%VBS%"

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desk = [Environment]::GetFolderPath('Desktop'); $lnk = $ws.CreateShortcut((Join-Path $desk 'PolyOffice Studio.lnk')); $lnk.TargetPath = 'wscript.exe'; $lnk.Arguments = '\"%VBS%\"'; $lnk.WorkingDirectory = '%APP_DIR%'; if (Test-Path '%ICO%') { $lnk.IconLocation = '%ICO%,0' }; $lnk.Description = 'PolyOffice Studio - Coklu AI Masaustu Calisma Alani'; $lnk.Save(); Write-Output ('OK: ' + (Join-Path $desk 'PolyOffice Studio.lnk'))"
if errorlevel 1 (
    echo Kisayol olusturulamadi.
    pause
    exit /b 1
)
echo.
echo [PolyOffice Studio] Masaustune "PolyOffice Studio" uygulama kisayolu eklendi!
echo Artik siyah konsol acilmadan direkt masaustu uygulamasi gibi baslatabilirsin.
pause
endlocal
