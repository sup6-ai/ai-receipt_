import sys,unittest,threading,json,urllib.request,urllib.error,tempfile
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
import telemetry_relay as relay
import extension_bridge as bridge

class RelayTests(unittest.TestCase):
    def setUp(self):
        self.received=[];received=self.received
        class Upstream(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_POST(self):
                received.append((self.path,self.headers.get('Authorization'),self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(b'{}')
        self.upstream=ThreadingHTTPServer(('127.0.0.1',0),Upstream)
        self.server=relay.Server(0,'local-capability-test');self.cfg={'url':f'http://127.0.0.1:{self.upstream.server_port}','token':'device-test-token','relay_key':'local-capability-test'}
        self.mock=patch.object(relay,'load',return_value=self.cfg);self.mock.start()
        for srv in [self.upstream,self.server]:threading.Thread(target=srv.serve_forever,daemon=True).start()
        self.base=f'http://127.0.0.1:{self.server.server_port}'
    def tearDown(self):
        for srv in [self.server,self.upstream]:srv.shutdown();srv.server_close()
        self.mock.stop()
    def call(self,path,data=None,headers=None):
        req=urllib.request.Request(self.base+path,data=data,headers=headers or {})
        try:
            with urllib.request.urlopen(req,timeout=3) as r:return r.status,r.read()
        except urllib.error.HTTPError as e:return e.code,e.read()
    def test_relay_forwards_only_trace_with_vault_token(self):
        body=b'{"resourceSpans":[]}';headers={'Content-Type':'application/json','Authorization':'Bearer attacker'}
        self.assertEqual(self.call('/local-capability-test/health')[0],200)
        self.assertEqual(self.call('/local-capability-test/v1/traces',body,headers)[0],200)
        self.assertEqual(self.received,[('/v1/traces','Bearer device-test-token',body)])
        self.assertEqual(self.call('/v1/traces',body,headers)[0],404)
        self.assertEqual(self.call('/local-capability-test/v1/logs',body,headers)[0],404)
        self.assertEqual(self.call('/local-capability-test/v1/traces',body,headers|{'Origin':'https://evil.example'})[0],404)
        self.assertEqual(self.call('/local-capability-test/v1/traces',body,headers|{'Content-Type':'text/plain'})[0],415)
        self.assertEqual(len(self.received),1)
    def test_old_capability_cannot_send_to_new_account(self):
        self.cfg['relay_key']='new-key';self.assertEqual(self.call('/local-capability-test/v1/traces',b'{}',{'Content-Type':'application/json'})[0],410);self.assertEqual(self.received,[])

class BridgeTests(unittest.TestCase):
    def test_save_status_private_cache_default_and_no_team_sharing(self):
        me={'id':'u','role':'member','session_kind':'device','email':'u@example.com'}
        with tempfile.TemporaryDirectory() as tmp,patch.object(bridge,'CONFIG',Path(tmp)/'nonexistent'),patch.object(bridge,'request',return_value=me),patch.object(bridge,'save') as saved:
            result=bridge.main('save',{'url':'http://localhost:8000','token':'secret'})
            self.assertNotIn('token',result);self.assertTrue(result['cache']);self.assertFalse(result['autoShare']);self.assertFalse(result['matching']);self.assertFalse(result['repo']);self.assertFalse(result['routing']);self.assertEqual(saved.call_args.args[0]['token'],'secret')
    def test_installer_explicit_mode_and_backup(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(bridge,'load',return_value={}):
            first=bridge.main('install',{'workspace':tmp,'mode':'legacy'});p=Path(first['path']);old=json.loads(p.read_text());self.assertIn(' legacy',old['hooks']['UserPromptSubmit'][0]['powershell'])
            with self.assertRaises(ValueError):bridge.main('install',{'workspace':tmp,'mode':'transform'})
            second=bridge.main('install',{'workspace':tmp,'mode':'transform','replace':True});self.assertTrue(Path(second['backup']).is_file());new=json.loads(p.read_text());self.assertIn(' modern',new['hooks']['userPromptTransformed'][0]['powershell'])
