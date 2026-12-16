# ==============================================================================
# File: tests/test_connect_relay.py
# What this file does in our project:
#   Tests the local OpenTelemetry relay server (integration/telemetry_relay.py)
#   and the VS Code extension bridge CLI (integration/extension_bridge.py).
# What it is responsible for:
#   1. Verifying that telemetry_relay forwards only valid /<relay_key>/v1/traces
#      JSON payloads upstream while injecting the real vault device bearer token.
#   2. Ensuring unauthorized routes, malicious browser Origin headers, wrong
#      content types, and revoked/rotated relay keys are rejected (404/415/410).
#   3. Verifying extension_bridge safe pairing defaults (private cache on,
#      team sharing off, token redacted) and explicit hook-mode installation/backup.
# ==============================================================================
# Import standard-library modules for sys.path, unittest, background server threads, JSON, HTTP client, and temp dirs.
import sys,unittest,threading,json,urllib.request,urllib.error,tempfile
# Import Path for locating integration/ and creating temp file paths.
from pathlib import Path
# Import patch to mock config loaders/savers and HTTP calls in bridge tests.
from unittest.mock import patch
# Import Python's threaded HTTP server and handler base class to spin up a mock upstream backend.
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
# Add integration/ to sys.path so we can import telemetry_relay and extension_bridge directly.
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
# Import the local OTel telemetry relay server module.
import telemetry_relay as relay
# Import the VS Code extension bridge module.
import extension_bridge as bridge

# Tests verifying security boundaries and forwarding behavior of the local telemetry relay.
class RelayTests(unittest.TestCase):
    # Spin up a mock upstream server and a real relay.Server on localhost ephemeral ports before each test.
    def setUp(self):
        # Store tuples of (path, Authorization header, raw body) received by the mock upstream server.
        self.received=[]
        received=self.received
        # Minimal HTTP handler acting as our backend /otel endpoint to inspect forwarded requests.
        class Upstream(BaseHTTPRequestHandler):
            # Silence standard HTTP server stderr logging during test runs.
            def log_message(self,*a):
                pass
            # Capture POST path, Authorization header, and request body, then reply 200 {}.
            def do_POST(self):
                received.append((self.path,self.headers.get('Authorization'),self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.end_headers()
                self.wfile.write(b'{}')
        # Bind the mock upstream server to an OS-assigned free port on loopback.
        self.upstream=ThreadingHTTPServer(('127.0.0.1',0),Upstream)
        # Start the relay server on an ephemeral port configured with capability key 'local-capability-test'.
        self.server=relay.Server(0,'local-capability-test')
        # Build the relay config pointing upstream to self.upstream with a real device bearer token.
        self.cfg={'url':f'http://127.0.0.1:{self.upstream.server_port}','token':'device-test-token','relay_key':'local-capability-test'}
        # Patch relay.load so the relay reads our in-memory test config instead of disk.
        self.mock=patch.object(relay,'load',return_value=self.cfg)
        self.mock.start()
        # Run both servers in daemon threads so they handle concurrent test requests cleanly.
        for srv in [self.upstream,self.server]:
            threading.Thread(target=srv.serve_forever,daemon=True).start()
        # Base URL for sending HTTP requests into the local relay server.
        self.base=f'http://127.0.0.1:{self.server.server_port}'
    # Shut down both HTTP servers and stop patching relay.load after each test.
    def tearDown(self):
        # Cleanly stop accept loops and close sockets for both servers.
        for srv in [self.server,self.upstream]:
            srv.shutdown()
            srv.server_close()
        # Restore original relay.load function.
        self.mock.stop()
    # Helper to send an HTTP request to the relay and return (status_code, body_bytes) even on HTTP errors.
    def call(self,path,data=None,headers=None):
        # Build Request (GET when data is None, POST when data is provided).
        req=urllib.request.Request(self.base+path,data=data,headers=headers or {})
        # Execute request with a 3s timeout; catch HTTPError so tests can assert 404/410/415 status codes.
        try:
            with urllib.request.urlopen(req,timeout=3) as r:
                return r.status,r.read()
        except urllib.error.HTTPError as e:
            return e.code,e.read()
    # Verify relay strips attacker auth, injects vault token on valid trace POSTs, and blocks bad paths/origins/types.
    def test_relay_forwards_only_trace_with_vault_token(self):
        # Minimal valid OTLP JSON trace body and headers containing a spoofed Authorization header.
        body=b'{"resourceSpans":[]}'
        headers={'Content-Type':'application/json','Authorization':'Bearer attacker'}
        # Capability-scoped health check returns 200 OK.
        self.assertEqual(self.call('/local-capability-test/health')[0],200)
        # Valid capability-scoped OTel trace POST returns 200 OK and forwards upstream.
        self.assertEqual(self.call('/local-capability-test/v1/traces',body,headers)[0],200)
        # Confirm upstream received /v1/traces with the vault's 'device-test-token', NOT 'attacker'.
        self.assertEqual(self.received,[('/v1/traces','Bearer device-test-token',body)])
        # Unscoped /v1/traces without the capability key must be rejected with 404.
        self.assertEqual(self.call('/v1/traces',body,headers)[0],404)
        # Non-trace telemetry paths (like /v1/logs) must be rejected with 404.
        self.assertEqual(self.call('/local-capability-test/v1/logs',body,headers)[0],404)
        # Cross-origin browser requests carrying an Origin header must be blocked with 404 to prevent CSRF/DNS-rebinding.
        self.assertEqual(self.call('/local-capability-test/v1/traces',body,headers|{'Origin':'https://evil.example'})[0],404)
        # Non-JSON Content-Type requests must be rejected with 415 Unsupported Media Type.
        self.assertEqual(self.call('/local-capability-test/v1/traces',body,headers|{'Content-Type':'text/plain'})[0],415)
        # Confirm only the single legitimate trace request ever reached the upstream server.
        self.assertEqual(len(self.received),1)
    # Verify that rotating relay_key invalidates the old capability URL with HTTP 410 Gone so old IDE tabs can't send to a new user.
    def test_old_capability_cannot_send_to_new_account(self):
        # Simulate re-pairing to a new account by changing relay_key in config.
        self.cfg['relay_key']='new-key'
        # Posting with the old capability key must return 410 Gone and forward nothing upstream.
        self.assertEqual(self.call('/local-capability-test/v1/traces',b'{}',{'Content-Type':'application/json'})[0],410)
        self.assertEqual(self.received,[])

# Tests verifying extension_bridge safe pairing defaults and workspace hook installation/backup.
class BridgeTests(unittest.TestCase):
    # Verify 'save' enables private local cache by default, keeps all team/routing sharing off, and redacts token from output.
    def test_save_status_private_cache_default_and_no_team_sharing(self):
        # Mock /api/me user identity returned for the paired device token.
        me={'id':'u','role':'member','session_kind':'device','email':'u@example.com'}
        # Run bridge.main('save', ...) against a nonexistent config path and capture the saved config.
        with tempfile.TemporaryDirectory() as tmp,patch.object(bridge,'CONFIG',Path(tmp)/'nonexistent'),patch.object(bridge,'request',return_value=me),patch.object(bridge,'save') as saved:
            # Save the backend URL and device token via the bridge.
            result=bridge.main('save',{'url':'http://localhost:8000','token':'secret'})
            # Returned summary must omit the secret token, enable private cache, and default all sharing/routing flags to False.
            self.assertNotIn('token',result)
            self.assertTrue(result['cache'])
            self.assertFalse(result['autoShare'])
            self.assertFalse(result['matching'])
            self.assertFalse(result['repo'])
            self.assertFalse(result['routing'])
            # Confirm the full saved config stored the bearer token safely via bridge.save().
            self.assertEqual(saved.call_args.args[0]['token'],'secret')
    # Verify 'install' supports explicit legacy vs transform modes, blocks accidental overwrite, and creates backups when replace=True.
    def test_installer_explicit_mode_and_backup(self):
        # Use a temporary workspace directory and mock empty device config.
        with tempfile.TemporaryDirectory() as tmp,patch.object(bridge,'load',return_value={}):
            # First install in explicit 'legacy' mode writes UserPromptSubmit hook command containing ' legacy'.
            first=bridge.main('install',{'workspace':tmp,'mode':'legacy'})
            p=Path(first['path'])
            old=json.loads(p.read_text())
            self.assertIn(' legacy',old['hooks']['UserPromptSubmit'][0]['powershell'])
            # Re-installing in 'transform' mode without replace=True must raise ValueError to protect existing hooks.
            with self.assertRaises(ValueError):
                bridge.main('install',{'workspace':tmp,'mode':'transform'})
            # Re-installing with replace=True creates a backup file of the old config and writes the 'modern' userPromptTransformed hook.
            second=bridge.main('install',{'workspace':tmp,'mode':'transform','replace':True})
            self.assertTrue(Path(second['backup']).is_file())
            new=json.loads(p.read_text())
            self.assertIn(' modern',new['hooks']['userPromptTransformed'][0]['powershell'])
