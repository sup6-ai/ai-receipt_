"""API/auth/SQLite integration with simulated encoder vectors, no provider calls."""
import os, sys, json, unittest
from pathlib import Path
from unittest.mock import patch
from sqlalchemy import delete, update, select
import test_account_auto_reuse as base
import store, function, execution, shared_cache, semantic_cache, hook, auto_cache, client, semantic_reuse
from model_router import semantic_encoder

class SemanticFlow(unittest.TestCase):
    # Reuse the isolated database/device/Redis fixture, not the other test methods.
    setUp = base.Flow.setUp
    request = base.Flow.request
    post = base.Flow.post

    def prepare(self):
        self.cfg = self.cfg | {'legacy':False}
        p=patch.object(semantic_encoder,'revision','fixture-encoder');p.start();self.addCleanup(p.stop)
        # Distinct mathematical vectors, not a claimed real encoder evaluation.
        def encode(s):
            v=[0.0]*384
            if s==self.prompt:v[0]=1
            elif s==self.paraphrase:v[0]=.98;v[1]=.2
            else:v[2]=1
            return v
        self.paraphrase='How does binary search work in Python?'
        p=patch.object(semantic_encoder,'encode',side_effect=encode);p.start();self.addCleanup(p.stop)
        p=patch.dict(os.environ,{'MATCH_SIMILARITY_THRESHOLD':'','MATCH_SEMANTIC_RANK_ONLY':'1'});p.start();self.addCleanup(p.stop)
        for mod in (shared_cache,semantic_cache,client):
            p=patch.object(mod,'load',return_value=self.cfg);p.start();self.addCleanup(p.stop)
        for mod in (shared_cache,semantic_cache,hook):
            p=patch.object(mod,'request',side_effect=self.request);p.start();self.addCleanup(p.stop)

    def query(self,prompt=None,private=True,shared=False,consent=True):
        return dict(prompt=prompt or self.paraphrase,private=private,shared=shared,consent=consent)

    def publish_index(self,shared=False):
        self.assertTrue(shared_cache.private_publish(self.prompt,self.answer,self.cfg,self.event))
        if shared:self.assertTrue(shared_cache.native_publish(self.prompt,self.answer,self.cfg,self.event))
        self.assertEqual(semantic_cache.index(self.prompt,self.cfg,self.event,True,shared),2 if shared else 1)

    def test_exact_path_unchanged_and_semantic_never_called(self):
        self.prepare();self.publish_index()
        def accept(items, original, proposal, answer, **kw):
            self.assertEqual(items[0]['kind'],'exact_response_cache');self.assertEqual(answer,self.answer)
            self.assertTrue(kw['validate_reuse']());return {'status':'accepted_block_requested'}
        with patch.object(semantic_cache,'lookup',side_effect=AssertionError('Exact hit must bypass semantic lookup')),patch.object(hook,'popup',side_effect=accept):
            self.assertFalse(hook.main('reuse_prompt',self.event,self.cfg)['continue'])

    def test_native_capture_attachment_then_semantic_accept(self):
        self.prepare()
        path=self.dir/'Code'/'User'/'GitHub.copilot-chat'/'transcripts'/'test-session.jsonl';path.parent.mkdir(parents=True)
        rows=[{'type':'session.start','data':{'version':1,'sessionId':'test-session'}},{'type':'user.message','data':{'content':self.prompt,'attachments':[{'type':'context'}]}},{'type':'assistant.turn_start','data':{'turnId':'x'}},{'type':'assistant.message','data':{'content':self.answer,'toolRequests':[]}},{'type':'assistant.turn_end','data':{'turnId':'x'}}]
        path.write_text('\n'.join(map(json.dumps,rows)),encoding='utf-8')
        stop=self.event|{'transcriptPath':str(path),'stopReason':'end_turn'}
        with patch.dict(os.environ,{'APPDATA':str(self.dir)}):
            with patch.object(hook,'popup') as pop:
                self.assertEqual(hook.main('reuse_prompt',self.event,self.cfg),{});pop.assert_not_called()
                self.assertTrue(auto_cache.capture(self.cfg,stop));pop.assert_not_called()
        with store.engine.connect() as c:
            self.assertEqual(c.execute(select(store.answer_vectors.c.answer_id)).all().__len__(),1)
        # Same chat and different chat both reuse the account-scoped vector.
        for sid in ('test-session','another-session'):
            event=self.event|{'sessionId':sid,'prompt':self.paraphrase}
            def accept(items, original, proposal, answer, **kw):
                self.assertEqual(items[0]['kind'],'semantic_response_cache');self.assertEqual(answer,self.answer)
                self.assertTrue(kw['validate_reuse']());return {'status':'accepted_block_requested'}
            with patch.object(hook,'popup',side_effect=accept):
                result=hook.main('reuse_prompt',event,self.cfg);self.assertFalse(result['continue']);self.assertEqual(result['decision'],'block')

    def test_reject_unchanged_and_no_transform(self):
        self.prepare();self.publish_index()
        event=self.event|{'prompt':self.paraphrase}
        with patch.object(hook,'popup',return_value={'status':'rejected'}):
            self.assertEqual(hook.main('reuse_prompt',event,self.cfg),{})
        with patch.object(hook,'caveman_proposal',side_effect=AssertionError('Rejected reuse must preserve prompt')):
            self.assertEqual(hook.main('transform',event|{'transformedPrompt':self.paraphrase},self.cfg),{})

    def test_private_and_team_isolation(self):
        self.prepare();self.publish_index(shared=True)
        for who in ('b','c','d'):
            self.assertFalse(self.post('/api/hooks/semantic/reuse',who,self.query()).json()['hit'])
        self.assertEqual(self.post('/api/hooks/semantic/reuse','b',self.query(private=False,shared=True)).json()['answer'],self.answer)
        for who in ('c','d'):
            self.assertFalse(self.post('/api/hooks/semantic/reuse',who,self.query(private=False,shared=True)).json()['hit'])
        with store.engine.begin() as c:c.execute(update(store.orgs).where(store.orgs.c.id=='one').values(config={'cross_user_repetition':False}))
        self.assertFalse(self.post('/api/hooks/semantic/reuse','b',self.query(private=False,shared=True)).json()['hit'])

    def test_revalidation_after_delete_or_replacement(self):
        self.prepare();self.publish_index()
        candidate=semantic_cache.lookup(self.paraphrase,self.cfg,self.event)
        self.assertTrue(semantic_cache.confirm(self.paraphrase,self.cfg,self.event,candidate))
        self.assertTrue(shared_cache.private_publish(self.prompt,'New answer.',self.cfg,self.event))
        self.assertFalse(semantic_cache.confirm(self.paraphrase,self.cfg,self.event,candidate))
        self.assertFalse(self.post('/api/hooks/semantic/reuse',data=self.query()).json()['hit'])

    def test_cutoff_config_and_no_fake_default(self):
        self.prepare();self.publish_index()
        with patch.dict(os.environ,{'MATCH_SIMILARITY_THRESHOLD':'0.9'}):
            self.assertTrue(self.post('/api/hooks/semantic/reuse',data=self.query()).json()['hit'])
            self.assertFalse(self.post('/api/hooks/semantic/reuse',data=self.query('Unrelated test input')).json()['hit'])
        with patch.dict(os.environ,{'MATCH_SIMILARITY_THRESHOLD':'','MATCH_SEMANTIC_RANK_ONLY':'0'}):
            self.assertFalse(self.post('/api/hooks/semantic/reuse',data=self.query()).json()['hit'])
        self.assertFalse(self.post('/api/hooks/semantic/reuse',data=self.query(consent=False)).json()['hit'])
        denied=self.cfg|{'matching_consent':False}
        with patch.object(semantic_cache,'load',return_value=denied),patch.object(semantic_cache,'request') as request:
            self.assertIsNone(semantic_cache.lookup(self.paraphrase,denied,self.event))
            request.assert_not_called()

    def test_postgres_query_bind_compiles(self):
        from unittest.mock import MagicMock
        from sqlalchemy.dialects import postgresql
        from types import SimpleNamespace
        self.prepare()
        c=MagicMock();c.dialect.name='postgresql';c.execute.return_value.first.return_value=None
        semantic_reuse.nearest(c,self.users['a'],SimpleNamespace(private=True,shared=False,consent=True),[1.]+[0.]*383,'fixture-encoder')
        query,params=c.execute.call_args.args
        compiled=query.compile(dialect=postgresql.dialect())
        self.assertIn('semantic_query',compiled.params)
        self.assertIn('CAST(%(semantic_query)s AS vector)',str(compiled));self.assertIn('semantic_query',params)

if __name__=='__main__':unittest.main()
