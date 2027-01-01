; PolyOffice Studio — Inno Setup Windows 1-Click Installer Script (GPL-3.0)
; Build with: iscc scripts\polyoffice_installer.iss

#define MyAppName "PolyOffice Studio"
#define MyAppVersion "2.48.0"
#define MyAppPublisher "Batuhan Elitok"
#define MyAppURL "https://github.com/batuhan-elitok/PolyOffice-Studio"

[Setup]
AppId={{8E9A3F2B-1C4D-4F0E-9A56-7D2F8B41E0A1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
DefaultDirName={localappdata}\Programs\PolyOfficeStudio
DefaultGroupName={#MyAppName}
LicenseFile=..\LICENSE
OutputBaseFilename=PolyOffice-Studio-{#MyAppVersion}-Setup
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
WizardStyle=modern

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\polyoffice\*"; DestDir: "{app}\polyoffice"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "__pycache__,*.pyc,appearance.py,desktop.py,live_panel.py,maintenance_ui.py,mission_panel.py,multimodel_panel.py,provider_panel.py,skill_panel.py,tabs.py,ui_widgets.py"
Source: "..\BASLAT.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\BASLAT.vbs"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "wscript.exe"; Parameters: """{app}\BASLAT.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\polyoffice\web_ui\favicon.ico"
Name: "{userdesktop}\{#MyAppName}"; Filename: "wscript.exe"; Parameters: """{app}\BASLAT.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\polyoffice\web_ui\favicon.ico"; Tasks: desktopicon

[Run]
Filename: "wscript.exe"; Parameters: """{app}\BASLAT.vbs"""; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
