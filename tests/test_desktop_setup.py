# ==============================================================================
# File: tests/test_desktop_setup.py
# What this file does in our project:
#   Unit tests for the standalone desktop companion setup, enrolment, rollback,
#   and PyInstaller frozen-runtime dispatch modules under integration/.
# What it is responsible for:
#   1. Testing PKCE-style browser pairing flow (desktop_enrol.py) and user-friendly
#      HTTP error formatting.
#   2. Verifying desktop_config.py configures VS Code OTel settings and background
#      helpers cleanly, and rolls back VS Code settings if helper startup fails.
#   3. Confirming rollback preserves user edits made after initial configuration
#      and runtime_command.py builds correct commands for frozen vs script runs.
# ==============================================================================
# Import standard-library modules for in-memory HTTP error bodies, JSON, sys.path, temp dirs, threading, unittest, and urllib errors.
import io,json,sys,tempfile,threading,unittest,urllib.error
# Import Path to locate integration/ and build temporary settings.json paths.
from pathlib import Path
# Import patch to mock HTTP requests, filesystem paths, startup helpers, and sys.frozen.
from unittest.mock import patch
# Add integration/ to sys.path so we can import the desktop setup modules directly.
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
# Import desktop_enrol for browser-based device pairing tests.
import desktop_enrol as enrol
# Import desktop_config for VS Code settings configuration and rollback tests.
import desktop_config as config
# Import command() from runtime_command to test frozen-binary vs Python-script command construction.
from runtime_command import command

# Unit test suite for desktop enrolment, configuration rollback, and runtime dispatch.
class DesktopSetupTests(unittest.TestCase):
    # Verify browser pairing opens a fragment-encoded URL (never exposing the device token), verifies PKCE challenge/verifier, and notifies a short verification code.
    def test_browser_start_at_runtime(self):
        # Capture API calls, opened browser links, and UI status notices emitted during enrolment.
        calls=[]
        links=[]
        notices=[]
        # Stub HTTP request handler simulating /start, /exchange, and /api/me endpoints.
        def request(path,data=None,config=None,timeout=None):
            # Log every API path, payload, and config passed by enrol().
            calls.append((path,data,config))
            # /start returns the pairing request ID, browser proof secret, and polling interval.
            if path.endswith('/start'):
                return {'id':'request','browser_proof':'browser-secret','interval':3}
            # /exchange returns paired status and the newly minted device bearer token.
            if path.endswith('/exchange'):
                return {'state':'paired','token':'device-secret'}
            # /api/me returns the authenticated user session metadata.
            return {'session_kind':'device','role':'member','id':'user'}
        # Run enrol() with mocked request(), collecting the browser URL and status notice.
        with patch.object(enrol,'request',side_effect=request):
            cfg=enrol.enrol('http://localhost:8000',links.append,lambda *args:notices.append(args),threading.Event())
        # Exactly one browser link must be opened, carrying #desktop & proof in the URL fragment (not sent to server) and never containing device-secret.
        self.assertEqual(len(links),1)
        self.assertIn('#desktop=request&proof=browser-secret',links[0])
        self.assertNotIn('device-secret',links[0])
        # Resulting config holds the exchanged device token, and verifier hashes back to the initial challenge.
        self.assertEqual(cfg['token'],'device-secret')
        self.assertEqual(enrol.proof(calls[1][1]['verifier']),calls[0][1]['challenge'])
        # The UI verification code shown to the user matches the first 8 chars of the PKCE challenge.
        self.assertEqual(notices[0][0],calls[0][1]['challenge'][:8])
    # Verify HTTP errors with JSON {"detail": ...} bodies are formatted into readable messages for the desktop GUI.
    def test_actionable_http_error(self):
        # Construct a synthetic HTTP 410 Gone error with an expired-connection JSON detail payload.
        e=urllib.error.HTTPError('http://localhost',410,'Gone',{},io.BytesIO(b'{"detail":"Connection expired. Click Connect again."}'))
        # Confirm friendly() surfaces both the status code and the actionable detail string.
        self.assertIn('410: Connection expired',enrol.friendly(e))
    # Verify that if start_helper fails during configure(), VS Code settings.json and portable state flags are rolled back cleanly.
    def test_configuration_failure_rolls_back(self):
        # Create a temp VS Code settings.json containing an existing user preference.
        with tempfile.TemporaryDirectory() as d:
            settings=Path(d)/'settings.json'
            settings.write_text('{"editor.fontSize": 14}')
            # Initial paired device config and list to track any saved config snapshots.
            cfg={'url':'http://localhost:8000','token':'test','user':{'id':'test'}}
            saved=[]
            # Patch start_helper to raise ValueError after VS Code settings are modified, triggering rollback.
            with patch.object(config,'request',return_value={'id':'test','session_kind':'device','role':'member'}),patch.object(config,'vscode_settings',return_value=settings),patch.object(config,'save',side_effect=lambda v:saved.append(dict(v))),patch.object(config,'startup_path',return_value=None),patch.object(config,'start_helper',side_effect=ValueError('helper failed')):
                with self.assertRaisesRegex(ValueError,'helper failed'):
                    config.configure(cfg,['vscode'],'','observe',False,False,False,False,False)
            # VS Code settings.json must be restored to its original content, portable flags cleared, and device token preserved.
            self.assertEqual(json.loads(settings.read_text()),{'editor.fontSize':14})
            self.assertFalse(cfg['portable_active'])
            self.assertFalse(cfg['portable_pending'])
            self.assertEqual(cfg['portable_settings'],[])
            self.assertEqual(cfg['token'],'test')
    # Verify happy-path configure() activates portable mode, records selected readers, enables Copilot OTel, and starts the helper.
    def test_configuration_success_without_extra_prompts(self):
        # Create a temp settings.json path and run configure() for both 'vscode' and 'claude'.
        with tempfile.TemporaryDirectory() as d:
            settings=Path(d)/'settings.json'
            cfg={'url':'http://localhost:8000','token':'test','user':{'id':'test'}}
            # Mock /api/me check, settings path, config save, startup entry, and helper launcher.
            with patch.object(config,'request',return_value={'id':'test','session_kind':'device','role':'member'}),patch.object(config,'vscode_settings',return_value=settings),patch.object(config,'save'),patch.object(config,'startup_path',return_value=None),patch.object(config,'start_helper') as helper:
                result=config.configure(cfg,['vscode','claude'],'','observe',False,False,False,False,False)
            # Confirm portable_active is True, 'claude' is recorded in portable_readers, routing_consent stays False, OTel is enabled in VS Code settings, and helper started once.
            self.assertTrue(result['portable_active'])
            self.assertEqual(result['portable_readers'],['claude'])
            self.assertFalse(result['routing_consent'])
            self.assertTrue(json.loads(settings.read_text())['github.copilot.chat.otel.enabled'])
            helper.assert_called_once()
    # Verify command() routes through '--runtime' when packaged as a frozen PyInstaller executable vs invoking Python script normally.
    def test_frozen_runtime_dispatch(self):
        # Simulate a frozen PyInstaller binary by temporarily setting sys.frozen = True.
        with patch.object(sys,'frozen',True,create=True):
            self.assertEqual(command('hook.py','prompt','legacy'),[sys.executable,'--runtime','hook.py','prompt','legacy'])
        # In normal unfrozen Python execution, the second argument is the path to hook.py itself.
        self.assertTrue(command('hook.py','prompt')[1].endswith('hook.py'))
    # Verify rollback() does not clobber VS Code settings.json if the user edited the file after configuration.
    def test_settings_changed_after_configuration_preserved(self):
        # Write empty settings, let configure_vscode() apply OTel settings and return a rollback record, then overwrite settings externally.
        with tempfile.TemporaryDirectory() as d:
            settings=Path(d)/'settings.json'
            settings.write_text('{}')
            rec=config.configure_vscode(settings,'http://127.0.0.1:4318/secret')
            # Simulate the user manually editing settings.json after our tool configured it.
            settings.write_text('{"changed": true}')
            # Build config referencing the recorded settings change.
            cfg={'portable_active':True,'portable_settings':[rec]}
            # Running rollback() must return the untouched record, preserve {"changed": true}, and clear portable_active.
            with patch.object(config,'save'),patch.object(config,'startup_path',return_value=None):
                self.assertEqual(config.rollback(cfg),[rec])
            self.assertEqual(json.loads(settings.read_text()),{'changed':True})
            self.assertFalse(cfg['portable_active'])
