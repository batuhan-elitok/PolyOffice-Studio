<#
.SYNOPSIS
    Creates a safe, isolated Git Worktree (`..\PolyOffice_Work`) for AI Self-Development.
.DESCRIPTION
    Keeps your running PolyOffice copy (`Stable`) completely untouched while giving the
    PolyOffice Agent an isolated branch (`selfdev/work`) to edit, test, and iterate safely.
    If anything breaks in `PolyOffice_Work`, your running PolyOffice stays 100% healthy.
#>
param(
    [string]$TargetDir = "",
    [string]$Branch = "selfdev/work"
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $TargetDir) {
    $TargetDir = Join-Path (Split-Path $RepoRoot -Parent) "PolyOffice_Work"
}

if ($TargetDir -match "PolyOffice_v0\.9\.9") {
    Write-Error "Guvenlik engeli: Eski v0.9.9 arsiv klasorune dokunulamaz."
    exit 1
}

Push-Location $RepoRoot
try {
    $gitExe = Get-Command git -ErrorAction SilentlyContinue
    if (-not $gitExe) {
        Write-Error "Git bulunamadi. Lutfen Git kurun."
        exit 1
    }

    if (Test-Path $TargetDir) {
        Write-Host ""
        Write-Host "[HAZIR] Izole Self-Dev klasoru zaten mevcut:" -ForegroundColor Green
        Write-Host "  $TargetDir" -ForegroundColor Cyan
    } else {
        $branchExists = $false
        & git show-ref --verify --quiet "refs/heads/$Branch"
        if ($LASTEXITCODE -eq 0) { $branchExists = $true }

        if ($branchExists) {
            & git worktree add $TargetDir $Branch
        } else {
            & git worktree add -b $Branch $TargetDir HEAD
        }
        if ($LASTEXITCODE -ne 0) {
            Write-Error "Git worktree olusturulamadi."
            exit 1
        }
        Write-Host ""
        Write-Host "[OK] Izole Self-Dev calisma kopyasi olusturuldu!" -ForegroundColor Green
        Write-Host "  Klasor : $TargetDir" -ForegroundColor Cyan
        Write-Host "  Dal    : $Branch" -ForegroundColor Cyan
    }

    Write-Host ""
    Write-Host "Sonraki adim (PolyOffice icinde):" -ForegroundColor Yellow
    Write-Host "  1. Sol menuden 'Agent' -> 'Izinli Klasorler' bolumune git."
    Write-Host "  2. SADECE yukaridaki '$TargetDir' klasorunu ekle ve yazma izni ver."
    Write-Host "  3. Stable kopyan hic bozulmadan yapay zekaya kod gelistirip test ettirebilirsin!"
    Write-Host ""
} finally {
    Pop-Location
}
