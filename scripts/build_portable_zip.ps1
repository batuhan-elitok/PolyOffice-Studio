<#
.SYNOPSIS
    Builds a clean, versioned portable Windows ZIP release of PolyOffice Studio.
    User data (%LOCALAPPDATA%\PolyOfficeDemo and %LOCALAPPDATA%\PolyOffice) always lives
    strictly outside the portable folder so upgrading never deletes chats, keys, or notes.
#>
param(
    [string]$OutDir = "dist"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$VerFile = Join-Path $RepoRoot "polyoffice\__init__.py"
$VerMatch = Select-String -Path $VerFile -Pattern "__version__\s*=\s*['""]([^'""]+)['""]"
if (-not $VerMatch) { throw "Could not detect __version__ from $VerFile" }
$Version = $VerMatch.Matches[0].Groups[1].Value

$StageParent = Join-Path $env:TEMP ("po_portable_stage_" + [guid]::NewGuid().ToString("N").Substring(0, 8))
$StageRoot = Join-Path $StageParent "PolyOffice-Studio-v$Version"
New-Item -ItemType Directory -Force -Path $StageRoot | Out-Null

try {
    # Copy runtime launchers & docs
    $RootFiles = @(
        "BASLAT.bat",
        "BASLAT.vbs",
        "BASLAT_TELEFON.bat",
        "BASLAT_TEST.bat",
        "MASAUSTU_KISAYOL_OLUSTUR.bat",
        "_find_python.bat",
        "README.md",
        "LICENSE"
    )
    foreach ($f in $RootFiles) {
        $src = Join-Path $RepoRoot $f
        if (Test-Path $src) {
            Copy-Item -Path $src -Destination $StageRoot -Force
        }
    }

    # Copy polyoffice package excluding __pycache__, *.pyc & deprecated legacy Tkinter GUI modules
    $PkgDst = Join-Path $StageRoot "polyoffice"
    Copy-Item -Path (Join-Path $RepoRoot "polyoffice") -Destination $PkgDst -Recurse -Force
    Get-ChildItem -Path $PkgDst -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
    Get-ChildItem -Path $PkgDst -Recurse -File -Filter "*.pyc" | Remove-Item -Force
    $LegacyTkFiles = @(
        "appearance.py",
        "desktop.py",
        "live_panel.py",
        "maintenance_ui.py",
        "mission_panel.py",
        "multimodel_panel.py",
        "provider_panel.py",
        "skill_panel.py",
        "tabs.py",
        "ui_widgets.py"
    )
    foreach ($tkf in $LegacyTkFiles) {
        $tkPath = Join-Path $PkgDst $tkf
        if (Test-Path $tkPath) { Remove-Item -Force $tkPath }
    }

    # Copy bundled skills (samples/skills) so fresh portable installs have all 29 skills ready offline
    $SamplesSrc = Join-Path $RepoRoot "samples"
    if (Test-Path $SamplesSrc) {
        Copy-Item -Path $SamplesSrc -Destination (Join-Path $StageRoot "samples") -Recurse -Force
    }

    # Verify required launchers & bundled skills exist in package
    foreach ($req in @("BASLAT.vbs", "BASLAT.bat", "MASAUSTU_KISAYOL_OLUSTUR.bat", "_find_python.bat", "polyoffice\web_server.py", "samples\skills")) {
        if (-not (Test-Path (Join-Path $StageRoot $req))) {
            throw "Missing required portable file: $req"
        }
    }

    $DestDir = if ([System.IO.Path]::IsPathRooted($OutDir)) { $OutDir } else { Join-Path $RepoRoot $OutDir }
    New-Item -ItemType Directory -Force -Path $DestDir | Out-Null
    $ZipPath = Join-Path $DestDir "PolyOffice-Studio-v$Version-portable.zip"
    if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }

    Compress-Archive -Path $StageRoot -DestinationPath $ZipPath -CompressionLevel Optimal
    $SizeMB = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
    Write-Host "Portable package created: $ZipPath ($SizeMB MB)"
} finally {
    if (Test-Path $StageParent) {
        Remove-Item -Recurse -Force $StageParent
    }
}
