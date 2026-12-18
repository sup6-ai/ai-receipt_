"""Private, Windows DPAPI-protected response cache.

Matching shared metadata is server-side; this cache never discloses other
members' answers. No plaintext fallback on platforms without a secure vault.
Legacy answers.sqlite3 is not opened or migrated silently.
"""
import sqlite3,time,json,os,sys,secrets,hashlib,hmac,tempfile,math
from contextlib import closing
from client import HOME
from features import SECRET
from device_vault import seal,unseal
from analysis_rules import cache_eligibility


def cache_supported():return sys.platform=='win32'


def _key():
    if not cache_supported():raise OSError('Private cache requires a supported OS vault')
    HOME.mkdir(parents=True,exist_ok=True,mode=0o700)
    path=HOME/'answer-cache.key'
    if not path.exists():
        fd,tmp=tempfile.mkstemp(dir=HOME,prefix='answer-key-')
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:f.write(seal(secrets.token_hex(32)));f.flush();os.fsync(f.fileno())
            try:os.link(tmp,path)
            except FileExistsError:pass
        finally:os.unlink(tmp)
    raw=bytes.fromhex(unseal(path.read_text(encoding='utf-8')))
    if len(raw)!=32:raise ValueError('Invalid local cache key')
    return raw


def _hash(scope,prompt):
    return hmac.new(_key(),json.dumps([scope,prompt],ensure_ascii=False,separators=(',',':')).encode(),hashlib.sha256).hexdigest()


def _retention():
    try:v=float(os.getenv('AI_RECEIPT_LOCAL_CACHE_TTL_SECONDS','604800'))
    except ValueError:return 604800
    return v if math.isfinite(v) and v>0 else 604800


def db():
    HOME.mkdir(parents=True,exist_ok=True,mode=0o700)
    c=sqlite3.connect(HOME/'answers-encrypted.sqlite3')
    c.execute('PRAGMA secure_delete=ON')
    c.execute('CREATE TABLE IF NOT EXISTS protected_answers (scope TEXT, hash TEXT, model TEXT, envelope TEXT NOT NULL, expiry REAL, PRIMARY KEY(scope,hash,model))')
    return c


def lookup(prompt,model,scope,embedding=None):
    # Exact private lookup only. Semantic detection is on the backend. There
    # is no guessed cosine threshold for automatically retrieving answers.
    if not cache_supported() or not cache_eligibility(prompt)[0] or SECRET.search(prompt):return None,None
    try:
        key=_hash(scope,prompt)
        with closing(db()) as c,c:
            c.execute('DELETE FROM protected_answers WHERE expiry<=?',(time.time(),))
            r=c.execute('SELECT envelope,expiry FROM protected_answers WHERE scope=? AND hash=? AND model=? AND expiry>?',(scope,key,model or '',time.time())).fetchone()
            if not r:return None,None
            data=json.loads(unseal(r[0]))
            # Bind decrypted content to the authenticated cache namespace and
            # verify expiry inside the envelope as well as in the index.
            if data['scope']!=scope or data['prompt']!=prompt or data['model']!=(model or '') or data['expiry']!=r[1] or data['expiry']<=time.time():return None,None
            answer=data['answer']
            if not isinstance(answer,str) or not answer.strip() or SECRET.search(answer):return None,None
            return answer,None
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):return None,None


def remember(prompt,model,response,scope,semantic=False):
    if not cache_supported():return False
    if not cache_eligibility(prompt)[0] or SECRET.search(prompt) or not isinstance(response,str) or SECRET.search(response):raise ValueError('Not eligible for private cache')
    if not response.strip():raise ValueError('Empty answer')
    expiry=time.time()+_retention()
    try:
        key=_hash(scope,prompt)
        envelope=seal(json.dumps(dict(scope=scope,prompt=prompt,model=model or '',answer=response,expiry=expiry),ensure_ascii=False))
        with closing(db()) as c,c:
            c.execute('DELETE FROM protected_answers WHERE expiry<=?',(time.time(),))
            c.execute('INSERT OR REPLACE INTO protected_answers VALUES(?,?,?,?,?)',(scope,key,model or '',envelope,expiry))
        return True
    except (OSError,ValueError,sqlite3.Error):return False
