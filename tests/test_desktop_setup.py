import io,json,sys,tempfile,threading,unittest,urllib.error
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
import desktop_enrol as enrol
import desktop_config as config
from runtime_command import command

class DesktopSetupTests(unittest.TestCase):
    def test_browser_start_at_runtime(self):
        calls=[];links=[];notices=[]
        def request(path,data=None,config=None,timeout=None):
            calls.append((path,data,config))
            if path.endswith('/start'):return {'id':'request','browser_proof':'browser-secret','interval':3}
            if path.endswith('/exchange'):return {'state':'paired','token':'device-secret'}
            return {'session_kind':'device','role':'member','id':'user'}
        with patch.object(enrol,'request',side_effect=request):
            cfg=enrol.enrol('http://localhost:8000',links.append,lambda *args:notices.append(args),threading.Event())
        self.assertEqual(len(links),1);self.assertIn('#desktop=request&proof=browser-secret',links[0]);self.assertNotIn('device-secret',links[0])
        self.assertEqual(cfg['token'],'device-secret');self.assertEqual(enrol.proof(calls[1][1]['verifier']),calls[0][1]['challenge'])
        self.assertEqual(notices[0][0],calls[0][1]['challenge'][:8])
    def test_actionable_http_error(self):
        e=urllib.error.HTTPError('http://localhost',410,'Gone',{},io.BytesIO(b'{"detail":"Connection expired. Click Connect again."}'))
        self.assertIn('410: Connection expired',enrol.friendly(e))
    def test_configuration_failure_rolls_back(self):
        with tempfile.TemporaryDirectory() as d:
            settings=Path(d)/'settings.json';settings.write_text('{"editor.fontSize": 14}')
            cfg={'url':'http://localhost:8000','token':'test','user':{'id':'test'}};saved=[]
            with patch.object(config,'request',return_value={'id':'test','session_kind':'device','role':'member'}),patch.object(config,'vscode_settings',return_value=settings),patch.object(config,'save',side_effect=lambda v:saved.append(dict(v))),patch.object(config,'startup_path',return_value=None),patch.object(config,'start_helper',side_effect=ValueError('helper failed')):
                with self.assertRaisesRegex(ValueError,'helper failed'):config.configure(cfg,['vscode'],'','observe',False,False,False,False,False)
            self.assertEqual(json.loads(settings.read_text()),{'editor.fontSize':14});self.assertFalse(cfg['portable_active']);self.assertFalse(cfg['portable_pending']);self.assertEqual(cfg['portable_settings'],[])
            self.assertEqual(cfg['token'],'test')
    def test_configuration_success_without_extra_prompts(self):
        with tempfile.TemporaryDirectory() as d:
            settings=Path(d)/'settings.json';cfg={'url':'http://localhost:8000','token':'test','user':{'id':'test'}}
            with patch.object(config,'request',return_value={'id':'test','session_kind':'device','role':'member'}),patch.object(config,'vscode_settings',return_value=settings),patch.object(config,'save'),patch.object(config,'startup_path',return_value=None),patch.object(config,'start_helper') as helper:
                result=config.configure(cfg,['vscode','claude'],'','observe',False,False,False,False,False)
            self.assertTrue(result['portable_active']);self.assertEqual(result['portable_readers'],['claude']);self.assertFalse(result['routing_consent']);self.assertTrue(json.loads(settings.read_text())['github.copilot.chat.otel.enabled']);helper.assert_called_once()
    def test_frozen_runtime_dispatch(self):
        with patch.object(sys,'frozen',True,create=True):
            self.assertEqual(command('hook.py','prompt','legacy'),[sys.executable,'--runtime','hook.py','prompt','legacy'])
        self.assertTrue(command('hook.py','prompt')[1].endswith('hook.py'))
    def test_settings_changed_after_configuration_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            settings=Path(d)/'settings.json';settings.write_text('{}');rec=config.configure_vscode(settings,'http://127.0.0.1:4318/secret');settings.write_text('{"changed": true}')
            cfg={'portable_active':True,'portable_settings':[rec]}
            with patch.object(config,'save'),patch.object(config,'startup_path',return_value=None):self.assertEqual(config.rollback(cfg),[rec])
            self.assertEqual(json.loads(settings.read_text()),{'changed':True});self.assertFalse(cfg['portable_active'])
