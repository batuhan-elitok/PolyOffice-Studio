@echo off
setlocal
cd /d "%~dp0"
set "PO_APP_DIR=%~dp0"
if "%PO_APP_DIR:~-1%"=="\" set "PO_APP_DIR=%PO_APP_DIR:~0,-1%"
set "PO_ICO=%PO_APP_DIR%\polyoffice\web_ui\favicon.ico"
set "PO_LEGACY_VBS=%PO_APP_DIR%\BASLAT_UYGULAMA.vbs"

call "%~dp0_find_python.bat"
if errorlevel 1 (
    set "RC=%ERRORLEVEL%"
    pause
    exit /b %RC%
)

if not defined PO_PYW_EXE (
    echo [PolyOffice Studio] Konsolsuz pythonw.exe bulunamadi; Python 3.11+ kurulumunu kontrol edin.
    pause
    exit /b 1
)

set "PO_TARGET=%PO_PYW_EXE%"
if defined PO_PYW_PREFIX (
    set "PO_ARGS=%PO_PYW_PREFIX% -B -m polyoffice.web_server"
) else (
    set "PO_ARGS=-B -m polyoffice.web_server"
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

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desk = [Environment]::GetFolderPath('Desktop'); $out = Join-Path $desk 'PolyOffice Studio.lnk'; $lnk = $ws.CreateShortcut($out); $lnk.TargetPath = $env:PO_TARGET; $lnk.Arguments = $env:PO_ARGS; $lnk.WorkingDirectory = $env:PO_APP_DIR; if (Test-Path -LiteralPath $env:PO_ICO) { $lnk.IconLocation = $env:PO_ICO + ',0' }; $lnk.Description = 'PolyOffice Studio - Coklu AI Masaustu Calisma Alani'; $lnk.Save(); Write-Output ('OK: ' + $out)"
if errorlevel 1 (
    echo Kisayol olusturulamadi.
    pause
    exit /b 1
)
echo.
echo [PolyOffice Studio] Masaustune WSH'siz ve konsolsuz "PolyOffice Studio" kisayolu olusturuldu!
echo Hedef: "%PO_TARGET%" %PO_ARGS%
echo Kisayol artik Windows Script Host ^(wscript.exe^) veya CMD acmadan dogrudan pythonw.exe ile baslar.
echo Hata ayiklama konsolu gerektiginde: BASLAT.bat --console
pause
endlocal
