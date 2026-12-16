# ==============================================================================
# File: integration/client.py
# Role in project: Core local device configuration and HTTP transport module.
# Responsibilities:
#   1. Locate and atomically store the device pairing configuration (`device.json`)
#      inside the user's local AIReceipt application data directory.
#   2. Protect device bearer tokens at rest on Windows using DPAPI (`seal`/`unseal`)
#      and transparently migrate legacy plaintext tokens on load.
#   3. Validate that server URLs contain only a safe origin (HTTPS, or HTTP for
#      loopback addresses only) with no credentials, paths, queries, or fragments.
#   4. Send authenticated JSON HTTP requests to the AI Receipt backend while
#      explicitly blocking HTTP redirects so bearer tokens never leak.
# ==============================================================================
"""Integration enrolment config and authenticated HTTP client."""
# Import standard OS, interpreter, JSON, HTTP request, URL parsing, and secure temp-file utilities.
import os,sys,json,urllib.request,urllib.parse,tempfile
# Import DPAPI encryption (`seal`) and decryption (`unseal`) helpers for Windows credential storage.
from device_vault import seal,unseal
# Import `Path` for cross-platform filesystem path construction and atomic file operations.
from pathlib import Path
# Resolve the per-user AIReceipt data folder under %LOCALAPPDATA% on Windows or ~/.local/share elsewhere.
HOME=Path(os.getenv('LOCALAPPDATA',str(Path.home()/'.local/share')))/'AIReceipt'
# Define the path to the device configuration file that holds the paired server URL, user info, and token.
CONFIG=HOME/'device.json'
# Load the saved device configuration from disk and unseal any DPAPI-protected token.
def load():
    # Read and parse the JSON contents of `device.json` using UTF-8 encoding.
    data=json.loads(CONFIG.read_text(encoding='utf-8'))
    # Check whether the stored token is encrypted with Windows DPAPI (`token_dpapi`).
    if 'token_dpapi' in data:
        # Reject loading a Windows DPAPI-sealed config on non-Windows platforms because DPAPI is Windows-only.
        if sys.platform!='win32':raise ValueError('Device pairing belongs to a Windows user; pair this device')
        # Remove the sealed blob key and decrypt it back into the in-memory `token` field.
        data['token']=unseal(data.pop('token_dpapi'))
    # Otherwise, if we are on Windows and a legacy plaintext `token` exists, migrate it to DPAPI immediately.
    elif sys.platform=='win32' and data.get('token'):
        # Re-save the configuration so `save()` seals the plaintext token with DPAPI on disk.
        save(data) # migrate previously stored plaintext credential on first load
    # Return the loaded configuration dictionary with the plaintext token ready in memory.
    return data

# Atomically save the device configuration dictionary to `device.json`, sealing the token on Windows.
def save(d):
    # Shallow-copy the input dict so encrypting the token does not mutate the caller's in-memory dictionary.
    data=dict(d)
    # On Windows, replace any non-empty plaintext `token` with a DPAPI-protected `token_dpapi` blob before writing.
    if sys.platform=='win32' and data.get('token'):
        # Encrypt the token for the current Windows user and remove the plaintext `token` key.
        data['token_dpapi']=seal(data.pop('token'))
    # Ensure the AIReceipt config directory exists with owner-only permissions (0o700) where supported.
    HOME.mkdir(parents=True,exist_ok=True,mode=0o700)
    # Create a secure temporary file in the same directory so `os.replace` is atomic on the same filesystem.
    fd,tmp=tempfile.mkstemp(dir=HOME,prefix='device-',suffix='.tmp')
    # Ensure the temporary file is always cleaned up if writing or replacing fails.
    try:
        # Wrap the OS file descriptor in a UTF-8 text file object and serialize the JSON config into it.
        with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f)
        # Atomically swap the temporary file into `device.json` so readers never see partial JSON.
        os.replace(tmp,CONFIG)
        # Attempt to restrict file permissions to owner read/write (0o600), ignoring OS errors on filesystems without POSIX modes.
        try:CONFIG.chmod(0o600)
        # Silently ignore `OSError` when setting POSIX permissions is unsupported.
        except OSError:pass
    # Clean up any leftover temporary file if an error occurred before `os.replace` succeeded.
    finally:
        # Delete the temporary file if it still exists on disk.
        if os.path.exists(tmp):os.unlink(tmp)

# Validate that the configured server URL is a clean origin (HTTPS, or HTTP only on loopback) and strip trailing slashes.
def validate_url(url):
    # Parse the URL into scheme, netloc/host, path, query, fragment, and embedded credentials.
    p=urllib.parse.urlsplit(url)
    # Reject URLs containing embedded credentials, query strings, fragments, or non-root paths to enforce origin-only input.
    if p.username or p.password or p.query or p.fragment or p.path not in ('','/'): raise ValueError('Enter only the server origin')
    # Require HTTPS for all remote servers, allowing plain HTTP only for local loopback hosts during development.
    if p.scheme!='https' and not (p.scheme=='http' and p.hostname in ('localhost','127.0.0.1','::1')): raise ValueError('Use HTTPS for a hosted server')
    # Ensure a hostname was actually extracted from the URL.
    if not p.hostname: raise ValueError('Invalid server URL')
    # Return the normalized origin without any trailing slash so endpoint paths can be concatenated cleanly.
    return url.rstrip('/')
# Send an authenticated JSON HTTP request to `path` on the configured AI Receipt server and return parsed JSON.
def request(path,data=None,config=None,timeout=5,method=None):
    # Load config from disk if not supplied, validate the server origin, and set the JSON Content-Type header.
    config=config or load(); url=validate_url(config['url']); headers={'Content-Type':'application/json'}
    # Attach the Bearer authorization header when a device token is present in the config.
    if config.get('token'): headers['Authorization']='Bearer '+config['token']
    # Build the urllib Request with optional JSON-encoded body bytes, headers, and explicit HTTP method if provided.
    req=urllib.request.Request(url+path,data=json.dumps(data).encode() if data is not None else None,headers=headers,method=method)
    # Never follow redirects with device credentials.
    # Define a custom redirect handler that blocks all HTTP redirects to prevent leaking the Authorization header.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        # Override `redirect_request` to return `None`, causing urllib to stop instead of following redirects.
        def redirect_request(self,*a,**k): return None
    # Open the request using an opener armed with `NoRedirect()` and decode the JSON response body.
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=timeout) as r: return json.load(r)
