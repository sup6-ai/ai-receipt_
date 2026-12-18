param([string]$Server = 'http://localhost:8000')
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
function Check-Native { if ($LASTEXITCODE -ne 0) { throw "Build command failed with exit code $LASTEXITCODE" } }
$uri = [Uri]$Server
if (($uri.Scheme -ne 'https' -and -not ($uri.Scheme -eq 'http' -and $uri.IsLoopback)) -or $uri.UserInfo -or $uri.Query -or $uri.Fragment -or $uri.AbsolutePath -ne '/') { throw 'Enter a HTTPS dashboard origin, or loopback HTTP for local testing.' }
if ($Server.Contains("'") -or $Server.Contains('"')) { throw 'Invalid server origin' }
py -3.12 -m venv .installer-build
Check-Native
$python = Join-Path (Get-Location) '.installer-build\Scripts\python.exe'
& $python -m pip install 'pyinstaller>=6.11,<7' 'opentelemetry-proto>=1.30,<2'
Check-Native
$defaults = 'integration/desktop_defaults.py'
$old = Get-Content $defaults -Raw
try {
    Set-Content $defaults -Value ("SERVER=" + ($Server.TrimEnd('/') | ConvertTo-Json -Compress)) -Encoding utf8
    & $python -m PyInstaller --noconfirm --clean --onefile --console --hide-console hide-early --name AIReceipt-Setup --paths integration --collect-submodules opentelemetry.proto --hidden-import google.protobuf.json_format --exclude-module sentence_transformers --exclude-module torch --distpath installer/dist --workpath installer/build --specpath installer integration/desktop_setup.py
    Check-Native
    & ./installer/dist/AIReceipt-Setup.exe --self-test
    Check-Native
    New-Item -ItemType Directory -Force backend/downloads | Out-Null
    Copy-Item installer/dist/AIReceipt-Setup.exe backend/downloads/AIReceipt-Setup.exe -Force
    Write-Host 'Build complete. Rebuild the app container to publish the reusable installer.'
} finally { Set-Content $defaults -Value $old -Encoding utf8 }
