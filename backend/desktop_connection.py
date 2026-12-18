"""Device-initiated browser approval. No downloadable tickets or bearer tokens in URLs.
Custom first-party protocol inspired by device authorization and S256 proof.
"""
import hmac
from pathlib import Path
from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import Field
from sqlalchemy import select, insert, update, delete
from store import engine, desktop_requests as table, sessions, users, ts, uid
from security import token, digest
from connection_flow import Strict, Exchange, s256

class Start(Strict):
    challenge: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$')
    label: str = Field(min_length=1,max_length=120)

class BrowserProof(Strict):
    proof: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$')

def find(c, rid):
    row=c.execute(select(table).where(table.c.id==rid)).mappings().first()
    if not row: raise HTTPException(404,'Connection not found. Start again in AI Receipt Setup.')
    return row

def verify_browser(c,rid,proof,req,throttle):
    row=find(c,rid)
    if not hmac.compare_digest(row['browser_proof_hash'],digest(proof)):
        throttle(req);raise HTTPException(403,'Invalid approval link')
    if row['expires']<=ts():raise HTTPException(410,'Connection expired. Click Connect again in AI Receipt Setup.')
    return row

def install(app,web_user,issue,throttle):
    @app.post('/api/desktop/start')
    def start(d:Start,req:Request):
        throttle(req)
        rid=uid();proof=token();expires=ts()+900
        label=''.join(x for x in d.label if x.isprintable()).strip()[:120] or 'AI Receipt device'
        with engine.begin() as c:
            c.execute(delete(table).where(table.c.expires<=ts()))
            c.execute(insert(table).values(id=rid,browser_proof_hash=digest(proof),challenge=d.challenge,label=label,state='pending',expires=expires))
        return {'id':rid,'browser_proof':proof,'expires':expires,'interval':3}

    @app.post('/api/desktop/{rid}/review')
    def review(rid:str,d:BrowserProof,req:Request,u=Depends(web_user)):
        with engine.connect() as c:
            row=verify_browser(c,rid,d.proof,req,throttle)
            if row['state']!='pending':raise HTTPException(409,'This request is no longer awaiting approval')
            return {'label':row['label'],'verification':row['challenge'][:8],'expires':row['expires']}

    @app.post('/api/desktop/{rid}/approve')
    def approve(rid:str,d:BrowserProof,req:Request,u=Depends(web_user)):
        with engine.begin() as c:
            verify_browser(c,rid,d.proof,req,throttle)
            changed=c.execute(update(table).where(table.c.id==rid,table.c.state=='pending',table.c.expires>ts(),table.c.browser_proof_hash==digest(d.proof)).values(state='approved',user_id=u['id'],browser_hash=u['token_hash']))
            if changed.rowcount!=1:raise HTTPException(409,'Request already resolved')
        return {'state':'approved'}

    @app.post('/api/desktop/{rid}/decline')
    def decline(rid:str,d:BrowserProof,req:Request,u=Depends(web_user)):
        with engine.begin() as c:
            verify_browser(c,rid,d.proof,req,throttle)
            changed=c.execute(update(table).where(table.c.id==rid,table.c.state=='pending',table.c.expires>ts()).values(state='cancelled'))
            if changed.rowcount!=1:raise HTTPException(409,'Request already resolved')
        return {'state':'cancelled'}

    @app.post('/api/desktop/{rid}/exchange')
    def exchange(rid:str,d:Exchange,req:Request):
        with engine.begin() as c:
            row=find(c,rid)
            if not hmac.compare_digest(row['challenge'],s256(d.verifier)):
                throttle(req);raise HTTPException(403,'Invalid device proof')
            if row['expires']<=ts():raise HTTPException(410,'Connection expired. Click Connect again.')
            if row['state']=='pending':return {'state':'pending_approval'}
            if row['state']!='approved':raise HTTPException(409,'Connection declined, cancelled or already used. Click Connect again.')
            browser=c.execute(select(sessions.c.token_hash).where(sessions.c.token_hash==row['browser_hash'],sessions.c.kind=='web',sessions.c.user_id==row['user_id'],sessions.c.expires>ts())).first()
            user=c.execute(select(users).where(users.c.id==row['user_id'],users.c.active==True)).mappings().first()
            if not browser or not user:raise HTTPException(403,'Authorising account is no longer available. Sign in again.')
            changed=c.execute(update(table).where(table.c.id==rid,table.c.state=='approved',table.c.expires>ts()).values(state='paired'))
            if changed.rowcount!=1:raise HTTPException(409,'Connection already used')
            return {'state':'paired',**issue(c,user,'device',row['label'])}

    @app.get('/api/desktop/download-status')
    def download_status():
        return {'windows':(Path(__file__).with_name('downloads')/'AIReceipt-Setup.exe').is_file()}

    @app.get('/api/desktop/windows.exe')
    def download():
        p=Path(__file__).with_name('downloads')/'AIReceipt-Setup.exe'
        if not p.is_file():raise HTTPException(503,'Windows installer has not been published by the service operator')
        return FileResponse(p,media_type='application/octet-stream',filename='AIReceipt-Setup.exe')

    @app.get("/api/desktop/setup.zip")
    def desktop_setup():
        path = Path(__file__).with_name("downloads") / "desktop-setup.zip"
        if not path.is_file():
            raise HTTPException(503, "Desktop setup unavailable")
        return FileResponse(path, media_type="application/zip", filename="AI-Receipt-Desktop.zip")
