"""Browser-initiated, explicitly approved device enrolment with S256 proof.
No token or verifier in a deep link. All state transitions are conditional and atomic.
"""
import base64, hashlib, hmac, re, io, json, zipfile, urllib.parse
from pathlib import Path
from fastapi import HTTPException, Depends, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, insert, update, delete
from store import engine, connections as table, users, sessions, uid, ts
from security import token, digest

class Strict(BaseModel):
    # Reject unexpected fields so a connection request cannot add hidden options.
    model_config = ConfigDict(extra='forbid')

class Claim(Strict):
    # The browser receives the ticket; the device uses it to claim the connection.
    ticket: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$')
    # The challenge is proof that this device knows its secret verifier.
    challenge: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$')
    label: str = Field(min_length=1, max_length=120)

class Installer(Strict):
    # The server address must match the dashboard origin used by the browser.
    server: str = Field(max_length=512)

class Exchange(Strict):
    # This secret is used once to prove possession of the challenge's matching key.
    verifier: str = Field(pattern=r'^[A-Za-z0-9._~-]{43,128}$')

def s256(value):
    # Hash the verifier using the S256 code-challenge method.
    return base64.urlsafe_b64encode(hashlib.sha256(value.encode('ascii')).digest()).decode().rstrip('=')

def public(row):
    # Hide expired states while keeping completed or cancelled states readable.
    state = row['state'] if row['expires'] > ts() or row['state'] in ('paired','configured','cancelled') else 'expired'
    return {'id':row['id'], 'state':state, 'label':row['label'],
            'verification':row['challenge'][:8] if row['challenge'] else None,
            'expires':row['expires']}

def browser_scope(user):
    # This limits connection records to the same logged-in browser session.
    return (table.c.user_id==user['id'],table.c.browser_hash==user['token_hash'])

def get_row(c, rid, *scope):
    # Look up a connection and return a clear error if it does not exist or is not ours.
    row=c.execute(select(table).where(table.c.id==rid,*scope)).mappings().first()
    if not row: raise HTTPException(404,'Connection not found')
    return row

def install(app, web_user, device, issue, throttle):
    # Register the browser and device connection endpoints on the application.
    @app.post('/api/connect/start')
    def start(req:Request,u=Depends(web_user)):
        throttle(req)
        # Create a short-lived connection request. The raw ticket is never stored.
        rid=uid(); ticket=token(); expires=ts()+300
        with engine.begin() as c:
            c.execute(delete(table).where(table.c.expires<=ts()))
            # Only one pending request per browser session: cancel older ones.
            c.execute(update(table).where(*browser_scope(u),table.c.state.in_(['pending','claimed','approved'])).values(state='cancelled'))
            c.execute(insert(table).values(id=rid,user_id=u['id'],browser_hash=u['token_hash'],ticket_hash=digest(ticket),state='pending',expires=expires))
        return {'id':rid,'ticket':ticket,'expires':expires}

    @app.post('/api/connect/installer')
    def installer(d:Installer,req:Request,u=Depends(web_user)):
        # Accept only the real dashboard origin or a local address for development.
        p=urllib.parse.urlsplit(d.server)
        if p.username or p.password or p.path not in ('','/') or p.query or p.fragment or not p.hostname or (p.scheme!='https' and not (p.scheme=='http' and p.hostname in ('localhost','127.0.0.1','::1'))):
            raise HTTPException(400,'Use the dashboard HTTPS origin or local HTTP')
        # Bind to the browser's actual origin when supplied.
        if req.headers.get('origin') and req.headers['origin']!=d.server.rstrip('/'):
            raise HTTPException(400,'Dashboard origin mismatch')
        path=Path(__file__).with_name('downloads')/'portable-setup-template.zip'
        if not path.is_file():raise HTTPException(503,'Setup package unavailable')
        # Add this connection's details to a downloadable setup package.
        result=start(req,u)
        buffer=io.BytesIO(path.read_bytes())
        with zipfile.ZipFile(buffer,'a',compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('connection.json',json.dumps(result|{'server':d.server.rstrip('/')}))
        return Response(buffer.getvalue(),media_type='application/zip',headers={'Content-Disposition':'attachment; filename="AI-Receipt-Connect.zip"','X-AI-Receipt-Connection':result['id'],'X-AI-Receipt-Expires':str(result['expires']),'Cache-Control':'no-store'})

    @app.post('/api/connect/{rid}/claim')
    def claim(rid:str,d:Claim,req:Request):
        throttle(req)
        # Clean up the device label and use a simple fallback name.
        label=''.join(x for x in d.label if x.isprintable()).strip()[:120] or 'VS Code'
        with engine.begin() as c:
            row=get_row(c,rid)
            if row['expires']<=ts() or row['state']!='pending' or not hmac.compare_digest(row['ticket_hash'],digest(d.ticket)):
                raise HTTPException(409,'Connection link expired or already used; start again')
            # Atomically change pending -> claimed so only one device can claim it.
            result=c.execute(update(table).where(table.c.id==rid,table.c.state=='pending',table.c.expires>ts(),table.c.ticket_hash==digest(d.ticket)).values(state='claimed',challenge=d.challenge,label=label))
            if result.rowcount!=1:raise HTTPException(409,'Connection link already used')
        return {'state':'claimed','verification':d.challenge[:8]}

    @app.get('/api/connect/{rid}/status')
    def status(rid:str,u=Depends(web_user)):
        # The browser polls this endpoint to see whether the device is waiting or complete.
        with engine.connect() as c:return public(get_row(c,rid,*browser_scope(u)))

    @app.post('/api/connect/{rid}/approve')
    def approve(rid:str,u=Depends(web_user)):
        with engine.begin() as c:
            get_row(c,rid,*browser_scope(u))
            # The user authorizes this specific claimed device.
            changed=c.execute(update(table).where(table.c.id==rid,*browser_scope(u),table.c.state=='claimed',table.c.expires>ts()).values(state='approved'))
            if changed.rowcount!=1:raise HTTPException(409,'Connection not awaiting approval or expired')
        return {'state':'approved'}

    @app.post('/api/connect/{rid}/cancel')
    def cancel(rid:str,u=Depends(web_user)):
        with engine.begin() as c:
            get_row(c,rid,*browser_scope(u))
            # Stop the flow at any unfinished stage.
            changed=c.execute(update(table).where(table.c.id==rid,*browser_scope(u),table.c.state.in_(['pending','claimed','approved'])).values(state='cancelled'))
            if changed.rowcount!=1:raise HTTPException(409,'Already completed or cancelled')
        return {'state':'cancelled'}

    @app.post('/api/connect/{rid}/exchange')
    def exchange(rid:str,d:Exchange,req:Request):
        with engine.begin() as c:
            row=get_row(c,rid)
            # Verify that the device knows the secret behind the browser's challenge.
            if not row['challenge'] or not hmac.compare_digest(row['challenge'],s256(d.verifier)):
                throttle(req);raise HTTPException(403,'Invalid connection proof')
            if row['expires']<=ts() or row['state'] not in ('claimed','approved'):
                raise HTTPException(409,'Connection expired, cancelled or already used')
            # Claimed but not approved: wait until the browser owner approves it.
            if row['state']=='claimed':return {'state':'pending_approval'}
            # Browser session must still be valid; a logged-out or demoted account cannot enrol.
            browser=c.execute(select(sessions.c.token_hash).where(sessions.c.token_hash==row['browser_hash'],sessions.c.kind=='web',sessions.c.user_id==row['user_id'],sessions.c.expires>ts())).first()
            u=c.execute(select(users).where(users.c.id==row['user_id'],users.c.active==True)).mappings().first()
            if not browser or not u:raise HTTPException(403,'Authorising account no longer available')
            # Atomically mark the connection paired, then issue the device credential.
            changed=c.execute(update(table).where(table.c.id==rid,table.c.state=='approved',table.c.expires>ts()).values(state='paired'))
            if changed.rowcount!=1:raise HTTPException(409,'Connection already used')
            result=issue(c,u,'device',row['label'])
            # Store only a digest of the device token, not the token itself.
            c.execute(update(table).where(table.c.id==rid).values(device_hash=digest(result['token'])))
            return {'state':'paired',**result}

    @app.post('/api/connect/{rid}/configured')
    def configured(rid:str,u=Depends(device)):
        # The device reports that setup is finished and is now fully usable.
        with engine.begin() as c:
            result=c.execute(update(table).where(table.c.id==rid,table.c.user_id==u['id'],table.c.device_hash==u['token_hash'],table.c.state=='paired',table.c.expires>ts()).values(state='configured'))
            if result.rowcount!=1:raise HTTPException(409,'Connection not active')
        return {'state':'configured'}

    @app.get('/api/integration/vscode.vsix')
    def download_extension():
        path=Path(__file__).with_name('downloads')/'ai-receipt-connect.vsix'
        if not path.is_file():raise HTTPException(404,'Extension package not installed on this server')
        return FileResponse(path,media_type='application/octet-stream',filename='ai-receipt-connect.vsix')
