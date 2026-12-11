@echo off
setlocal
cd /d "%~dp0"
set "PO_APP_DIR=%~dp0"
if "%PO_APP_DIR:~-1%"=="\" set "PO_APP_DIR=%PO_APP_DIR:~0,-1%"
set "PO_VBS=%PO_APP_DIR%\BASLAT.vbs"
set "PO_ICO=%PO_APP_DIR%\polyoffice\web_ui\favicon.ico"
set "PO_LEGACY_VBS=%PO_APP_DIR%\BASLAT_UYGULAMA.vbs"

if not exist "%PO_VBS%" (
    echo [PolyOffice Studio] BASLAT.vbs bulunamadi: "%PO_VBS%"
    pause
    exit /b 1
)

rem Upgrade legacy BASLAT_UYGULAMA.vbs if present so older shortcuts also avoid cmd.exe
if exist "%PO_LEGACY_VBS%" (
    (
        echo ' Upgraded legacy launcher shim: delegates directly to BASLAT.vbs without cmd.exe
        echo Set fso = CreateObject^("Scripting.FileSystemObject"^)
        echo Set sh = CreateObject^("WScript.Shell"^)
        echo vbs = fso.GetParentFolderName^(WScript.ScriptFullName^) ^& "\BASLAT.vbs"
        echo sh.Run "wscript.exe //nologo """ ^& vbs ^& """", 0, False
    ) > "%PO_LEGACY_VBS%"
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desk = [Environment]::GetFolderPath('Desktop'); $out = Join-Path $desk 'PolyOffice Studio.lnk'; $lnk = $ws.CreateShortcut($out); $lnk.TargetPath = 'wscript.exe'; $lnk.Arguments = '//nologo \"' + $env:PO_VBS + '\"'; $lnk.WorkingDirectory = $env:PO_APP_DIR; if (Test-Path -LiteralPath $env:PO_ICO) { $lnk.IconLocation = $env:PO_ICO + ',0' }; $lnk.Description = 'PolyOffice Studio - Coklu AI Masaustu Calisma Alani'; $lnk.Save(); Write-Output ('OK: ' + $out)"
if errorlevel 1 (
    echo Kisayol olusturulamadi.
    pause
    exit /b 1
)
echo.
echo [PolyOffice Studio] Masaustune konsolsuz "PolyOffice Studio" kisayolu olusturuldu!
echo Kisayol artik dogrudan BASLAT.vbs (pythonw) uzerinden hic CMD penceresi acmadan baslar.
echo Hata ayiklama konsolu gerektiginde: BASLAT.bat --console
pause
endlocal
