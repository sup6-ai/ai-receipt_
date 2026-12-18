$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path '.\compose.yaml')) { throw 'Extract the update into the existing AI_8 project folder first.' }
if (-not (Test-Path '.\integration\native_execution.py')) { throw 'Update files are missing.' }
# Preserve existing Docker volumes and credentials.
docker compose up -d --build --wait
if ($LASTEXITCODE -ne 0) { throw 'Docker update failed. Check docker compose logs app. Local files have not been changed.' }
$local = Join-Path $env:LOCALAPPDATA 'AIReceipt\Desktop\integration'
if (Test-Path (Join-Path $local 'hook.py')) {
    $backup = Join-Path $env:LOCALAPPDATA ('AIReceipt\optimisation-backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $backup -Force | Out-Null
    foreach ($name in @('hook.py','native_execution.py','sdk.py')) {
        $dest = Join-Path $local $name
        if (Test-Path $dest) { Copy-Item $dest $backup -Force }
        Copy-Item (Join-Path $PSScriptRoot "integration\$name") $dest -Force
    }
    Write-Host "Updated installed integration. Previous files saved in $backup"
} else {
    Write-Host 'No standard Desktop integration found. The website download contains the updated integration for new installations. Other client installations must be updated using their own installer.'
}
docker compose exec -T app python backfill_prices.py --reviews-only
if ($LASTEXITCODE -ne 0) { throw 'Application updated, but immediate historical recovery failed. Check the app logs.' }
Write-Host 'Update completed. Reopen your AI tools and refresh the dashboard.'
