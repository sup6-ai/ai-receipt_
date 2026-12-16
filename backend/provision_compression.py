# Module-level docstring explaining that this script provisions the pinned Caveman compression binary once on the server.
"""Provision the pinned upstream Caveman binary once on the server."""
# Import standard-library hashing, environment access, CPU architecture detection, stream copying, temp files, and HTTP downloads.
import hashlib, os, platform, shutil, tempfile, urllib.request
# Import Path for safe filesystem path construction and file read/unlink operations.
from pathlib import Path

# Define the destination directory for the compression engine binary and licenses, overridable via `COMPRESSION_DIR`.
ROOT=Path(os.environ.get('COMPRESSION_DIR','/compression'))
# Define the pinned upstream GitHub release base URL for Caveman `bin-v5.0.0`.
BASE='https://github.com/JuliusBrussee/caveman/releases/download/bin-v5.0.0/'
# Define expected SHA-256 digests keyed by normalized server CPU architecture (`amd64` and `arm64`).
DIGESTS={'amd64':'f994e12024f83c8be1646748f8f5e545eb38c710c3b7b282f6bc9bc787c0f94b','arm64':'accaa7c73fc20ba66af4035526452a142c8af234fb6ecf1110901300b31b38bb'}
# Define expected SHA-256 digests for upstream license and notice artifacts bundled alongside the binary.
NOTICES={'LICENSE':'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30','NOTICE':'14a6f7ba4406a876c904dd2a167cd4f05d348cb3e53af2a3c5164b724ba7c129','THIRD_PARTY_GO_LICENSES.tar.gz':'b87bf3736b79cdbe001c5aba83227a6320f18e3a3906329e0e1dd981402a2026'}

# Why we need it: Release artifacts must be downloaded atomically and verified against pinned SHA-256 digests before replacing target files.
# What it does: Skips download if `target` already matches `digest`; otherwise streams `BASE + name` to a temp file, verifies its SHA-256 checksum, and atomically moves it into place.
def download(name,target,digest):
    # Return early if the target file already exists and matches the expected SHA-256 digest.
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest()==digest:
        # Avoid re-downloading an already-verified artifact.
        return
    # Ensure the parent directory exists before creating a temporary staging file inside it.
    target.parent.mkdir(parents=True,exist_ok=True)
    # Allocate a temporary file in the same directory so `os.replace` stays an atomic same-filesystem rename.
    fd,tmp=tempfile.mkstemp(dir=target.parent)
    # Close the raw file descriptor immediately so `open(tmp, 'wb')` can write cleanly.
    os.close(fd)
    # Ensure any leftover temporary file is cleaned up even if download or checksum verification fails.
    try:
        # Open the pinned release URL (120s timeout) and the temp file, streaming bytes directly to disk.
        with urllib.request.urlopen(BASE+name,timeout=120) as r, open(tmp,'wb') as f:
            # Copy the HTTP response stream into the temporary file.
            shutil.copyfileobj(r,f)
        # Verify the downloaded file's SHA-256 digest matches the pinned checksum before exposing it at `target`.
        if hashlib.sha256(Path(tmp).read_bytes()).hexdigest()!=digest:
            # Fail loudly on checksum mismatch to block tampered or corrupted binaries.
            raise RuntimeError('Caveman checksum mismatch')
        # Atomically replace `target` with the verified temporary file.
        os.replace(tmp,target)
    # Always remove the temporary path if it still exists (e.g., after an exception before `os.replace`).
    finally:
        # Unlink the temp file without raising if `os.replace` already moved it.
        Path(tmp).unlink(missing_ok=True)

# Why we need it: Server provisioning needs a single entrypoint that selects the host Linux architecture binary and installs required license notices.
# What it does: Creates `ROOT`, maps the machine architecture, downloads and chmods `caveman-engine`, downloads license files, and prints completion status.
def main():
    # Ensure the root provisioning directory exists.
    ROOT.mkdir(parents=True,exist_ok=True)
    # Map `platform.machine()` onto the release naming convention (`amd64` or `arm64`).
    arch={'x86_64':'amd64','aarch64':'arm64'}.get(platform.machine())
    # Abort if running on an unsupported CPU architecture.
    if not arch:
        # Raise an explicit error when no matching binary digest exists for this host architecture.
        raise RuntimeError('Unsupported server architecture')
    # Download and checksum-verify the architecture-specific `caveman-engine` binary.
    download('caveman-engine_linux_'+arch,ROOT/'caveman-engine',DIGESTS[arch])
    # Mark the provisioned `caveman-engine` binary as executable (`rwxr-xr-x`).
    (ROOT/'caveman-engine').chmod(0o755)
    # Download and checksum-verify each upstream license and notice file into `ROOT / 'licenses'`.
    for name,digest in NOTICES.items():
        # Fetch the notice/license artifact into the `licenses` subdirectory.
        download(name,ROOT/'licenses'/name,digest)
    # Print a confirmation message once the binary and notices are provisioned.
    print('Caveman engine provisioned.')
# Run the provisioning entrypoint only when executed directly as a script.
if __name__=='__main__':
    # Invoke `main()` to provision the Caveman engine.
    main()
