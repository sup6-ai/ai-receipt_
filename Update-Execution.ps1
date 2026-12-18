$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$local = Join-Path $env:LOCALAPPDATA 'AIReceipt\Desktop\integration'
$python = Join-Path $env:LOCALAPPDATA 'AIReceipt\Desktop\env\Scripts\python.exe'
if (-not (Test-Path '.\compose.yaml')) { throw 'Extract into the existing AI_8 project root.' }
if (-not (Test-Path $python) -or -not (Test-Path (Join-Path $local 'hook.py'))) { throw 'The standard AI Receipt desktop installation was not found.' }
if (-not (Select-String -Path (Join-Path $local 'hook.py') -Pattern 'native_execution\.confirm' -Quiet)) { throw 'Install the consolidated optimisation update before this targeted fix.' }
$backup = Join-Path $env:LOCALAPPDATA ('AIReceipt\execution-backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $backup -Force | Out-Null
foreach ($name in @('hook.py','native_execution.py')) {
    $dest = Join-Path $local $name
    if (Test-Path $dest) { Copy-Item $dest $backup -Force }
    Copy-Item (Join-Path $PSScriptRoot "integration\$name") $dest -Force
}
# Refresh only the execution-related entries in the existing downloadable desktop bundles.
@'
from pathlib import Path
from zipfile import ZipFile
import os, tempfile
root = Path.cwd()
for rel in ('backend/downloads/desktop-setup.zip', 'backend/downloads/portable-setup-template.zip'):
    archive = root / rel
    if not archive.is_file():
        print('Bundle missing; not changed:', rel)
        continue
    fd, tmp = tempfile.mkstemp(dir=archive.parent, suffix='.zip'); os.close(fd)
    try:
        updated = set()
        with ZipFile(archive) as src, ZipFile(tmp, 'w') as dst:
            for entry in src.infolist():
                name = entry.filename
                base = name.rsplit('/', 1)[-1]
                if base in ('hook.py','native_execution.py') and name.rsplit('/', 1)[0] in ('integration','runtime'):
                    dst.writestr(entry, (root/'integration'/base).read_bytes()); updated.add(base)
                else:
                    dst.writestr(entry, src.read(name))
        if updated != {'hook.py','native_execution.py'}:
            raise RuntimeError('Expected consolidated-update files missing in ' + rel)
        os.replace(tmp, archive)
        print('Updated:', rel)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
'@ | & $python -
if ($LASTEXITCODE -ne 0) { throw 'Local files copied, but downloadable installer packaging failed.' }
Write-Host "Local execution verifier updated. Backup: $backup"
Write-Host 'No Docker rebuild required for this local test. Rebuild the server image before distributing the refreshed installer.'
