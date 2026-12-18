"""Apply the dashboard-only patch. No hooks, databases or extension files are modified."""
# ==============================================================================
# File: Apply-Mentor-Feedback.py
# What this file does in our project:
#   Safely applies a pre-reviewed, dashboard-only patch stored under
#   `mentor-feedback-patch/` to the local project workspace without touching
#   IDE hooks, databases, or VS Code extension files.
# What it is responsible for:
#   1. Verifying that the script is running in the project root directory.
#   2. Validating SHA-256 checksums of both patch payloads and local target
#      files against `mentor-feedback-patch/manifest.json` before modifying disk.
#   3. Supporting a `--check` dry-run mode to inspect readiness safely.
#   4. Backing up modified files into `.mentor-feedback-backup/<timestamp>/`
#      and rolling back every change automatically if an error occurs mid-copy.
# ==============================================================================

# Import argparse to parse command-line options such as `--check`.
import argparse
# Import datetime to create unique timestamped backup directory names.
from datetime import datetime
# Import hashlib to compute SHA-256 checksums for file integrity verification.
import hashlib
# Import json to read the patch manifest and write the backup change log.
import json
# Import Path for cross-platform filesystem path handling.
from pathlib import Path
# Import shutil to copy files while preserving file metadata (`copy2`).
import shutil
# Import sys as part of standard CLI environment support.
import sys

# Resolve the absolute path to the project root directory containing this script.
ROOT = Path(__file__).resolve().parent
# Locate the directory containing the updated payload files to copy in.
PAYLOAD = ROOT / 'mentor-feedback-patch' / 'payload'
# Locate the JSON manifest mapping relative file paths to expected before/after hashes.
MANIFEST = ROOT / 'mentor-feedback-patch' / 'manifest.json'


# Helper function to compute a line-ending-normalized SHA-256 hash of a file.
# We normalize CRLF to LF so Windows/Linux newline differences do not break patch checks.
def digest(path):
    # Read raw bytes, normalize Windows CRLF to Unix LF, and return the SHA-256 hex digest.
    return hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest()


# Main entry point orchestrating preflight checks, backups, patching, and rollback.
def main():
    # Create an argument parser reusing this module's docstring as the CLI help text.
    parser = argparse.ArgumentParser(description=__doc__)
    # Add `--check` flag so users can validate hashes without modifying any files.
    parser.add_argument('--check', action='store_true', help='Validate only; do not change any files')
    # Parse the command-line arguments supplied by the user.
    args = parser.parse_args()
    # Guard against running in the wrong folder by checking for core project files.
    if not (ROOT/'compose.yaml').is_file() or not (ROOT/'integration'/'hook.py').is_file():
        # Abort with a clear message telling the user where to extract/run the patch.
        raise SystemExit('Extract this patch into the main aiopt project folder, next to compose.yaml.')
    # Load the manifest dictionary mapping relative paths to expected SHA-256 digests.
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
    # Initialize the list of verified file updates to apply.
    plan = []
    # Initialize the list of preflight validation errors encountered.
    problems = []
    # Inspect every file declared in the manifest before making any filesystem changes.
    for rel, expected in manifest.items():
        # Compute the destination path in the user's project workspace.
        dest = ROOT / rel
        # Compute the source path inside the patch payload directory.
        source = PAYLOAD / rel
        # Verify the payload file exists and matches the expected post-patch checksum.
        if not source.is_file() or digest(source) != expected['after']:
            # Record a payload corruption/missing error and continue checking remaining files.
            problems.append(f'Invalid patch payload: {rel}')
            # Skip further checks for this invalid entry.
            continue
        # Hash the existing workspace file if present, or mark None if this is a brand-new file.
        old = digest(dest) if dest.is_file() else None
        # Check whether the destination file already matches the post-patch hash.
        if old == expected['after']:
            # Skip this file because the patch has already been applied to it.
            continue
        # Ensure the local file matches the exact reviewed baseline hash (or is newly added).
        if old != expected['before']:
            # Record a conflict error so we never overwrite unexpected local edits.
            problems.append(f'Local file differs from the reviewed version: {rel}')
            # Skip adding this conflicted file to the update plan.
            continue
        # Queue this verified file update for backup and replacement.
        plan.append((rel, dest, source, old))
    # Abort early if any payload or local-baseline verification failed.
    if problems:
        # Inform the user that validation failed and zero files were touched.
        print('Preflight failed. No files changed.')
        # Print each validation problem to help diagnose which file conflicted.
        for issue in problems:
            # Output the formatted issue line.
            print(' -', issue)
        # Return non-zero exit status to indicate preflight failure.
        return 1
    # Report how many files passed preflight and actually need updating.
    print(f'Preflight passed. {len(plan)} files need updating.')
    # Exit cleanly if running in dry-run `--check` mode or if everything is already up to date.
    if args.check or not plan:
        # Return success status without creating backups or touching files.
        return 0
    # Define a unique timestamped backup directory so changes can be restored if needed.
    backup = ROOT / '.mentor-feedback-backup' / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    # Track files already copied during this run so we can roll them back on exception.
    applied = []
    # Apply all planned updates inside a try/except block for atomic rollback on failure.
    try:
        # Iterate through each verified file in the update plan.
        for rel, dest, source, old in plan:
            # Back up the existing destination file whenever it existed prior to patching.
            if old is not None:
                # Build the matching relative path inside the backup folder.
                original = backup / rel
                # Create any parent directories needed inside the backup folder.
                original.parent.mkdir(parents=True, exist_ok=True)
                # Copy the original file and its metadata into the backup directory.
                shutil.copy2(dest, original)
            # Ensure the destination file's parent directory exists in the workspace.
            dest.parent.mkdir(parents=True, exist_ok=True)
            # Record this file before overwriting so rollback covers partial failures too.
            applied.append((rel, dest, old))
            # Copy the patched payload file over the destination path.
            shutil.copy2(source, dest)
    # Catch any I/O or unexpected error during patching to restore the workspace cleanly.
    except Exception:
        # Undo applied changes in reverse order so newly created or overwritten files revert.
        for rel, dest, old in reversed(applied):
            # If the file did not exist before patching, delete the newly created file.
            if old is None:
                # Remove the partial/new file safely without failing if it wasn't created yet.
                dest.unlink(missing_ok=True)
            # Otherwise restore the original file from the backup folder.
            else:
                # Copy the backed-up file back to its original destination.
                shutil.copy2(backup / rel, dest)
        # Re-raise the original exception so the caller sees what went wrong.
        raise
    # Ensure the backup directory exists even if every patched file was newly created.
    backup.mkdir(parents=True, exist_ok=True)
    # Write a JSON summary listing every modified or newly added file for auditability.
    (backup/'changed-files.json').write_text(json.dumps([{'path':r,'new':o is None} for r,_,o in applied], indent=2),encoding='utf-8')
    # Notify the user that patching completed cleanly.
    print('Patch applied successfully.')
    # Print the backup folder location in case manual inspection or revert is desired.
    print('Backup:', backup)
    # Print the Docker Compose command needed to rebuild the updated dashboard/app container.
    print('Rebuild: docker compose up -d --build --no-deps app')
    # Return exit code 0 indicating full success.
    return 0


# Standard Python entry-point guard so importing this file does not execute main().
if __name__ == '__main__':
    # Run main() and exit with its integer return code via SystemExit.
    raise SystemExit(main())
