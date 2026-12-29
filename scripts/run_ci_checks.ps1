<#
.SYNOPSIS
    Runs the full PolyOffice Studio verification gate locally (JS syntax, Python bytecode compile, full unittest suite).
#>
$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Push-Location $RepoRoot
try {
    if (Get-Command node -ErrorAction SilentlyContinue) {
        Write-Host "[1/3] Checking JS syntax (app.js, i18n.js)..."
        node --check polyoffice/web_ui/app.js
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        node --check polyoffice/web_ui/i18n.js
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    Write-Host "[2/3] Compile-checking all Python modules..."
    python -B -m compileall -q polyoffice tests
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "[3/3] Running full offline test suite..."
    python -B -m unittest discover -s tests -p "test_*.py"
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
