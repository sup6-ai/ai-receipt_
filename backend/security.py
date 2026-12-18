"""Authentication primitives; no plaintext passwords or bearer tokens in database."""
import hashlib, hmac, secrets, os

def password_hash(password):
    salt=secrets.token_hex(16)
    digest=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600_000).hex()
    return salt+':'+digest

def verify_password(password,stored):
    try:
        salt,expected=stored.split(':')
        actual=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600_000).hex()
        return hmac.compare_digest(actual,expected)
    except (ValueError,TypeError,AttributeError): return False

def token(): return secrets.token_urlsafe(32)
def digest(value): return hashlib.sha256(value.encode()).hexdigest()

# Stable server-side secret, never included in client configuration or database rows.
# The local Docker deployment mounts a persistent private key volume. Hosted
# operators can mount a managed secret file instead. Never rotate implicitly.
def prompt_match_key():
    from pathlib import Path
    import tempfile
    from sqlalchemy.engine import make_url
    path=os.getenv('PROMPT_MATCH_KEY_FILE')
    if not path:
        db=make_url(os.getenv('DATABASE_URL','sqlite:///./receipt.db'))
        if db.get_backend_name()!='sqlite' or os.getenv('POSTGRES_PASSWORD'):
            raise RuntimeError('Configure PROMPT_MATCH_KEY_FILE')
        path=str(Path(db.database).resolve().with_suffix('.match-key'))
    target=Path(path)
    if not target.exists():
        if os.getenv('PROMPT_MATCH_MANAGED_KEY')=='1':
            raise RuntimeError('Managed matching key is missing')
        target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        fd,tmp=tempfile.mkstemp(dir=target.parent,prefix='.match-key-')
        try:
            with os.fdopen(fd,'wb') as f:
                f.write(secrets.token_bytes(32));f.flush();os.fsync(f.fileno())
            try:os.link(tmp,target)
            except FileExistsError:pass
        finally:os.unlink(tmp)
    key=target.read_bytes()
    if len(key)!=32:raise RuntimeError('Invalid matching key; restore the original secret')
    return key

def prompt_match_digest(scope, client_digest):
    return hmac.new(prompt_match_key(),('ai-receipt-match-v1\0'+scope+'\0'+client_digest).encode(),hashlib.sha256).hexdigest()
