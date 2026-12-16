# Module implementing the device-initiated desktop approval flow using S256 device proof, browser approval proof, and Windows installer endpoints.
"""Device-initiated browser approval. No downloadable tickets or bearer tokens in URLs.
Custom first-party protocol inspired by device authorization and S256 proof.
"""
# Import standard-library hmac for constant-time digest comparison of browser proofs and device challenges.
import hmac
# Import Path to locate the Windows desktop installer executable relative to this module.
from pathlib import Path
# Import FastAPI dependency injection, HTTP error, and request primitives for route definitions.
from fastapi import Depends, HTTPException, Request
# Import FileResponse to stream the Windows installer binary when available.
from fastapi.responses import FileResponse
# Import Pydantic Field for regex and length validation on request models.
from pydantic import Field
# Import SQLAlchemy query builders for atomic conditional database operations on desktop connection requests.
from sqlalchemy import select, insert, update, delete
# Import database engine, table handles (`desktop_requests`, `sessions`, `users`), and timestamp/ID helpers from `store`.
from store import engine, desktop_requests as table, sessions, users, ts, uid
# Import cryptographic token generator and SHA-256 hex digest helper from `security`.
from security import token, digest
# Import shared strict schema base, S256 verifier exchange schema, and S256 hash helper from `connection_flow`.
from connection_flow import Strict, Exchange, s256

# Why we need it: Validates the payload sent by a desktop client when initiating a device-driven browser approval request.
# What it does: Requires a 43-character base64url S256 `challenge` and a bounded 1-to-120 character `label`.
class Start(Strict):
    # Enforce 43-character URL-safe base64 SHA-256 challenge format matching PKCE S256.
    challenge: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$')
    # Require a non-empty device label up to 120 characters for browser approval UI display.
    label: str = Field(min_length=1,max_length=120)

# Why we need it: Validates the one-time browser approval proof passed when reviewing, approving, or declining a desktop request.
# What it does: Enforces a 43-character URL-safe base64 string for `proof` and rejects unknown fields via `Strict`.
class BrowserProof(Strict):
    # Enforce exact 43-character token format matching `security.token()`.
    proof: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$')

# Why we need it: Centralizes fetching a desktop connection request by ID with a helpful setup error if missing.
# What it does: Queries `desktop_requests` by `rid`, raises HTTP 404 if not found, and returns the row mapping.
def find(c, rid):
    # Look up the desktop connection request row matching `rid`.
    row=c.execute(select(table).where(table.c.id==rid)).mappings().first()
    # Raise HTTP 404 if the request ID is unknown or was purged after expiry.
    if not row:
        # Prompt the user to restart the flow in AI Receipt Setup.
        raise HTTPException(404,'Connection not found. Start again in AI Receipt Setup.')
    # Return the located desktop request mapping.
    return row

# Why we need it: Authenticates a browser's review/approve/decline call against the request's hashed browser proof and checks expiration.
# What it does: Loads the row, compares `browser_proof_hash` in constant time (rate-limiting mismatches), checks `expires`, and returns the row.
def verify_browser(c,rid,proof,req,throttle):
    # Fetch the desktop request row or abort with 404 if missing.
    row=find(c,rid)
    # Verify the submitted browser proof matches the stored SHA-256 digest in constant time.
    if not hmac.compare_digest(row['browser_proof_hash'],digest(proof)):
        # Rate-limit invalid proof attempts to prevent guessing approval links.
        throttle(req)
        # Reject mismatched approval links with HTTP 403.
        raise HTTPException(403,'Invalid approval link')
    # Reject requests whose approval window has already elapsed.
    if row['expires']<=ts():
        # Return HTTP 410 Gone so the user knows to click Connect again.
        raise HTTPException(410,'Connection expired. Click Connect again in AI Receipt Setup.')
    # Return the validated desktop request row for subsequent state updates.
    return row

# Why we need it: Attaches all device-initiated desktop approval and Windows installer download endpoints to the FastAPI application.
# What it does: Registers the `/api/desktop/*` lifecycle and download routes using injected auth, token-issuance, and throttling callbacks.
def install(app,web_user,issue,throttle):
    # Why we need it: Starts a new device-initiated desktop pairing request without any pre-existing user session or deep-link token.
    # What it does: Rate-limits, generates a request ID and browser approval proof, cleans expired rows, stores hashes in `'pending'` state, and returns polling/approval details.
    @app.post('/api/desktop/start')
    def start(d:Start,req:Request):
        # Throttle start requests to prevent flooding the desktop requests table.
        throttle(req)
        # Generate a unique desktop connection request identifier.
        rid=uid()
        # Generate a one-time secret proof for the browser approval URL.
        proof=token()
        # Set a 15-minute (900-second) expiration window for the user to approve in the browser.
        expires=ts()+900
        # Strip non-printable characters from the device label, trim whitespace, cap at 120 chars, and fall back to `'AI Receipt device'`.
        label=''.join(x for x in d.label if x.isprintable()).strip()[:120] or 'AI Receipt device'
        # Open an atomic database transaction to purge stale rows and insert the new request.
        with engine.begin() as c:
            # Delete expired desktop requests so old records do not accumulate.
            c.execute(delete(table).where(table.c.expires<=ts()))
            # Insert the `'pending'` request storing only the SHA-256 digest of `proof` alongside the device's `challenge`.
            c.execute(insert(table).values(id=rid,browser_proof_hash=digest(proof),challenge=d.challenge,label=label,state='pending',expires=expires))
        # Return the request ID, browser proof, expiry timestamp, and recommended 3-second polling interval.
        return {'id':rid,'browser_proof':proof,'expires':expires,'interval':3}

    # Why we need it: Lets the logged-in browser user inspect the device label and 8-char verification code before approving or declining.
    # What it does: Verifies the browser session and proof, ensures the request is still `'pending'`, and returns safe review metadata.
    @app.post('/api/desktop/{rid}/review')
    def review(rid:str,d:BrowserProof,req:Request,u=Depends(web_user)):
        # Open a read-only database connection to validate the approval request.
        with engine.connect() as c:
            # Check request existence, browser proof digest, and expiration.
            row=verify_browser(c,rid,d.proof,req,throttle)
            # Ensure only `'pending'` requests can be reviewed for approval.
            if row['state']!='pending':
                # Reject already-approved, declined, or paired requests with HTTP 409.
                raise HTTPException(409,'This request is no longer awaiting approval')
            # Return the sanitized device label, 8-char challenge verification prefix, and expiry timestamp.
            return {'label':row['label'],'verification':row['challenge'][:8],'expires':row['expires']}

    # Why we need it: Records explicit browser-user consent to bind a pending desktop request to their authenticated user and session.
    # What it does: Verifies the browser proof and atomically updates the row from `'pending'` to `'approved'`, recording `user_id` and `browser_hash`.
    @app.post('/api/desktop/{rid}/approve')
    def approve(rid:str,d:BrowserProof,req:Request,u=Depends(web_user)):
        # Open an atomic transaction so approval state and user binding commit together.
        with engine.begin() as c:
            # Validate request existence, browser proof, and expiry before attempting the state transition.
            verify_browser(c,rid,d.proof,req,throttle)
            # Atomically mark the request `'approved'` and attach the approving user and browser session hash.
            changed=c.execute(update(table).where(table.c.id==rid,table.c.state=='pending',table.c.expires>ts(),table.c.browser_proof_hash==digest(d.proof)).values(state='approved',user_id=u['id'],browser_hash=u['token_hash']))
            # Verify exactly one row transitioned in case another request resolved or expired it concurrently.
            if changed.rowcount!=1:
                # Report HTTP 409 Conflict when the request is no longer pending.
                raise HTTPException(409,'Request already resolved')
        # Confirm approval succeeded.
        return {'state':'approved'}

    # Why we need it: Lets the browser user explicitly reject an unwanted desktop connection request.
    # What it does: Verifies the browser proof and atomically transitions `'pending'` to `'cancelled'`.
    @app.post('/api/desktop/{rid}/decline')
    def decline(rid:str,d:BrowserProof,req:Request,u=Depends(web_user)):
        # Open an atomic transaction to cancel the pending desktop request.
        with engine.begin() as c:
            # Validate request existence, browser proof, and expiry before cancelling.
            verify_browser(c,rid,d.proof,req,throttle)
            # Atomically transition the state from `'pending'` to `'cancelled'`.
            changed=c.execute(update(table).where(table.c.id==rid,table.c.state=='pending',table.c.expires>ts()).values(state='cancelled'))
            # Fail with conflict if the request was already approved, cancelled, or expired.
            if changed.rowcount!=1:
                # Report HTTP 409 Conflict when the request was already resolved.
                raise HTTPException(409,'Request already resolved')
        # Confirm the request is now cancelled.
        return {'state':'cancelled'}

    # Why we need it: Lets the polling desktop client exchange its S256 verifier for a device token once the browser user approves.
    # What it does: Verifies the S256 proof, returns `'pending_approval'` while `'pending'`, validates the approving session/user, marks `'paired'`, and issues a device token.
    @app.post('/api/desktop/{rid}/exchange')
    def exchange(rid:str,d:Exchange,req:Request):
        # Open an atomic transaction so pairing state transition and credential issuance happen together.
        with engine.begin() as c:
            # Fetch the desktop connection request by ID.
            row=find(c,rid)
            # Verify the desktop client's `verifier` hashes via S256 to the stored `challenge`.
            if not hmac.compare_digest(row['challenge'],s256(d.verifier)):
                # Rate-limit invalid device proof attempts to block brute-force guessing.
                throttle(req)
                # Reject the caller with HTTP 403 when the S256 proof fails.
                raise HTTPException(403,'Invalid device proof')
            # Reject expired desktop requests with HTTP 410 Gone.
            if row['expires']<=ts():
                # Instruct the user to restart connection from the desktop app.
                raise HTTPException(410,'Connection expired. Click Connect again.')
            # If the user has not yet acted in the browser, tell the desktop client to keep polling.
            if row['state']=='pending':
                # Return non-error polling status `'pending_approval'`.
                return {'state':'pending_approval'}
            # Reject cancelled, declined, or already-paired requests so tokens can never be issued twice.
            if row['state']!='approved':
                # Return HTTP 409 Conflict for non-approved terminal states.
                raise HTTPException(409,'Connection declined, cancelled or already used. Click Connect again.')
            # Confirm the approving browser web session is still active and unexpired.
            browser=c.execute(select(sessions.c.token_hash).where(sessions.c.token_hash==row['browser_hash'],sessions.c.kind=='web',sessions.c.user_id==row['user_id'],sessions.c.expires>ts())).first()
            # Confirm the approving user record still exists and remains active.
            user=c.execute(select(users).where(users.c.id==row['user_id'],users.c.active==True)).mappings().first()
            # Abort pairing if the authorising session logged out or the account was disabled.
            if not browser or not user:
                # Deny token issuance with HTTP 403 and prompt the user to sign in again.
                raise HTTPException(403,'Authorising account is no longer available. Sign in again.')
            # Atomically transition `'approved'` -> `'paired'` so concurrent polls cannot mint duplicate tokens.
            changed=c.execute(update(table).where(table.c.id==rid,table.c.state=='approved',table.c.expires>ts()).values(state='paired'))
            # Reject the request if a concurrent call already consumed the `'approved'` state.
            if changed.rowcount!=1:
                # Return HTTP 409 Conflict when the connection was already used.
                raise HTTPException(409,'Connection already used')
            # Issue a new device token for the approving user and merge it with `'paired'` status.
            return {'state':'paired',**issue(c,user,'device',row['label'])}

    # Why we need it: Lets the frontend know whether a Windows desktop installer is hosted on this server before showing download buttons.
    # What it does: Checks for `downloads/AIReceipt-Setup.exe` and returns a boolean availability flag.
    @app.get('/api/desktop/download-status')
    def download_status():
        # Check on disk whether the Windows installer executable exists and return its availability flag.
        return {'windows':(Path(__file__).with_name('downloads')/'AIReceipt-Setup.exe').is_file()}

    # Why we need it: Serves the Windows desktop setup executable directly from the backend when published.
    # What it does: Verifies `downloads/AIReceipt-Setup.exe` exists and streams it as a binary download, or raises HTTP 503 if unavailable.
    @app.get('/api/desktop/windows.exe')
    def download():
        # Resolve the expected Windows installer path inside the sibling `downloads` directory.
        p=Path(__file__).with_name('downloads')/'AIReceipt-Setup.exe'
        # Ensure the installer file is present before attempting to serve it.
        if not p.is_file():
            # Return HTTP 503 Service Unavailable when the operator has not published the installer.
            raise HTTPException(503,'Windows installer has not been published by the service operator')
        # Stream the installer executable with `application/octet-stream` and its canonical filename.
        return FileResponse(p,media_type='application/octet-stream',filename='AIReceipt-Setup.exe')
