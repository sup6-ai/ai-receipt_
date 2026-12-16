# Provides core cryptographic and authentication primitives (password hashing, token generation, and HMAC-based prompt matching keys) so secrets are never stored in plaintext.
"""Authentication primitives; no plaintext passwords or bearer tokens in database."""
# Import hashlib (PBKDF2-HMAC and SHA-256), hmac (constant-time comparisons and HMAC digests), secrets (CSPRNG tokens/salts), and os (env vars and atomic file operations).
import hashlib, hmac, secrets, os

# Why we need it: Passwords must be stored with a unique random salt and a slow key-derivation function so leaked database hashes resist brute-force and rainbow-table attacks.
# What it does: Generates a 16-byte random hex salt, derives a 600,000-iteration PBKDF2-HMAC-SHA256 digest, and returns them joined as `salt:digest`.
def password_hash(password):
    # Generate a 16-byte (32-hex-character) cryptographically random salt per password.
    salt=secrets.token_hex(16)
    # Derive a 600,000-iteration PBKDF2-HMAC-SHA256 hash from the UTF-8 password bytes and salt bytes, encoded as lowercase hex.
    digest=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600_000).hex()
    # Combine the salt and derived digest with a colon separator so both can be stored in a single database column.
    return salt+':'+digest

# Why we need it: Login and credential-verification flows need to check a candidate password against a stored `salt:digest` hash without leaking timing side channels.
# What it does: Extracts the stored salt and expected digest, recomputes PBKDF2-HMAC-SHA256 on the candidate password, and compares in constant time, returning False on malformed inputs.
def verify_password(password,stored):
    # Guard splitting and PBKDF2 computation against malformed stored hashes or non-string inputs.
    try:
        # Unpack the stored `salt:digest` string into the hex salt and expected hex digest.
        salt,expected=stored.split(':')
        # Recompute the 600,000-iteration PBKDF2-HMAC-SHA256 hex digest using the candidate password and stored salt.
        actual=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600_000).hex()
        # Compare the recomputed and expected digests in constant time to prevent timing attacks.
        return hmac.compare_digest(actual,expected)
    # Reject invalid stored formats, non-hex salts, or non-string arguments cleanly instead of raising.
    except (ValueError,TypeError,AttributeError):
        # Return False whenever the stored hash cannot be parsed or compared.
        return False

# Why we need it: Sessions, pairing codes, and device tokens require high-entropy, URL-safe random bearer strings that cannot be guessed.
# What it does: Returns a 32-byte cryptographically random URL-safe base64 token string.
def token():
    # Generate and return 32 random bytes encoded as a URL-safe base64 string.
    return secrets.token_urlsafe(32)

# Why we need it: Bearer tokens and connection secrets must be hashed before database storage so a database read cannot impersonate active sessions.
# What it does: Computes and returns the 64-character SHA-256 hex digest of the given string.
def digest(value):
    # Encode the input string as UTF-8 and return its SHA-256 hexadecimal digest.
    return hashlib.sha256(value.encode()).hexdigest()

# Stable server-side secret, never included in client configuration or database rows.
# The local Docker deployment mounts a persistent private key volume. Hosted
# operators can mount a managed secret file instead. Never rotate implicitly.
# Why we need it: Cross-request prompt matching needs a persistent, server-only 32-byte HMAC secret so stored match digests cannot be reversed or forged even if the database is exposed.
# What it does: Locates (or atomically initializes on first local SQLite run) the 32-byte prompt-matching key file and returns its raw bytes after validating its length.
def prompt_match_key():
    # Import Path locally to resolve and manage the key file path on disk without adding top-level path overhead.
    from pathlib import Path
    # Import tempfile locally to safely create a temporary key file before atomically linking it into place.
    import tempfile
    # Import make_url locally to inspect the configured database backend when deriving a default SQLite key path.
    from sqlalchemy.engine import make_url
    # Read an explicit key file path from the environment if operators configured one.
    path=os.getenv('PROMPT_MATCH_KEY_FILE')
    # When no explicit key file path is set, derive a sibling `.match-key` path for local SQLite or fail fast for external databases.
    if not path:
        # Parse the configured database URL (defaulting to local `receipt.db`) to check its backend and filename.
        db=make_url(os.getenv('DATABASE_URL','sqlite:///./receipt.db'))
        # Require an explicit `PROMPT_MATCH_KEY_FILE` when running against Postgres or any non-SQLite backend.
        if db.get_backend_name()!='sqlite' or os.getenv('POSTGRES_PASSWORD'):
            # Abort startup/lookup so hosted deployments never generate an ephemeral local secret by accident.
            raise RuntimeError('Configure PROMPT_MATCH_KEY_FILE')
        # Place the default key file alongside the resolved SQLite database file with a `.match-key` suffix.
        path=str(Path(db.database).resolve().with_suffix('.match-key'))
    # Wrap the resolved key file location in a `Path` object for existence and I/O operations.
    target=Path(path)
    # Create the 32-byte secret key atomically if the target file does not yet exist (unless managed externally).
    if not target.exists():
        # Refuse to auto-create a key when operators declared that the key is externally managed.
        if os.getenv('PROMPT_MATCH_MANAGED_KEY')=='1':
            # Raise an error indicating the expected mounted/managed key file is absent.
            raise RuntimeError('Managed matching key is missing')
        # Ensure the parent directory exists with restrictive `0o700` permissions before creating the secret file.
        target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        # Create a private temporary file in the target directory so an atomic hard link can populate `target`.
        fd,tmp=tempfile.mkstemp(dir=target.parent,prefix='.match-key-')
        # Guarantee the temporary file path is cleaned up even if writing or linking fails.
        try:
            # Wrap the open file descriptor in a binary file object that closes automatically on exit.
            with os.fdopen(fd,'wb') as f:
                # Write 32 cryptographically random bytes as the new HMAC secret key.
                f.write(secrets.token_bytes(32))
                # Flush Python's buffered bytes to the operating system before fsyncing.
                f.flush()
                # Force the new secret bytes to stable storage before exposing the file at `target`.
                os.fsync(f.fileno())
            # Atomically link the temporary file to `target` so concurrent workers never observe a partial key or overwrite an existing one.
            try:
                # Create a hard link from `tmp` to `target`, failing if another worker created `target` first.
                os.link(tmp,target)
            # Ignore `FileExistsError` so the first concurrent initializer wins and others use the existing key.
            except FileExistsError:
                # Proceed to read the key created by the winning process.
                pass
        # Always remove the temporary directory entry whether linking succeeded or raced.
        finally:
            # Unlink the temporary file name while keeping `target` intact if `os.link` succeeded.
            os.unlink(tmp)
    # Read the raw key bytes from the persistent key file.
    key=target.read_bytes()
    # Validate that the secret is exactly 32 bytes (256 bits) to detect truncation or wrong file contents.
    if len(key)!=32:
        # Fail loudly rather than silently weakening HMAC security or rotating the key.
        raise RuntimeError('Invalid matching key; restore the original secret')
    # Return the validated 32-byte server secret.
    return key

# Why we need it: Prompt cache/history matching must bind client-submitted digests to a specific scope (e.g. organisation/user) using a server-only secret key.
# What it does: Computes an HMAC-SHA256 hex digest over a versioned null-delimited payload combining `scope` and `client_digest`.
def prompt_match_digest(scope, client_digest):
    # Compute and return the HMAC-SHA256 hex digest keyed with `prompt_match_key()` over `ai-receipt-match-v1\0<scope>\0<client_digest>`.
    return hmac.new(prompt_match_key(),('ai-receipt-match-v1\0'+scope+'\0'+client_digest).encode(),hashlib.sha256).hexdigest()
