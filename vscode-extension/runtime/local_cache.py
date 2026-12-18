# ==============================================================================
# File: integration/local_cache.py
# What this file does in our project:
#   Implements the private, encrypted local answer cache stored on the user's
#   own machine (Windows only, protected by Windows DPAPI via `device_vault`).
# What it is responsible for:
#   1. Managing a DPAPI-sealed HMAC key (`answer-cache.key`) so cache lookup
#      hashes cannot be inverted offline.
#   2. Maintaining an encrypted SQLite table (`answers-encrypted.sqlite3`) with
#      `secure_delete=ON` and configurable TTL retention.
#   3. Providing `lookup()` and `remember()` for exact, secret-free, scope-bound
#      caching of standalone answers without ever falling back to plaintext.
# ==============================================================================

"""Private, Windows DPAPI-protected response cache.

Matching shared metadata is server-side; this cache never discloses other
members' answers. No plaintext fallback on platforms without a secure vault.
Legacy answers.sqlite3 is not opened or migrated silently.
"""
# Import standard libraries: `sqlite3` for local storage, `time` for expiry timestamps,
# `json` for serialization, `os`/`sys` for environment/platform checks, `secrets` for key
# generation, `hashlib`/`hmac` for keyed prompt hashing, `tempfile` for atomic key creation,
# and `math` to validate finite TTL values.
import sqlite3,time,json,os,sys,secrets,hashlib,hmac,tempfile,math
# Import `closing` to guarantee SQLite connection objects are deterministically closed.
from contextlib import closing
# Import `HOME` (the `~/.ai-receipt` directory where cache files and keys live).
from client import HOME
# Import `SECRET` regex so prompts or answers containing secrets are never cached or returned.
from features import SECRET
# Import `seal` and `unseal` from `device_vault` to encrypt/decrypt with Windows DPAPI.
from device_vault import seal,unseal
# Import `cache_eligibility` to verify whether a prompt is standalone and safe to cache.
from analysis_rules import cache_eligibility

# Define `cache_supported()` to check whether the current OS provides our DPAPI vault;
# we need this so non-Windows platforms never silently store answers in plaintext.
def cache_supported():
    # Return True only on Windows (`win32`), where DPAPI sealing is available.
    return sys.platform=='win32'

# Define `_key()` to load (or atomically create on first run) the 32-byte HMAC key
# used to hash `(scope, prompt)` cache lookup keys.
def _key():
    # Refuse to run if the current platform does not support the OS vault.
    if not cache_supported():
        # Raise an OS error to prevent unencrypted key or cache creation.
        raise OSError('Private cache requires a supported OS vault')
    # Ensure the AI Receipt home directory exists with restricted owner permissions.
    HOME.mkdir(parents=True,exist_ok=True,mode=0o700)
    # Locate the DPAPI-encrypted cache HMAC key file.
    path=HOME/'answer-cache.key'
    # Create the key file atomically if it does not already exist.
    if not path.exists():
        # Create a temp file inside `HOME` so hard-linking (`os.link`) is atomic on the same volume.
        fd,tmp=tempfile.mkstemp(dir=HOME,prefix='answer-key-')
        # Ensure the temporary file is always unlinked even if linking or sealing fails.
        try:
            # Open the temp file descriptor in UTF-8 write mode to store the sealed key.
            with os.fdopen(fd,'w',encoding='utf-8') as f:
                # Generate a random 32-byte (64 hex chars) key, seal it with DPAPI, and write it.
                f.write(seal(secrets.token_hex(32)))
                # Flush Python buffers to the OS before fsyncing.
                f.flush()
                # Force the key bytes to disk so a crash cannot leave an empty key file.
                os.fsync(f.fileno())
            # Atomically link the temp file to `answer-cache.key` without overwriting an existing key.
            try:
                # Create the hard link if no concurrent process created `path` first.
                os.link(tmp,path)
            # If another process won the race and already created `path`, keep their key.
            except FileExistsError:
                # Ignore the race cleanly; we will read the winning key below.
                pass
        # Always remove the temporary path after attempting `os.link`.
        finally:
            # Unlink the temp file name (the target `path` keeps its own directory entry).
            os.unlink(tmp)
    # Read the sealed key text, decrypt it via DPAPI (`unseal`), and decode the hex bytes.
    raw=bytes.fromhex(unseal(path.read_text(encoding='utf-8')))
    # Verify the decoded key is exactly 32 bytes (256 bits) to guard against corruption.
    if len(raw)!=32:
        # Reject malformed or truncated keys rather than hashing with weak key material.
        raise ValueError('Invalid local cache key')
    # Return the raw 32-byte HMAC secret.
    return raw

# Define `_hash(scope, prompt)` to derive a deterministic, keyed SHA-256 lookup token;
# we use HMAC so stored hashes cannot be brute-forced to guess cached prompts.
def _hash(scope,prompt):
    # Canonicalize `[scope, prompt]` as compact JSON and compute its HMAC-SHA256 hex digest.
    return hmac.new(_key(),json.dumps([scope,prompt],ensure_ascii=False,separators=(',',':')).encode(),hashlib.sha256).hexdigest()

# Define `_retention()` to determine how many seconds cached entries remain valid
# (defaulting to 7 days = 604800 seconds, overridable via environment variable).
def _retention():
    # Attempt to parse the optional `AI_RECEIPT_LOCAL_CACHE_TTL_SECONDS` env var as a float.
    try:
        # Read the env var with a 7-day default (`604800`).
        v=float(os.getenv('AI_RECEIPT_LOCAL_CACHE_TTL_SECONDS','604800'))
    # Fall back to 7 days if the environment variable is non-numeric.
    except ValueError:
        # Return the default 604800-second TTL.
        return 604800
    # Accept the configured TTL only if it is a finite positive number; otherwise default to 7 days.
    return v if math.isfinite(v) and v>0 else 604800

# Define `db()` to open the encrypted cache SQLite database and ensure its schema exists;
# we need this centralized helper so every connection enables `secure_delete`.
def db():
    # Ensure the AI Receipt home directory exists with restricted permissions.
    HOME.mkdir(parents=True,exist_ok=True,mode=0o700)
    # Open (or create) the dedicated DPAPI-encrypted SQLite cache database.
    c=sqlite3.connect(HOME/'answers-encrypted.sqlite3')
    # Enable `secure_delete=ON` so deleted or expired cache rows are overwritten with zeros.
    c.execute('PRAGMA secure_delete=ON')
    # Create the `protected_answers` table keyed by `(scope, hash, model)` if it does not exist.
    c.execute('CREATE TABLE IF NOT EXISTS protected_answers (scope TEXT, hash TEXT, model TEXT, envelope TEXT NOT NULL, expiry REAL, PRIMARY KEY(scope,hash,model))')
    # Return the configured SQLite connection.
    return c

# Define `lookup(prompt, model, scope, embedding=None)` to check for an exact, unexpired
# private cache hit for `prompt` under `scope` and `model`.
def lookup(prompt,model,scope,embedding=None):
    # Exact private lookup only. Semantic detection is on the backend. There
    # is no guessed cosine threshold for automatically retrieving answers.
    # Reject immediately if caching is unsupported, prompt is ineligible, or prompt contains a secret.
    if not cache_supported() or not cache_eligibility(prompt)[0] or SECRET.search(prompt):
        # Return `(None, None)` to signal a cache miss.
        return None,None
    # Wrap database and DPAPI operations so cache errors degrade safely to a miss.
    try:
        # Compute the keyed HMAC lookup hash for `(scope, prompt)`.
        key=_hash(scope,prompt)
        # Open the DB, ensure it closes cleanly, and run inside a transaction (`c`).
        with closing(db()) as c,c:
            # Purge any expired entries first so stale cached answers do not linger on disk.
            c.execute('DELETE FROM protected_answers WHERE expiry<=?',(time.time(),))
            # Query for a matching, unexpired encrypted envelope for `(scope, key, model)`.
            r=c.execute('SELECT envelope,expiry FROM protected_answers WHERE scope=? AND hash=? AND model=? AND expiry>?',(scope,key,model or '',time.time())).fetchone()
            # Return a miss if no matching row was found.
            if not r:
                # Signal cache miss (`(None, None)`).
                return None,None
            # Decrypt the DPAPI-sealed envelope and parse the stored JSON payload.
            data=json.loads(unseal(r[0]))
            # Bind decrypted content to the authenticated cache namespace and
            # verify expiry inside the envelope as well as in the index.
            # Confirm every binding field inside the decrypted payload matches the lookup context and is unexpired.
            if data['scope']!=scope or data['prompt']!=prompt or data['model']!=(model or '') or data['expiry']!=r[1] or data['expiry']<=time.time():
                # Reject tampered, mismatched, or expired envelopes as a cache miss.
                return None,None
            # Extract the cached answer text from the verified payload.
            answer=data['answer']
            # Ensure the cached answer is a non-empty string and contains no detected secrets.
            if not isinstance(answer,str) or not answer.strip() or SECRET.search(answer):
                # Refuse to return invalid or secret-bearing cached answers.
                return None,None
            # Return the verified cached answer (second tuple slot reserved/unused, `None`).
            return answer,None
    # Fail closed on any I/O, JSON, DPAPI, schema, or SQLite error by returning a miss.
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):
        # Return `(None, None)` so normal LLM execution continues unaffected.
        return None,None

# Define `remember(prompt, model, response, scope, semantic=False)` to encrypt and store
# an eligible standalone answer in the local DPAPI-protected cache.
def remember(prompt,model,response,scope,semantic=False):
    # Return False without writing if the current platform lacks OS-vault support.
    if not cache_supported():
        # Signal that caching did not occur on this unsupported platform.
        return False
    # Enforce strict eligibility: prompt must be cache-eligible and neither prompt nor response may contain secrets.
    if not cache_eligibility(prompt)[0] or SECRET.search(prompt) or not isinstance(response,str) or SECRET.search(response):
        # Raise `ValueError` to alert callers that sensitive or ineligible content was rejected.
        raise ValueError('Not eligible for private cache')
    # Reject whitespace-only or empty answers since caching an empty string is not useful.
    if not response.strip():
        # Raise `ValueError` for empty answers.
        raise ValueError('Empty answer')
    # Compute the absolute Unix expiration timestamp using the configured retention TTL.
    expiry=time.time()+_retention()
    # Encrypt the payload and upsert it into SQLite, returning False on storage/vault failure.
    try:
        # Compute the keyed HMAC lookup hash for `(scope, prompt)`.
        key=_hash(scope,prompt)
        # Package scope, prompt, model, answer, and expiry into JSON and seal it with Windows DPAPI.
        envelope=seal(json.dumps(dict(scope=scope,prompt=prompt,model=model or '',answer=response,expiry=expiry),ensure_ascii=False))
        # Open the DB, ensure closure, and execute cleanup + upsert inside a transaction.
        with closing(db()) as c,c:
            # Remove any expired cache entries while we already have the database open.
            c.execute('DELETE FROM protected_answers WHERE expiry<=?',(time.time(),))
            # Insert or replace the encrypted cache entry for `(scope, key, model)`.
            c.execute('INSERT OR REPLACE INTO protected_answers VALUES(?,?,?,?,?)',(scope,key,model or '',envelope,expiry))
        # Return True to confirm the answer was securely cached.
        return True
    # Catch OS, vault, or SQLite failures so caching problems never crash the caller.
    except (OSError,ValueError,sqlite3.Error):
        # Return False to indicate the entry was not saved.
        return False
