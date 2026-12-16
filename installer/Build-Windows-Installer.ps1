# ==============================================================================
# File: installer/Build-Windows-Installer.ps1
# Purpose in project:
#   Automated PowerShell build script that compiles and verifies the standalone
#   Windows installer executable (AIReceipt-Setup.exe) targeting a given server.
# Responsibilities:
#   1. Validate the target AI Receipt server origin URL (HTTPS or loopback HTTP).
#   2. Create a clean Python 3.12 build virtualenv with PyInstaller and protobuf deps.
#   3. Temporarily bake the target server URL into integration/desktop_defaults.py,
#      build the EXE, run its --self-test check, and always restore the original file.
#   4. Publish the verified EXE into backend/downloads/ for distribution.
# ==============================================================================
# Accept the target dashboard server URL as a script parameter, defaulting to local port 8000.
param([string]$Server = 'http://localhost:8000')
# Stop script execution immediately if any PowerShell cmdlet throws a terminating or non-terminating error.
$ErrorActionPreference = 'Stop'
# Move to the repository root directory (one level above installer/) so all relative paths match the repo layout.
Set-Location (Join-Path $PSScriptRoot '..')
# Helper function that checks native executable exit codes because PowerShell does not automatically throw when external EXEs fail.
function Check-Native {
    # Inspect the last native process exit code and abort the build if it returned non-zero.
    if ($LASTEXITCODE -ne 0) {
        # Throw a descriptive error containing the failing exit code.
        throw "Build command failed with exit code $LASTEXITCODE"
    }
}
# Parse the supplied server string as a .NET Uri object so we can validate its scheme, host, and components safely.
$uri = [Uri]$Server
# Enforce security: allow only HTTPS origins (or loopback HTTP for local testing) with no credentials, query string, fragment, or sub-path.
if (($uri.Scheme -ne 'https' -and -not ($uri.Scheme -eq 'http' -and $uri.IsLoopback)) -or $uri.UserInfo -or $uri.Query -or $uri.Fragment -or $uri.AbsolutePath -ne '/') {
    # Reject invalid or insecure server URLs before baking them into the installer binary.
    throw 'Enter a HTTPS dashboard origin, or loopback HTTP for local testing.'
}
# Guard against quote characters that could break string embedding or downstream parsing.
if ($Server.Contains("'") -or $Server.Contains('"')) {
    # Abort if single or double quotes appear in the server origin string.
    throw 'Invalid server origin'
}
# Create an isolated Python 3.12 virtual environment dedicated to building the installer executable.
py -3.12 -m venv .installer-build
# Verify that virtual environment creation succeeded.
Check-Native
# Compute the full path to the Python interpreter inside the build virtual environment.
$python = Join-Path (Get-Location) '.installer-build\Scripts\python.exe'
# Install pinned versions of PyInstaller and opentelemetry-proto required by desktop_setup.py.
& $python -m pip install 'pyinstaller>=6.11,<7' 'opentelemetry-proto>=1.30,<2'
# Verify that pip installed all build dependencies without error.
Check-Native
# Path to the defaults file whose SERVER constant gets temporarily rewritten during the build.
$defaults = 'integration/desktop_defaults.py'
# Save the original contents of desktop_defaults.py so we can restore it cleanly after the build.
$old = Get-Content $defaults -Raw
# Wrap the file modification and PyInstaller build in try/finally so desktop_defaults.py is restored even if the build fails.
try {
    # Write the normalized server origin (without trailing slash) as a JSON-encoded string literal into desktop_defaults.py.
    Set-Content $defaults -Value ("SERVER=" + ($Server.TrimEnd('/') | ConvertTo-Json -Compress)) -Encoding utf8
    # Invoke PyInstaller to compile integration/desktop_setup.py into a single-file Windows EXE with early console hiding and hidden OTLP imports.
    & $python -m PyInstaller --noconfirm --clean --onefile --console --hide-console hide-early --name AIReceipt-Setup --paths integration --collect-submodules opentelemetry.proto --hidden-import google.protobuf.json_format --exclude-module sentence_transformers --exclude-module torch --distpath installer/dist --workpath installer/build --specpath installer integration/desktop_setup.py
    # Ensure PyInstaller completed with exit code 0.
    Check-Native
    # Execute the newly built installer with --self-test to verify bundled imports and runtime integrity before publishing.
    & ./installer/dist/AIReceipt-Setup.exe --self-test
    # Abort if the self-test check failed.
    Check-Native
    # Ensure backend/downloads exists so the server can serve the compiled installer binary.
    New-Item -ItemType Directory -Force backend/downloads | Out-Null
    # Copy the verified executable into backend/downloads/AIReceipt-Setup.exe, overwriting any previous build.
    Copy-Item installer/dist/AIReceipt-Setup.exe backend/downloads/AIReceipt-Setup.exe -Force
    # Notify the developer that the binary is ready and remind them to rebuild the container if publishing via Docker.
    Write-Host 'Build complete. Rebuild the app container to publish the reusable installer.'
} finally {
    # Always restore the original contents of desktop_defaults.py so the repository working tree stays clean.
    Set-Content $defaults -Value $old -Encoding utf8
}
