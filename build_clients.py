"""Rebuild both client downloads from the same integration sources."""

from pathlib import Path
import json, subprocess, sys, shutil, zipfile

root = Path(__file__).resolve().parent
target = root / "backend" / "downloads"
runtime = root / "vscode-extension" / "runtime"
template = target / "portable-setup-template.zip"
with zipfile.ZipFile(template) as z:
    starter = [
        (info, z.read(info))
        for info in z.infolist()
        if not info.filename.startswith("runtime/")
    ]
source = root / "integration"
files = [p for p in source.rglob("*.py") if not p.name.startswith(("probe_", "test_"))]
temp = template.with_suffix(".new")
with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as z:
    for info, data in starter:
        z.writestr(info, data)
    for p in files:
        rel = p.relative_to(source)
        z.write(p, "runtime/" + rel.as_posix())
        dest = runtime / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)
temp.replace(template)
subprocess.run(
    [
        sys.executable,
        str(runtime.parent / "package_vsix.py"),
        str(target / "ai-receipt-connect.vsix"),
    ],
    check=True,
)

version = json.loads((runtime.parent / "package.json").read_text())["version"]
shutil.copyfile(target / "ai-receipt-connect.vsix", root / f"ai-receipt-connect-{version}.vsix")

# Preserve the optional adapter bootstrap for existing clients.
desktop = target / "desktop-setup.zip"
with zipfile.ZipFile(desktop) as existing:
    bootstrap = {name: existing.read(name) for name in ("Install-AI-Receipt.vbs", "install_desktop.py")}
temp = desktop.with_suffix(".new")
with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
    for name, data in bootstrap.items():
        archive.writestr(name, data)
    archive.write(root / "backend/requirements-local.txt", "requirements-local.txt")
    for path in files:
        archive.write(path, "integration/" + path.relative_to(source).as_posix())
temp.replace(desktop)
