# Module implementing the browser-initiated device enrolment HTTP endpoints using S256 proof-of-possession and atomic database state transitions.
"""Browser-initiated, explicitly approved device enrolment with S256 proof.
No token or verifier in a deep link. All state transitions are conditional and atomic.
"""
# Import standard-library modules: base64 (URL-safe encoding for S256 challenges), hashlib (SHA-256 hashing), hmac (constant-time digest comparison), re (regex), io (in-memory ZIP buffer), json (serializing connection metadata), zipfile (packaging portable setup ZIP), and urllib.parse (validating server origin URLs).
import base64, hashlib, hmac, re, io, json, zipfile, urllib.parse
# Import Path to locate downloadable setup templates and VS Code extension files relative to this module.
from pathlib import Path
# Import FastAPI error, dependency injection, and request primitives needed to define authenticated HTTP route handlers.
from fastapi import HTTPException, Depends, Request
# Import FastAPI response classes for serving static extension binaries and dynamically built ZIP archives.
from fastapi.responses import FileResponse, Response
# Import Pydantic schema base classes and field validators to strictly validate incoming JSON payloads.
from pydantic import BaseModel, ConfigDict, Field
# Import SQLAlchemy query builders for atomic conditional database reads, inserts, updates, and cleanups.
from sqlalchemy import select, insert, update, delete
# Import database engine, table definitions (`connections`, `users`, `sessions`), and ID/timestamp helpers from `store`.
from store import engine, connections as table, users, sessions, uid, ts
# Import cryptographic random token generation and SHA-256 hex digest helper from `security`.
from security import token, digest

# Why we need it: Ensures every request payload schema rejects unknown fields by default to prevent parameter injection.
# What it does: Defines a shared Pydantic `BaseModel` subclass configured with `extra='forbid'`.
class Strict(BaseModel):
    # Reject unexpected fields so a connection request cannot add hidden options.
    model_config = ConfigDict(extra='forbid')

# Why we need it: Validates the payload sent by a device claiming a browser-initiated connection request.
# What it does: Enforces 43-character URL-safe base64 formats for `ticket` and `challenge` and bounds the human-readable `label`.
class Claim(Strict):
    # The browser receives the ticket; the device uses it to claim the connection.
    ticket: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$')
    # The challenge is proof that this device knows its secret verifier.
    challenge: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$')
    # Validate that the device label is non-empty and within 120 characters so UI display stays bounded.
    label: str = Field(min_length=1, max_length=120)

# Why we need it: Validates the target server origin submitted when requesting a pre-configured portable setup archive.
# What it does: Restricts the `server` URL string length to 512 characters and forbids extra fields via `Strict`.
class Installer(Strict):
    # The server address must match the dashboard origin used by the browser.
    server: str = Field(max_length=512)

# Why we need it: Validates the PKCE-style secret verifier submitted by a device when exchanging an approved connection for a device token.
# What it does: Enforces an RFC 7636-compatible 43-to-128 character unreserved URL-safe verifier string.
class Exchange(Strict):
    # This secret is used once to prove possession of the challenge's matching key.
    verifier: str = Field(pattern=r'^[A-Za-z0-9._~-]{43,128}$')

# Why we need it: Converts a raw device `verifier` into its S256 challenge so the server can compare against the stored `challenge` without storing the verifier.
# What it does: Computes the SHA-256 digest of the ASCII-encoded `value`, base64url-encodes it, and strips trailing `=` padding.
def s256(value):
    # Hash the verifier using the S256 code-challenge method.
    return base64.urlsafe_b64encode(hashlib.sha256(value.encode('ascii')).digest()).decode().rstrip('=')

# Why we need it: Formats a database connection row for browser status polling without exposing internal hashes or expired active-looking states.
# What it does: Computes an effective public `state` (marking past-due non-terminal rows as `'expired'`) and returns safe metadata fields.
def public(row):
    # Hide expired states while keeping completed or cancelled states readable.
    state = row['state'] if row['expires'] > ts() or row['state'] in ('paired','configured','cancelled') else 'expired'
    # Return the public connection summary with an 8-character verification prefix of the S256 challenge for visual confirmation.
    return {'id':row['id'], 'state':state, 'label':row['label'],
            'verification':row['challenge'][:8] if row['challenge'] else None,
            'expires':row['expires']}

# Why we need it: Prevents one browser session from viewing, approving, or cancelling connection requests started in another session or by another user.
# What it does: Builds the SQLAlchemy filter tuple binding a query to the authenticated user's ID and browser session token hash.
def browser_scope(user):
    # This limits connection records to the same logged-in browser session.
    return (table.c.user_id==user['id'],table.c.browser_hash==user['token_hash'])

# Why we need it: Centralizes fetching a single connection record by ID (and optional scope filters) with a consistent 404 response when missing.
# What it does: Queries `connections` for `rid` matching `*scope`, raises HTTP 404 if absent, and returns the row mapping.
def get_row(c, rid, *scope):
    # Look up a connection and return a clear error if it does not exist or is not ours.
    row=c.execute(select(table).where(table.c.id==rid,*scope)).mappings().first()
    # Raise 404 when no matching row exists or when the caller's scope filters exclude it.
    if not row:
        # Abort with HTTP 404 so missing and unauthorized records are indistinguishable to callers.
        raise HTTPException(404,'Connection not found')
    # Return the matched connection row mapping to the caller.
    return row

# Why we need it: Wires all browser-initiated device enrolment and VS Code extension download routes onto the FastAPI app using injected auth, issuance, and rate-limiting helpers.
# What it does: Registers the `/api/connect/*` lifecycle endpoints and `/api/integration/vscode.vsix` download route on `app`.
def install(app, web_user, device, issue, throttle):
    # Register the browser and device connection endpoints on the application.
    # Why we need it: Initiates a browser-driven device enrolment flow and returns a one-time ticket for the device to claim.
    # What it does: Rate-limits the request, purges expired connection rows, cancels prior active requests for this browser session, and inserts a new `'pending'` connection.
    @app.post('/api/connect/start')
    def start(req:Request,u=Depends(web_user)):
        # Apply request rate limiting to prevent abuse of connection request creation.
        throttle(req)
        # Create a short-lived connection request. The raw ticket is never stored.
        # Generate a unique connection request identifier.
        rid=uid()
        # Generate a high-entropy one-time secret ticket to return once to the browser.
        ticket=token()
        # Set a 5-minute (300-second) expiration timestamp for this enrolment request.
        expires=ts()+300
        # Open an atomic database transaction to clean up old rows and insert the new request.
        with engine.begin() as c:
            # Remove expired connection records to keep the table clean.
            c.execute(delete(table).where(table.c.expires<=ts()))
            # Only one pending request per browser session: cancel older ones.
            c.execute(update(table).where(*browser_scope(u),table.c.state.in_(['pending','claimed','approved'])).values(state='cancelled'))
            # Persist the new connection request with only the hashed ticket (`ticket_hash`) stored at rest.
            c.execute(insert(table).values(id=rid,user_id=u['id'],browser_hash=u['token_hash'],ticket_hash=digest(ticket),state='pending',expires=expires))
        # Return the connection ID, raw one-time ticket, and expiry timestamp to the browser.
        return {'id':rid,'ticket':ticket,'expires':expires}

    # Why we need it: Lets users download a ready-to-run portable setup ZIP already bound to a fresh connection ticket and verified dashboard server URL.
    # What it does: Validates the target `server` origin, loads the base ZIP template, injects `connection.json`, and streams the archive as an attachment.
    @app.post('/api/connect/installer')
    def installer(d:Installer,req:Request,u=Depends(web_user)):
        # Accept only the real dashboard origin or a local address for development.
        # Parse the supplied server URL into scheme, host, path, and credentials components for strict validation.
        p=urllib.parse.urlsplit(d.server)
        # Reject URLs with embedded credentials, non-root paths, queries, fragments, missing hostnames, or insecure non-local HTTP schemes.
        if p.username or p.password or p.path not in ('','/') or p.query or p.fragment or not p.hostname or (p.scheme!='https' and not (p.scheme=='http' and p.hostname in ('localhost','127.0.0.1','::1'))):
            # Reject invalid or unsafe server URLs with HTTP 400.
            raise HTTPException(400,'Use the dashboard HTTPS origin or local HTTP')
        # Bind to the browser's actual origin when supplied.
        # Verify the HTTP `Origin` header matches the requested `server` URL to prevent cross-origin installer spoofing.
        if req.headers.get('origin') and req.headers['origin']!=d.server.rstrip('/'):
            # Abort with HTTP 400 when the request origin does not match the embedded server address.
            raise HTTPException(400,'Dashboard origin mismatch')
        # Locate the pre-built portable setup template ZIP inside the sibling `downloads` directory.
        path=Path(__file__).with_name('downloads')/'portable-setup-template.zip'
        # Ensure the template archive exists on disk before creating a connection ticket.
        if not path.is_file():
            # Return HTTP 503 because the server deployment lacks the portable setup template package.
            raise HTTPException(503,'Setup package unavailable')
        # Add this connection's details to a downloadable setup package.
        # Start a fresh pending connection request so the ZIP embeds a valid one-time ticket.
        result=start(req,u)
        # Load the template ZIP bytes into an in-memory buffer so we can append `connection.json` without modifying the template file.
        buffer=io.BytesIO(path.read_bytes())
        # Open the in-memory ZIP in append mode with deflate compression to inject connection metadata.
        with zipfile.ZipFile(buffer,'a',compression=zipfile.ZIP_DEFLATED) as archive:
            # Write `connection.json` containing the connection ID, ticket, expiry, and normalized server URL.
            archive.writestr('connection.json',json.dumps(result|{'server':d.server.rstrip('/')}))
        # Return the customized ZIP archive with `no-store` caching headers so the embedded ticket is never cached.
        return Response(buffer.getvalue(),media_type='application/zip',headers={'Content-Disposition':'attachment; filename="AI-Receipt-Connect.zip"','X-AI-Receipt-Connection':result['id'],'X-AI-Receipt-Expires':str(result['expires']),'Cache-Control':'no-store'})

    # Why we need it: Allows a device holding the one-time ticket to claim the connection request and register its S256 challenge and label.
    # What it does: Rate-limits the caller, sanitizes the device label, verifies the ticket and expiry, and atomically transitions the row from `'pending'` to `'claimed'`.
    @app.post('/api/connect/{rid}/claim')
    def claim(rid:str,d:Claim,req:Request):
        # Throttle claim attempts to protect tickets against brute-force guessing.
        throttle(req)
        # Clean up the device label and use a simple fallback name.
        # Strip non-printable characters, trim whitespace, truncate to 120 chars, and default to `'VS Code'` if empty.
        label=''.join(x for x in d.label if x.isprintable()).strip()[:120] or 'VS Code'
        # Open an atomic transaction to validate and claim the connection row.
        with engine.begin() as c:
            # Fetch the connection row or raise 404 if `rid` does not exist.
            row=get_row(c,rid)
            # Reject expired, non-pending, or ticket-mismatched requests using constant-time digest comparison.
            if row['expires']<=ts() or row['state']!='pending' or not hmac.compare_digest(row['ticket_hash'],digest(d.ticket)):
                # Inform the device that the ticket is no longer valid so the user must start a new flow.
                raise HTTPException(409,'Connection link expired or already used; start again')
            # Atomically change pending -> claimed so only one device can claim it.
            result=c.execute(update(table).where(table.c.id==rid,table.c.state=='pending',table.c.expires>ts(),table.c.ticket_hash==digest(d.ticket)).values(state='claimed',challenge=d.challenge,label=label))
            # Check `rowcount` in case a concurrent claim or expiry raced past the initial `get_row` read.
            if result.rowcount!=1:
                # Reject the losing concurrent request with HTTP 409.
                raise HTTPException(409,'Connection link already used')
        # Return the new state and 8-character challenge prefix for user verification in the UI.
        return {'state':'claimed','verification':d.challenge[:8]}

    # Why we need it: Lets the originating browser session poll the current state and verification code of its connection request.
    # What it does: Opens a read-only connection, enforces `browser_scope`, and returns the sanitized `public(row)` view.
    @app.get('/api/connect/{rid}/status')
    def status(rid:str,u=Depends(web_user)):
        # The browser polls this endpoint to see whether the device is waiting or complete.
        # Open a read-only database connection and return the scoped public status payload.
        with engine.connect() as c:
            # Fetch the connection scoped to the authenticated browser session and format it for public display.
            return public(get_row(c,rid,*browser_scope(u)))

    # Why we need it: Lets the logged-in browser user explicitly approve a claimed device before a device token can be issued.
    # What it does: Verifies ownership via `browser_scope` and atomically transitions the connection from `'claimed'` to `'approved'`.
    @app.post('/api/connect/{rid}/approve')
    def approve(rid:str,u=Depends(web_user)):
        # Open an atomic transaction to verify ownership and record user approval.
        with engine.begin() as c:
            # Ensure the connection exists and belongs to the caller's browser session (raises 404 otherwise).
            get_row(c,rid,*browser_scope(u))
            # The user authorizes this specific claimed device.
            changed=c.execute(update(table).where(table.c.id==rid,*browser_scope(u),table.c.state=='claimed',table.c.expires>ts()).values(state='approved'))
            # Fail if the request expired, was not yet claimed, or was already approved/cancelled.
            if changed.rowcount!=1:
                # Report HTTP 409 Conflict when the state transition cannot proceed.
                raise HTTPException(409,'Connection not awaiting approval or expired')
        # Confirm the connection is now in the `'approved'` state.
        return {'state':'approved'}

    # Why we need it: Allows the browser user to abort an in-progress connection request at any point prior to device pairing.
    # What it does: Verifies session ownership and atomically transitions `'pending'`, `'claimed'`, or `'approved'` rows to `'cancelled'`.
    @app.post('/api/connect/{rid}/cancel')
    def cancel(rid:str,u=Depends(web_user)):
        # Open an atomic transaction to cancel an unfinished connection request.
        with engine.begin() as c:
            # Confirm the connection exists within the caller's browser session before updating.
            get_row(c,rid,*browser_scope(u))
            # Stop the flow at any unfinished stage.
            changed=c.execute(update(table).where(table.c.id==rid,*browser_scope(u),table.c.state.in_(['pending','claimed','approved'])).values(state='cancelled'))
            # Reject cancellation if the flow already reached a terminal state (`paired`, `configured`, or `cancelled`).
            if changed.rowcount!=1:
                # Return HTTP 409 because the connection is already finalized.
                raise HTTPException(409,'Already completed or cancelled')
        # Confirm the connection is now cancelled.
        return {'state':'cancelled'}

    # Why we need it: Completes the device enrolment by verifying the device's S256 verifier and issuing a long-lived device credential once the browser user approves.
    # What it does: Checks proof-of-possession, returns `'pending_approval'` while `'claimed'`, re-validates the browser session and active user, marks the row `'paired'`, and issues/binds the device token.
    @app.post('/api/connect/{rid}/exchange')
    def exchange(rid:str,d:Exchange,req:Request):
        # Open an atomic transaction so state check, pairing transition, and credential issuance commit together.
        with engine.begin() as c:
            # Look up the connection request by ID regardless of browser session, since the device calls this endpoint.
            row=get_row(c,rid)
            # Verify that the device knows the secret behind the browser's challenge.
            if not row['challenge'] or not hmac.compare_digest(row['challenge'],s256(d.verifier)):
                # Rate-limit failed proof attempts to prevent verifier brute-forcing.
                throttle(req)
                # Reject the device with HTTP 403 when the S256 proof does not match.
                raise HTTPException(403,'Invalid connection proof')
            # Reject expired requests or states other than `'claimed'` (waiting) and `'approved'` (ready to pair).
            if row['expires']<=ts() or row['state'] not in ('claimed','approved'):
                # Return HTTP 409 because this connection can no longer be exchanged.
                raise HTTPException(409,'Connection expired, cancelled or already used')
            # Claimed but not approved: wait until the browser owner approves it.
            if row['state']=='claimed':
                # Tell the polling device to keep waiting for explicit browser approval.
                return {'state':'pending_approval'}
            # Browser session must still be valid; a logged-out or demoted account cannot enrol.
            # Query for an active, unexpired web session matching the one that initiated this connection.
            browser=c.execute(select(sessions.c.token_hash).where(sessions.c.token_hash==row['browser_hash'],sessions.c.kind=='web',sessions.c.user_id==row['user_id'],sessions.c.expires>ts())).first()
            # Query for the authorising user and confirm their account is still active.
            u=c.execute(select(users).where(users.c.id==row['user_id'],users.c.active==True)).mappings().first()
            # Abort enrolment if the browser session ended or the user was deactivated after approval.
            if not browser or not u:
                # Deny token issuance with HTTP 403 when the authorising session or account is invalid.
                raise HTTPException(403,'Authorising account no longer available')
            # Atomically mark the connection paired, then issue the device credential.
            changed=c.execute(update(table).where(table.c.id==rid,table.c.state=='approved',table.c.expires>ts()).values(state='paired'))
            # Guard against concurrent exchange calls racing to mint duplicate device tokens.
            if changed.rowcount!=1:
                # Reject duplicate exchange attempts with HTTP 409.
                raise HTTPException(409,'Connection already used')
            # Issue a new device session token for the approved user and sanitized device label.
            result=issue(c,u,'device',row['label'])
            # Store only a digest of the device token, not the token itself.
            c.execute(update(table).where(table.c.id==rid).values(device_hash=digest(result['token'])))
            # Return the `'paired'` status merged with the newly issued device token payload.
            return {'state':'paired',**result}

    # Why we need it: Allows a newly paired device to confirm that local configuration succeeded, completing the UI onboarding checklist.
    # What it does: Requires the newly issued `device` auth dependency and atomically transitions the matching connection from `'paired'` to `'configured'`.
    @app.post('/api/connect/{rid}/configured')
    def configured(rid:str,u=Depends(device)):
        # The device reports that setup is finished and is now fully usable.
        # Open an atomic transaction to transition the connection from `'paired'` to `'configured'`.
        with engine.begin() as c:
            # Update only if the request ID, user ID, device token hash, `'paired'` state, and expiry all match.
            result=c.execute(update(table).where(table.c.id==rid,table.c.user_id==u['id'],table.c.device_hash==u['token_hash'],table.c.state=='paired',table.c.expires>ts()).values(state='configured'))
            # Reject if the connection is already configured, expired, or belongs to a different device token.
            if result.rowcount!=1:
                # Return HTTP 409 Conflict when the connection cannot be marked configured.
                raise HTTPException(409,'Connection not active')
        # Acknowledge that device configuration is recorded.
        return {'state':'configured'}

    # Why we need it: Serves the packaged VS Code extension VSIX directly from the backend so users can install the integration from the dashboard.
    # What it does: Checks for `downloads/ai-receipt-connect.vsix` on disk and streams it as a binary file download, or raises 404 if absent.
    @app.get('/api/integration/vscode.vsix')
    def download_extension():
        # Resolve the expected VSIX file path inside the sibling `downloads` folder.
        path=Path(__file__).with_name('downloads')/'ai-receipt-connect.vsix'
        # Verify the VSIX artifact exists before attempting to stream it.
        if not path.is_file():
            # Return HTTP 404 when the extension package has not been deployed on the server.
            raise HTTPException(404,'Extension package not installed on this server')
        # Serve the VSIX binary as an `application/octet-stream` attachment.
        return FileResponse(path,media_type='application/octet-stream',filename='ai-receipt-connect.vsix')
