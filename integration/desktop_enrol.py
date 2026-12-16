# ==============================================================================
# File: integration/desktop_enrol.py
# Role in project: PKCE-style browser pairing flow and user-friendly error
#                  formatter for the AI Receipt desktop setup application.
# Responsibilities:
#   1. Derive a URL-safe SHA-256 challenge (`proof`) from a local random verifier.
#   2. Initiate desktop pairing via `/api/desktop/start`, open the dashboard
#      approval link in the user's browser, and notify the UI with a short code.
#   3. Poll `/api/desktop/<id>/exchange` with backoff until paired, cancelled,
#      or expired, then verify the returned token represents a `'device'` session.
#   4. Translate low-level HTTP, network, and OS exceptions into safe, concise
#      error messages without logging credentials.
# ==============================================================================
"""Fresh, reusable browser approval with clear errors and no credential logging."""
# Import standard encoding, hashing, CSPRNG, hostname, timing, HTTP/URL, and JSON modules.
import base64,hashlib,secrets,socket,time,urllib.error,urllib.parse,json
# Import the authenticated HTTP helper (`request`) and server origin validator (`validate_url`).
from client import request,validate_url

# Compute an unpadded URL-safe Base64 SHA-256 digest from an ASCII verifier string (PKCE S256 challenge).
def proof(v):return base64.urlsafe_b64encode(hashlib.sha256(v.encode('ascii')).digest()).decode().rstrip('=')

# Convert an HTTP, network, or local OS exception into a concise, non-sensitive message for the setup UI.
def friendly(error):
    # Handle HTTP status errors returned by the AI Receipt backend.
    if isinstance(error,urllib.error.HTTPError):
        # Attempt to read a bounded JSON error body to surface the backend's `detail` string if safe.
        try:
            # Read at most 8 KiB from the error stream, parse JSON, and extract the `detail` field.
            body=json.loads(error.read(8192));detail=body.get('detail')
            # Return the HTTP status code and detail message when `detail` is a reasonably short string.
            if isinstance(detail,str) and len(detail)<400:return f'HTTP {error.code}: {detail}'
        # Ignore malformed or unreadable error bodies and fall back to a generic HTTP message.
        except Exception:pass
        # Return a clean fallback message showing only the HTTP status code.
        return f'HTTP {error.code}. Check the dashboard and try again.'
    # Handle connection failures, DNS/URL transport issues, and timeouts cleanly.
    if isinstance(error,(urllib.error.URLError,TimeoutError,ConnectionError)):
        # Tell the user that the AI Receipt server could not be reached.
        return 'Cannot reach AI Receipt. Check the dashboard address and that the server is running.'
    # Handle validation, missing-file, permission, and OS errors by truncating the exception text to 300 chars.
    if isinstance(error,(ValueError,FileNotFoundError,PermissionError,OSError)):
        # Return the bounded string message from the local validation or filesystem error.
        return str(error)[:300]
    # Fall back to reporting only the exception class name so internal tracebacks or tokens never surface.
    return 'Setup failed ('+type(error).__name__+'). Check settings and retry.'

# Run the interactive browser-based device enrolment flow until paired, cancelled, or timed out.
def enrol(url,open_browser,notify,cancel):
    # Validate and normalize the server origin, generate a fresh 48-byte verifier and its SHA-256 challenge, and set base cfg.
    url=validate_url(url.strip());verifier=secrets.token_urlsafe(48);challenge=proof(verifier);cfg={'url':url}
    # Start a pending desktop pairing session on the backend, sending the challenge and truncated machine hostname.
    r=request('/api/desktop/start',{'challenge':challenge,'label':socket.gethostname()[:100]},cfg,timeout=10)
    # Build the dashboard hash-fragment approval URL carrying the pairing ID and server-issued browser proof.
    link=url+'/#'+urllib.parse.urlencode({'desktop':r['id'],'proof':r['browser_proof']})
    # Show the 8-char verification prefix + link in the UI, then launch the user's browser to approve pairing.
    notify(challenge[:8],link);open_browser(link)
    # Allow up to 15 minutes (900 seconds) for browser approval and clamp initial polling interval between 3 and 15 seconds.
    deadline=time.monotonic()+900;interval=max(3,min(15,int(r.get('interval',3))))
    # Poll the exchange endpoint until the deadline expires or the caller triggers the `cancel` event.
    while time.monotonic()<deadline and not cancel.is_set():
        # Exchange our secret `verifier` for the paired device token if the user has approved in the browser.
        try:
            # Post the verifier to `/api/desktop/<id>/exchange` to check pairing state and claim the token.
            result=request('/api/desktop/'+r['id']+'/exchange',{'verifier':verifier},cfg,timeout=10)
        # Handle HTTP errors during polling: back off on 429 rate limits, fail fast on other HTTP codes.
        except urllib.error.HTTPError as e:
            # Slow down polling by 5s (capped at 30s) when the server responds with HTTP 429 Too Many Requests.
            if e.code==429:interval=min(30,interval+5)
            # Re-raise unexpected HTTP errors (such as 404/410 expired or 403 invalid) immediately.
            else:raise
        # Back off by 3s (capped at 30s) on transient network/timeout glitches while waiting for browser approval.
        except (urllib.error.URLError,TimeoutError):interval=min(30,interval+3)
        # If the exchange request succeeded without transport/HTTP errors, inspect the pairing state.
        else:
            # When the backend reports `'paired'`, verify the returned token against `/api/me` before accepting it.
            if result.get('state')=='paired':
                # Construct the temporary device config holding the validated origin and newly minted device token.
                config={'url':url,'token':result['token']}
                # Fetch the authenticated identity to confirm the token is valid and scoped as a `'device'` session.
                me=request('/api/me',config=config,timeout=10)
                # Reject non-device sessions so browser cookies or user sessions cannot impersonate a paired device.
                if me.get('session_kind')!='device':raise ValueError('Device access was not granted.')
                # Return the complete device config dictionary including the verified `user` profile.
                return dict(config,user=me)
        # Sleep for `interval` seconds unless `cancel` is set, waking immediately if the user cancels.
        cancel.wait(interval)
    # Raise a clear cancellation error if the user clicked Cancel while polling.
    if cancel.is_set():raise ValueError('Connection cancelled. Click Connect to try again.')
    # Raise an expiration error if the 15-minute approval window elapsed without pairing.
    raise ValueError('Connection expired. Click Connect to start a fresh request.')
