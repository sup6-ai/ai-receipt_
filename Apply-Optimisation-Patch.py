"""Apply only targeted changes; preserve working exact matching and local config.
Run from the existing AI Receipt project directory. No extension reinstall.
"""
# ==============================================================================
# File: Apply-Optimisation-Patch.py
# What this file does in our project:
#   Applies a targeted hunk-based optimisation patch from `optimisation-patch/`
#   onto an existing V0.2.4 AI Receipt project root without breaking local
#   exact-matching rules, `.env` secrets, or installed IDE hook registrations.
# What it is responsible for:
#   1. Reading `optimisation-patch/manifest.json` and verifying every patch
#      anchor and new file in memory before touching disk (including Python
#      syntax compilation checks via `compile()`).
#   2. Preserving original line endings (`\r\n` vs `\n`) and UTF-8 BOM headers.
#   3. Supporting `--check` dry-run validation and `--project` target selection.
#   4. Backing up modified sources and generated client artifacts, rebuilding
#      client packages via `build_clients.py`, and rolling back automatically on error.
# ==============================================================================

# Import standard library modules for CLI parsing, timestamps, JSON, file copying, subprocesses, and Python executable path.
import argparse, datetime, json, shutil, subprocess, sys
# Import Path for clean cross-platform filesystem path manipulation.
from pathlib import Path

# Locate the directory where this patch script lives so we can find `optimisation-patch/`.
HERE=Path(__file__).resolve().parent
# Point to the folder containing the patch manifest and new payload files.
PACK=HERE/'optimisation-patch'

# Helper function to decode raw file bytes (handling optional UTF-8 BOM) and normalize CRLF to LF for anchor matching.
def normalized(raw):
    # Decode with `utf-8-sig` to strip any UTF-8 BOM and convert Windows CRLF newlines to LF.
    return raw.decode('utf-8-sig').replace('\r\n','\n')

# Helper function to re-encode patched text using the original file's newline style and UTF-8 BOM presence.
def encode_like(value,raw):
    # Restore Windows CRLF line endings if the original file used CRLF.
    if b'\r\n' in raw: value=value.replace('\n','\r\n')
    # Prepend a UTF-8 BOM only if the original bytes started with one, then encode as UTF-8.
    return (b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b'')+value.encode('utf-8')

# Main entry point that validates anchors, plans updates, backs up files, applies patches, and rebuilds clients.
def main():
    # Build the CLI parser using the module docstring as the description.
    parser=argparse.ArgumentParser(description=__doc__)
    # Add `--project` option so the patch can target either `.` or an explicit project directory.
    parser.add_argument('--project',default='.')
    # Add `--check` flag to run preflight anchor and syntax checks without writing anything to disk.
    parser.add_argument('--check',action='store_true',help='Preflight only; do not modify any files.')
    # Parse CLI arguments and resolve the target project root directory to an absolute path.
    args=parser.parse_args(); root=Path(args.project).resolve()
    # Load the patch manifest containing hunk replacements, new files, and the release version.
    manifest=json.loads((PACK/'manifest.json').read_text(encoding='utf-8'))
    # Store planned byte updates keyed by relative path so all checks finish before any write occurs.
    planned={}
    # Validate and compute in-memory updates for every existing file listed in `manifest['patches']`.
    for rel,hunks in manifest['patches'].items():
        # Resolve the target file path inside the project root.
        path=root/rel
        # Abort if an expected base file is missing from the target project directory.
        if not path.is_file():raise SystemExit(f'No files modified: missing {rel}. Run in the V0.2.4 project root.')
        # Read raw bytes to preserve encoding/newlines later, and normalize text for reliable hunk matching.
        raw=path.read_bytes(); value=normalized(raw)
        # Apply each search-and-replace hunk defined for this file.
        for h in hunks:
            # Skip hunks whose new code is already present (makes patching idempotent).
            if h['new'] in value:continue
            # Require the old anchor snippet to appear exactly once so we never misapply a replacement.
            if value.count(h['old'])!=1:
                # Abort before modifying any files if the local file diverged at this anchor.
                raise SystemExit(f'No files modified: local {rel} differs at a patch anchor. Keep your existing working files.')
            # Replace the single exact occurrence of the old hunk with the new hunk.
            value=value.replace(h['old'],h['new'],1)
        # Convert the updated text back to bytes matching the file's original BOM and line endings.
        updated=encode_like(value,raw)
        # Syntax-check updated Python files in memory before writing them to disk.
        if rel.endswith('.py'):compile(value,str(path),'exec')
        # Record the file in `planned` only if its bytes actually changed.
        if updated!=raw:planned[rel]=updated
    # Validate every brand-new file listed in `manifest['new_files']`.
    for rel in manifest['new_files']:
        # Compute destination path and read the new file's bytes from the patch payload folder.
        path=root/rel;data=(PACK/'payload'/rel).read_bytes()
        # Refuse to overwrite if the target file already exists with unexpected contents.
        if path.exists() and path.read_bytes()!=data:
            # Abort without modifying anything to protect existing custom files.
            raise SystemExit(f'No files modified: {rel} already exists with different content.')
        # Queue creation of the new file if it does not already exist on disk.
        if not path.exists():planned[rel]=data
        # Syntax-check new Python files before writing them to disk.
        if rel.endswith('.py'):compile(data,str(path),'exec')
    # Ensure client packaging prerequisites exist before we proceed to modify and rebuild clients.
    if not (root/'build_clients.py').is_file() or not (root/'backend/downloads/portable-setup-template.zip').is_file():
        # Abort if the project lacks the client build script or portable template archive.
        raise SystemExit('No files modified: required existing client build files are missing.')
    # Stop here if `--check` dry-run mode was requested.
    if args.check:
        # Report the count of planned source changes and confirm nothing was written.
        print(f'Preflight passed: {len(planned)} targeted source file changes. Exact lookup unchanged; no files modified.')
        # Exit `main()` early in check-only mode.
        return
    # Backup only source/generated client files, never .env, database or device secrets.
    # Build a unique timestamped backup directory under `.optimisation-patch-backup/`.
    backup=root/'.optimisation-patch-backup'/datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    # Create the backup root directory on disk.
    backup.mkdir(parents=True)
    # Track which planned files existed previously so rollback knows whether to restore or delete them.
    old_files=set()
    # Back up every existing file that is about to be overwritten.
    for rel in planned:
        # Build the source path in the workspace.
        p=root/rel
        # Only copy files that already exist (new files have nothing to back up).
        if p.exists():
            # Compute backup destination, create parent folders, copy original file, and record it in `old_files`.
            dest=backup/rel;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,dest);old_files.add(rel)
    # List generated client directories that `build_clients.py` will overwrite so we can restore them on failure.
    generated_dirs=['vscode-extension/runtime','backend/downloads']
    # Copy each existing generated directory into the backup folder.
    for rel in generated_dirs:
        # Back up the entire directory tree if it exists.
        if (root/rel).is_dir():shutil.copytree(root/rel,backup/rel)
    # Construct the release-tagged VSIX filename at the project root.
    vsix=f'ai-receipt-connect-{manifest["release"]}.vsix'
    # Back up the root VSIX file if one already exists.
    if (root/vsix).exists():shutil.copyfile(root/vsix,backup/vsix)
    # Write patched files and rebuild downloadable client packages with full rollback protection.
    try:
        # Write every planned file update/addition to the project workspace.
        for rel,data in planned.items():
            # Create parent folders if needed and write the exact prepared bytes.
            dest=root/rel;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
        # Re-package both the portable setup ZIP and the VSIX extension from the updated sources.
        subprocess.run([sys.executable,str(root/'build_clients.py')],cwd=root,check=True)
        # Copy the newly built VSIX from `backend/downloads/` to the versioned root VSIX artifact.
        shutil.copyfile(root/'backend/downloads/ai-receipt-connect.vsix',root/vsix)
    # Catch BaseException (including interrupts or subprocess errors) so partial updates are always rolled back.
    except BaseException:
        # Restore overwritten source files or delete newly created source files.
        for rel in planned:
            # Resolve the workspace path that was written.
            p=root/rel
            # Restore from backup if the file existed prior to patching; otherwise delete the new file.
            if rel in old_files:shutil.copyfile(backup/rel,p)
            # Remove files that did not exist before the failed patch attempt.
            else:p.unlink(missing_ok=True)
        # Restore the backed-up generated client directories (`runtime` and `downloads`).
        for rel in generated_dirs:
            # Only restore directories that were captured in the backup.
            if (backup/rel).is_dir():
                # Remove the partially rebuilt workspace directory before restoring the backup copy.
                if (root/rel).exists():shutil.rmtree(root/rel)
                # Copy the original generated directory back into place.
                shutil.copytree(backup/rel,root/rel)
        # Restore the root VSIX file if it existed before, or delete the newly copied one.
        if (backup/vsix).is_file():shutil.copyfile(backup/vsix,root/vsix)
        # Remove the root VSIX if none existed before the failed patch.
        else:(root/vsix).unlink(missing_ok=True)
        # Exit with a clear error message confirming full restoration.
        raise SystemExit('Patch failed; source/client backups restored. Existing hooks and database not changed.')
    # Print final confirmation and next steps after patching and client rebuild succeed.
    print('Patch applied. Working exact lookup and existing hook registration preserved.')
    # Show the backup path so the user knows where original files were saved.
    print('Backup:',backup)
    # Show the Docker Compose command needed to rebuild the backend app container with updated code.
    print('Run: docker compose up -d --build --no-deps app')
    # Remind the user that existing IDE hook registrations remain intact.
    print('Existing project hooks use the updated source files. No extension reinstall or re-pairing needed.')

# Standard Python entry-point check so running the script directly invokes `main()`.
if __name__=='__main__':main()
