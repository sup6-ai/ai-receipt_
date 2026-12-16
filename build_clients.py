"""Rebuild both client downloads from the same integration sources."""
# ==============================================================================
# File: build_clients.py
# What this file does in our project:
#   Synchronizes our canonical `integration/` Python runtime scripts into both
#   end-user client packages so every client runs the exact same integration code.
# What it is responsible for:
#   1. Updating `backend/downloads/portable-setup-template.zip` with fresh
#      `runtime/*.py` files while preserving the non-runtime starter scripts.
#   2. Copying the same `integration/*.py` files (excluding probe/test helpers)
#      into `vscode-extension/runtime/`.
#   3. Invoking `vscode-extension/package_vsix.py` to rebuild
#      `backend/downloads/ai-receipt-connect.vsix`.
# ==============================================================================

# Import Path to navigate directories and compute relative POSIX archive paths cleanly.
from pathlib import Path
# Import subprocess (to run VSIX packaging), sys (for current Python interpreter), shutil (file copy), and zipfile (ZIP rebuild).
import subprocess, sys, shutil, zipfile

# Resolve the repository root directory where this build script resides.
root = Path(__file__).resolve().parent
# Point to the backend downloads directory served to users for client installation.
target = root / "backend" / "downloads"
# Point to the embedded Python runtime folder inside the VS Code extension source tree.
runtime = root / "vscode-extension" / "runtime"
# Locate the portable setup ZIP template whose `runtime/` folder we are refreshing.
template = target / "portable-setup-template.zip"
# Open the existing portable setup ZIP to preserve all non-runtime starter files (e.g., setup scripts/wrappers).
with zipfile.ZipFile(template) as z:
    # Read and keep every entry outside `runtime/` along with its ZipInfo metadata (permissions/timestamps).
    starter = [
        (info, z.read(info))
        for info in z.infolist()
        if not info.filename.startswith("runtime/")
    ]
# Point to the canonical `integration/` folder containing hook and client Python modules.
source = root / "integration"
# Collect all production Python files under `integration/`, excluding temporary `probe_*` and `test_*` scripts.
files = [p for p in source.rglob("*.py") if not p.name.startswith(("probe_", "test_"))]
# Stage the rebuilt ZIP at a temporary `.new` path so the original archive is only replaced atomically on success.
temp = template.with_suffix(".new")
# Create the new compressed portable setup archive containing preserved starter files + updated runtime Python files.
with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as z:
    # Write back each preserved non-runtime entry with its original ZipInfo metadata.
    for info, data in starter:
        # Copy the existing non-runtime entry directly into the staged archive.
        z.writestr(info, data)
    # Copy each production integration Python file into both the ZIP (`runtime/...`) and `vscode-extension/runtime/`.
    for p in files:
        # Compute the path relative to `integration/` so subdirectories (if any) are preserved.
        rel = p.relative_to(source)
        # Add the Python file under `runtime/` inside the portable ZIP using forward-slash POSIX paths.
        z.write(p, "runtime/" + rel.as_posix())
        # Compute the matching destination path inside the VS Code extension's `runtime/` folder.
        dest = runtime / rel
        # Ensure parent subdirectories exist before copying the runtime file.
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Copy the integration source file into `vscode-extension/runtime/`.
        shutil.copyfile(p, dest)
# Atomically replace the old portable setup ZIP with the newly built archive.
temp.replace(template)
# Invoke the VSIX packager script with the same Python interpreter to rebuild `ai-receipt-connect.vsix`.
subprocess.run(
    [
        sys.executable,
        str(runtime.parent / "package_vsix.py"),
        str(target / "ai-receipt-connect.vsix"),
    ],
    check=True,
)
