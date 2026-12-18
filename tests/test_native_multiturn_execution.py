import json, tempfile, unittest, sys
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'integration'))
import native_execution as ne

class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.path=self.root/'events.jsonl'
        self.cfg={'token':'test-secret','url':'http://localhost:8000','user':{'id':'user','org_id':'org'},'compression_consent':True}
        self.event={'sessionId':'session-test','cwd':str(self.root),'stopReason':'end_turn'}
        for obj,name,val in [(ne,'HOME',self.root/'receipt'),(ne,'load',lambda:self.cfg),(ne.auto_cache,'path_for',lambda _:self.path)]:
            p=patch.object(obj,name,val);p.start();self.addCleanup(p.stop)
        self.key=str(uuid4());self.rewrite='verified compressed input';ne.arm(self.cfg,self.event,self.key,self.rewrite)
        self.sent=[]
        self.user={'type':'user.message','id':str(uuid4()),'timestamp':datetime.now(timezone.utc).isoformat(),'data':{'content':self.rewrite}}
    def request(self,path,body,*args,**kwargs):self.sent.append((path,body));return {'id':self.key}
    def write(self,body):
        self.path.write_text('\n'.join(json.dumps(r) for r in [{'type':'session.start','data':{'version':1,'sessionId':'session-test'}},self.user]+body),encoding='utf-8')
    @staticmethod
    def row(kind,**data):return {'type':kind,'data':data}
    def multi(self):
        rows=[]
        for i in range(3):
            rows += [self.row('assistant.turn_start'),self.row('assistant.message',content='Using a tool',toolRequests=[{'name':'fixture'}]),self.row('tool.execution_start'),self.row('tool.execution_complete'),self.row('assistant.turn_end')]
        return rows+[self.row('assistant.turn_start'),self.row('assistant.message',content='Final answer'),self.row('assistant.turn_end')]
    def confirm(self,event=None):return ne.confirm(self.cfg,event or self.event,self.request)
    def test_four_assistant_turns_and_three_tools(self):
        self.write(self.multi());self.assertTrue(self.confirm());self.assertEqual(len(self.sent),1);self.assertEqual(self.sent[0][0],'/api/hooks/execution');self.assertNotIn(self.rewrite,json.dumps(self.sent));self.assertFalse(self.confirm())
    def test_wrong_prompt_not_applied(self):
        self.user['data']['content']='original input';self.write(self.multi());self.assertFalse(self.confirm());self.assertFalse(self.sent)
    def test_abort(self):
        self.write(self.multi()+[self.row('abort')]);self.assertFalse(self.confirm())
    def test_cancel_stop(self):
        self.write(self.multi());self.assertFalse(self.confirm(dict(self.event,stopReason='abort')))
    def test_no_final_root_reply(self):
        self.write(self.multi()[:-2]);self.assertFalse(self.confirm())
    def test_new_unmatched_user_turn(self):
        self.write(self.multi()+[dict(self.user,id=str(uuid4()),data={'content':'another prompt'})]);self.assertFalse(self.confirm())
    def test_changed_account(self):
        self.write(self.multi())
        with patch.object(ne,'load',lambda:dict(self.cfg,token='different-token')):self.assertFalse(self.confirm())
    def test_network_retry(self):
        self.write(self.multi())
        def fail(*a,**k):raise TimeoutError()
        self.assertFalse(ne.confirm(self.cfg,self.event,fail));self.assertEqual(ne.flush(self.cfg,self.request),1);self.assertEqual(ne.flush(self.cfg,self.request),0)
    def test_no_prompt_or_secret_in_diagnostics(self):
        self.write(self.multi());self.assertTrue(self.confirm());text=(ne.HOME/'cache_debug.log').read_text();self.assertNotIn(self.rewrite,text);self.assertNotIn(self.cfg['token'],text)
if __name__=='__main__':unittest.main(verbosity=2)
