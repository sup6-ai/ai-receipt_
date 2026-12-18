"""Integration tests against a fresh SQLite database. No real AI traffic or production credentials."""
import os, sys, unittest, tempfile, time, json, hashlib
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'backend'));sys.path.insert(0,str(ROOT/'integration'))
_TEMP=tempfile.TemporaryDirectory();os.environ['DATABASE_URL']='sqlite:///'+str(Path(_TEMP.name)/'test.db');os.environ.pop('REDIS_URL',None)
from fastapi.testclient import TestClient
from main import app
from store import engine,prompts,events
from sqlalchemy import select
from features import features
from analysis_rules import fingerprint
from telemetry import cost

class HostedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client=TestClient(app);cls.client.__enter__();cls.pw='test-long-password'
        def reg(email,name,org=None,invite=None):
            body={'email':email,'password':cls.pw,'name':name};body.update({'organisation':org} if org else {'invite':invite});r=cls.client.post('/api/register',json=body);assert r.status_code==200,r.text;return r.json()
        cls.admin=reg('owner@example.com','Owner','Team test');cls.other=reg('other@example.com','Other','Other company')
        cls.ah=cls.headers(cls.admin);cls.oh=cls.headers(cls.other)
        invite=cls.client.post('/api/invitations',headers=cls.ah,json={'email':'member@example.com','department':'Engineering','team':'Backend'});assert invite.status_code==200,invite.text
        cls.code=invite.json()['invite'];cls.member=reg('member@example.com','Member',invite=cls.code);cls.mh=cls.headers(cls.member)
        def dev(email):
            r=cls.client.post('/api/login',json={'email':email,'password':cls.pw,'kind':'device','label':'Test laptop'});assert r.status_code==200,r.text;return cls.headers(r.json())
        cls.dh=dev('member@example.com');cls.od=dev('other@example.com');cls.ad=dev('owner@example.com')
        cls.settings={'budget_usd':100,'cross_user_repetition':False}
        r=cls.client.put('/api/settings',headers=cls.ah,json=cls.settings);assert r.status_code==200,r.text
    @classmethod
    def tearDownClass(cls):cls.client.__exit__(None,None,None)
    @staticmethod
    def headers(obj):return {'Authorization':'Bearer '+obj['token']}
    def test_01_registration_invite_and_isolation(self):
        self.assertEqual(self.client.get('/api/dashboard').status_code,401)
        self.assertEqual(self.client.get('/api/members',headers=self.mh).status_code,403)
        self.assertEqual(len(self.client.get('/api/members',headers=self.ah).json()),2)
        self.assertEqual(len(self.client.get('/api/members',headers=self.oh).json()),1)
        self.assertEqual(self.client.get('/api/me',headers=self.dh).json()['department'],'Engineering')
        self.assertEqual(self.client.post('/api/register',json={'name':'Third','email':'member@example.com','password':self.pw,'invite':self.code}).status_code,400)
        self.assertEqual(self.client.put('/api/settings',headers=self.mh,json={}).status_code,403)
        self.assertEqual(self.client.get('/api/dashboard',headers=self.dh).status_code,403)
        self.assertEqual(self.client.patch('/api/members/'+self.member['user']['id'],headers=self.oh,json={'department':'x','team':'x'}).status_code,404)
    def test_review_answer_cache(self):
        from unittest.mock import MagicMock
        data=dict(prompt="What is the process for code reviews?",context="handbook/v2",platform="custom",model="test",matching=True,consent=True)
        user=self.other["user"]
        publication=dict(fingerprint=fingerprint(data["prompt"]),context=data["context"],consent=True,department=user["department"],team=user["team"],answer="Ask the team lead.",lifetime_hours=1)
        cache=MagicMock()
        cache.get.return_value=None
        cache.set.side_effect=[True,None]
        try:
            self.client.put("/api/settings",headers=self.oh,json={"cross_user_repetition":True})
            r=self.client.post("/api/team-answers",headers=self.oh,json=publication)
            self.assertEqual(r.status_code,200,r.text)
            def lookup():return self.client.post("/api/review",headers=self.oh,json=data).json()["answer"]
            with patch("function.redis_client",cache):
                self.assertEqual(lookup(),publication["answer"])
                self.assertFalse(any(call.args[0].startswith("ar:approved-current:") for call in cache.setex.call_args_list))
                self.assertEqual(lookup(),publication["answer"])
                self.assertTrue(any(call.args[0].startswith("ar:approved-current:") for call in cache.setex.call_args_list))
                cached=next(call.args[2] for call in cache.setex.call_args_list if call.args[0].startswith("ar:approved-current:"))
                self.assertEqual(json.loads(cached)["answer"],publication["answer"])
                self.client.delete("/api/team-answers/"+r.json()["id"],headers=self.oh)
                cache.get.return_value=cached
                self.assertIsNone(lookup())
        finally:
            self.client.put("/api/settings",headers=self.oh,json={"cross_user_repetition":False})

    def test_manual_review_and_balance(self):
        org=self.oh
        def summary(headers,suffix=""):
            return self.client.get("/api/dashboard"+suffix,headers=headers).json()["summary"]["usage_balance"]
        try:
            self.assertEqual(self.client.put("/api/settings",headers=org,json={"monthly_token_allowance":10000}).status_code,200)
            self.assertEqual(self.client.get("/api/settings",headers=org).json()["monthly_token_allowance"],10000)
            self.assertEqual(summary(org)["mode"],"token_allocation")
            self.assertEqual(summary(org)["token_limit"],10000)
            self.assertTrue(summary(org)["renews_at"].endswith("T00:00:00+00:00"))
            self.assertEqual(summary(org,"?dept=Administration")["mode"],"usage_only")
            self.assertEqual(summary(self.mh)["mode"],"usage_only")
            self.assertEqual(self.client.put("/api/settings",headers=org,json={"monthly_token_allowance":0}).status_code,422)
            request=dict(prompt="Please explain list comprehensions in Python",revision="Explain comprehensions",model="example",platform="custom",consent=True)
            r=self.client.post("/api/review",headers=org,json=request)
            self.assertEqual(r.status_code,200,r.text)
            self.assertLess(r.json()["revised"],r.json()["original"])
            self.assertIsNone(r.json()["prices"][0]["original"])
            self.assertEqual(self.client.post("/api/review",headers=self.od,json=request).status_code,403)
            f=r.json()["report"]["findings"][0]
            body={"ids":[f["id"]],"decision":"accepted_manual"}
            for who,expected in [(self.ah,0),(org,1),(org,0)]:
                self.assertEqual(self.client.post("/api/review/decision",headers=who,json=body).json()["updated"],expected)
        finally:
            self.client.put("/api/settings",headers=org,json={"monthly_token_allowance":None})

    def test_manual_receipt_privacy(self):
        from store import ts,uid
        from sqlalchemy import insert,delete
        ids=[uid(),uid()]
        with engine.begin() as c:
            for i,eid in enumerate(ids):
                c.execute(insert(events).values(id=eid,org_id=self.member["user"]["org_id"],user_id=self.member["user"]["id"],at=ts()-20+i,source="example",kind="inference",failed=False,dept="Engineering",team="Backend",member="Member",details={},input_tokens=100-20*i,output_tokens=10,co2_g=.1-.02*i))
        try:
            body=dict(before=ids[0],after=ids[1],same_task=True)
            for h in [self.ah,self.oh]:
                self.assertEqual(self.client.post("/api/review/receipts",headers=h,json=body).status_code,404)
            delta=self.client.post("/api/review/receipts",headers=self.mh,json=body).json()["difference"]
            self.assertEqual(delta["tokens"],20)
            self.assertAlmostEqual(delta["co2_g"],.02)
            self.assertIsNone(delta["cost"])
        finally:
            with engine.begin() as c:c.execute(delete(events).where(events.c.id.in_(ids)))

    def test_02_analyse_hash_comparison_and_decision(self):
        p='Can you please explain binary search in Python';meta,_=features(p,'session-a','mai-code-2-flash',proposal='explain binary search in Python');meta['platform']='copilot'
        r=self.client.post('/api/analyse',headers=self.dh,json=meta);self.assertEqual(r.status_code,200,r.text)
        found=r.json()['findings'];kinds={f['kind']:f for f in found};self.assertNotIn('model_switch',kinds);self.assertIn('prompt_compression',kinds)
        comp=kinds['prompt_compression']['comparison'];self.assertGreater(comp['potential_input_tokens_saved'],0);self.assertGreater(comp['potential_usd_saved'],0)
        fid=kinds['prompt_compression']['id'];self.assertEqual(self.client.post('/api/decision',headers=self.od,json={'ids':[fid],'decision':'accepted_manual'}).json()['updated'],0)
        self.assertEqual(self.client.post('/api/decision',headers=self.dh,json={'ids':[fid],'decision':'accepted_manual'}).json()['updated'],1)
        self.assertEqual(self.client.post('/api/decision',headers=self.dh,json={'ids':[fid],'decision':'rejected'}).json()['updated'],0)
        self.assertTrue(self.client.post('/api/analyse',headers=self.dh,json=meta).json()['exact'])
        self.assertFalse(self.client.post('/api/analyse',headers=self.od,json=meta).json()['exact'])
        self.assertNotIn(p,json.dumps(self.client.get('/api/dashboard',headers=self.ah).json()))
        self.assertNotIn(meta['hash'],json.dumps(self.client.get('/api/dashboard',headers=self.ah).json()))
        self.assertTrue(any(x['status']=='accepted_manual' for x in self.client.get('/api/dashboard',headers=self.mh).json()['findings']))
    def test_02a_compression_endpoint(self):
        line='ERROR database connection refused';body={'prompt':(line+'\n')*40,'consent':True}
        self.assertEqual(self.client.post('/api/compress',json=body).status_code,401)
        self.assertEqual(self.client.post('/api/compress',headers=self.ah,json=body).status_code,403)
        self.assertEqual(self.client.post('/api/compress',headers=self.dh,json=body|{'consent':False}).status_code,422)
        result={'proposal':line+'\n… caveman: 39 identical lines elided …\n','engines':['caveman'],'status':'candidate'}
        with patch('function.compressor.compress',return_value=result) as comp:
            r=self.client.post('/api/compress',headers=self.dh,json=body);self.assertEqual(r.status_code,200);self.assertEqual(r.json(),result);comp.assert_called_once_with(body['prompt'])
        with engine.connect() as c:self.assertFalse(c.execute(select(prompts.c.id).where(prompts.c.hash==fingerprint(body['prompt']))).first())
    def test_03_vector_similarity(self):
        meta,_=features('Explain bubble sort','semantic-session','expensive');meta.update(embedding_kind='minilm-v2',embedding=[1.0]+[0.0]*383)
        self.assertEqual(self.client.post('/api/analyse',headers=self.dh,json=meta).status_code,200)
        meta['hash']=fingerprint('Describe bubble sorting');meta['embedding']=[.95,.31225]+[0.0]*382
        with patch.dict(os.environ,{'MATCH_SIMILARITY_THRESHOLD':''}):r=self.client.post('/api/analyse',headers=self.dh,json=meta)
        self.assertEqual(r.status_code,200,r.text);self.assertIn('semantic_candidate',[x['kind'] for x in r.json()['findings']]);self.assertGreater(r.json()['nearest_similarity'],.9);self.assertIsNone(r.json()['similarity'])
    def test_03a_org_match_scope_and_encryption_key(self):
        from function import semantic_encoder
        from security import prompt_match_digest
        p='Compare marine ecosystems and coral reef habitats.'
        base,_=features(p,'org-match-session','expensive')
        body=base|{'matching_consent':True,'semantic_text':p,'embedding_kind':'none','embedding':[]}
        self.assertEqual(self.client.put('/api/settings',headers=self.ah,json={'cross_user_repetition':True}).status_code,200)
        try:
            with patch.object(semantic_encoder,'encode',return_value=[1.0]+[0.0]*383) as enc:
                first=self.client.post('/api/analyse',headers=self.dh,json=body).json()
                self.assertFalse(first['exact']);self.assertEqual(first['match_scope'],'organisation')
                second=self.client.post('/api/analyse',headers=self.ad,json=body).json()
                self.assertTrue(second['exact']);self.assertEqual(enc.call_count,1)
                self.assertFalse(self.client.post('/api/analyse',headers=self.od,json=body).json()['exact'])
                private=self.client.post('/api/analyse',headers=self.ad,json=base).json()
                self.assertFalse(private['exact']);self.assertEqual(private['match_scope'],'private')
                altered=body|{'semantic_text':'a different prompt'}
                self.assertEqual(self.client.post('/api/analyse',headers=self.dh,json=altered).status_code,422)
            with engine.connect() as c:
                self.assertIsNone(c.execute(select(prompts.c.id).where(prompts.c.hash==base['hash'])).first())
                expected=prompt_match_digest('org:'+self.admin['user']['org_id'],base['hash'])
                self.assertTrue(c.execute(select(prompts.c.id).where(prompts.c.hash==expected,prompts.c.shared==True)).first())
            self.assertNotEqual(prompt_match_digest('org:'+self.admin['user']['org_id'],base['hash']),prompt_match_digest('org:'+self.other['user']['org_id'],base['hash']))
        finally:self.client.put('/api/settings',headers=self.ah,json={'cross_user_repetition':False})
    def test_03b_cross_member_semantic_review(self):
        from function import semantic_encoder
        self.client.put('/api/settings',headers=self.ah,json={'cross_user_repetition':True})
        try:
            p='Describe the surface of the moon';q='Explain lunar surface features'
            def body(value):
                meta,_=features(value,'org-semantic-test','expensive');return meta|{'matching_consent':True,'semantic_text':value,'embedding_kind':'none','embedding':[]}
            v=[0.,1.]+[0.]*382;w=[0.,.96,.28]+[0.]*381
            with patch.object(semantic_encoder,'encode',side_effect=[v,w]),patch.dict(os.environ,{'MATCH_SIMILARITY_THRESHOLD':''}):
                self.assertEqual(self.client.post('/api/analyse',headers=self.dh,json=body(p)).status_code,200)
                result=self.client.post('/api/analyse',headers=self.ad,json=body(q)).json()
                self.assertFalse(result['exact']);self.assertAlmostEqual(result['nearest_similarity'],.96,places=3)
                self.assertIsNone(result['similarity']);self.assertIn('semantic_candidate',[x['kind'] for x in result['findings']])
            # A deletion removes authoritative history even if Redis has a stale hint.
            unique=body('Deletion fixture: diagram of a bicycle gear assembly')
            self.client.post('/api/analyse',headers=self.dh,json=unique)
            deleted=self.client.delete('/api/matching/history',headers=self.dh);self.assertEqual(deleted.status_code,200)
            with patch('function.cache_get',return_value='1'):
                result=self.client.post('/api/analyse',headers=self.ad,json=unique).json();self.assertFalse(result['exact'])
        finally:self.client.put('/api/settings',headers=self.ah,json={'cross_user_repetition':False})
    def test_04_sensitive_and_strict_metadata(self):
        text='Explain the password: SuperSecret123';meta,_=features(text,'private-session','expensive');self.assertTrue(meta['sensitive']);self.assertEqual(meta['embedding'],[])
        r=self.client.post('/api/analyse',headers=self.dh,json=meta);self.assertEqual(r.status_code,200,r.text);self.assertIn('redaction',[x['kind'] for x in r.json()['findings']]);
        with engine.connect() as c:self.assertFalse(c.execute(select(prompts.c.id).where(prompts.c.hash==meta['hash'])).first())
        self.assertEqual(self.client.post('/api/analyse',headers=self.dh,json=meta|{'prompt':text}).status_code,422)
    def test_05_telemetry_identity_and_billing(self):
        def attr(k,v):return {'key':k,'value':{'intValue' if isinstance(v,int) else 'stringValue':v}}
        now=str(time.time_ns());span={'name':'chat model','traceId':'ab'*16,'spanId':'bc'*8,'startTimeUnixNano':now,'attributes':[attr('gen_ai.response.model','mai-code-2-flash'),attr('gen_ai.usage.input_tokens',1000),attr('gen_ai.usage.output_tokens',200),attr('gen_ai.usage.cache_read.input_tokens',0),attr('gen_ai.usage.cache_write.input_tokens',0),attr('receipt.member','Spoofed identity'),attr('gen_ai.prompt','Raw prompt should not persist')]}
        doc={'resourceSpans':[{'resource':{'attributes':[attr('service.name','copilot-chat'),attr('receipt.org','Other company')]},'scopeSpans':[{'spans':[span]}]}]}
        self.assertEqual(self.client.post('/otel/v1/traces',json=doc).status_code,401)
        self.assertEqual(self.client.post('/otel/v1/traces',headers=self.ah,json=doc).status_code,403)
        for _ in range(2):self.assertEqual(self.client.post('/otel/v1/traces',headers=self.dh,json=doc).status_code,200)
        r=self.client.get('/api/dashboard',headers=self.ah).json();self.assertEqual(r['summary']['calls'],1);self.assertEqual(r['summary']['tokens'],1200);self.assertAlmostEqual(r['summary']['estimated_usd'],.0001);self.assertAlmostEqual(r['summary']['co2_g'],1200/1e6*(2.4/10500*1000)*.435*1000);self.assertEqual(r['groups'][0]['member'],'Member');self.assertEqual(r['groups'][0]['dept'],'Engineering');self.assertNotIn('Spoofed identity',json.dumps(r));self.assertNotIn('Raw prompt should not persist',json.dumps(r));self.assertEqual(self.client.get('/api/dashboard',headers=self.oh).json()['summary']['calls'],0)
        self.assertEqual(self.client.get('/api/dashboard',headers=self.mh).json()['summary']['calls'],1)
        self.assertEqual(r['confirmed_savings']['status'],'not_verified')
    def test_05a_carbon_report(self):
        from sqlalchemy import insert,delete
        from store import uid,ts
        # Add >200 rows to prove aggregate totals are not the bounded history.
        ids=[]
        try:
            with engine.begin() as c:
                batch=[]
                for i in range(205):
                    id=uid();ids.append(id);batch.append(dict(id=id,org_id=self.admin['user']['org_id'],user_id=self.member['user']['id'],at=ts()-60-i,kind='inference',source='fixture',model='report-fixture',dept='Engineering',team='Backend',member='Member',details={},failed=False,input_tokens=10,output_tokens=2,co2_g=None if i==0 else .01,energy_kwh=None if i==0 else .001,estimated_usd=None))
                c.execute(insert(events),batch)
            self.assertEqual(self.client.get('/api/carbon').status_code,401)
            self.assertEqual(self.client.get('/api/carbon',headers=self.dh).status_code,403)
            self.assertEqual(self.client.get('/api/carbon?period=invalid',headers=self.ah).status_code,422)
            d=self.client.get('/api/carbon?period=weekly',headers=self.ah).json()
            self.assertGreaterEqual(d['summary']['calls'],205);self.assertEqual(len(d['history']),200)
            fixture=next(m for m in d['models'] if m['model']=='report-fixture')
            self.assertEqual(fixture['calls'],205);self.assertEqual(fixture['carbon_coverage'],204)
            self.assertAlmostEqual(fixture['co2_g'],2.04);self.assertIsNone(fixture['estimated_usd'])
            self.assertIsNone(d['organisation_share_percent']);self.assertIsNone(d['confirmed_carbon_savings'])
            self.assertEqual(sum(r['calls'] for r in d['trend']),d['summary']['calls'])
            self.assertEqual(self.client.get('/api/carbon?dept=invalid',headers=self.ah).json()['summary']['calls'],0)
            other=self.client.get('/api/carbon',headers=self.oh).json();self.assertEqual(other['summary']['calls'],0);self.assertIsNone(other['summary']['co2_g'])
            member=self.client.get('/api/carbon?period=daily',headers=self.mh).json();self.assertGreaterEqual(member['summary']['calls'],205);self.assertIsNone(member['organisation_share_percent'])
            self.assertEqual(self.client.get('/api/carbon?member='+self.other['user']['id'],headers=self.mh).json()['summary']['calls'],0)
        finally:
            with engine.begin() as c:c.execute(delete(events).where(events.c.id.in_(ids)))
    def test_05b_scoped_receipts(self):
        from sqlalchemy import insert,delete,update
        from store import users,uid,ts
        rows=[]
        for user,department,inp,out,co2,usd in [(self.admin['user'],'Research',40,10,.5,.02),(self.member['user'],'Engineering',100,20,None,None),(self.other['user'],'Other',999,999,9,9)]:
            rows.append(dict(id=uid(),org_id=user['org_id'],user_id=user['id'],at=ts()-1,kind='inference',source='fixture',model='scope-fixture',dept=department,team='Test',member=user['name'],details={},failed=False,input_tokens=inp,output_tokens=out,co2_g=co2,estimated_usd=usd))
        try:
            with engine.begin() as c:c.execute(insert(events),rows)
            def report(headers,dept=''):
                response=self.client.get('/api/carbon',params={'period':'daily','dept':dept},headers=headers)
                self.assertEqual(response.status_code,200,response.text);return response.json()
            org=report(self.ah);dept=report(self.ah,'Research');eng=report(self.ah,'Engineering')
            self.assertEqual(sum(x['calls'] for x in org['departments']),org['summary']['calls'])
            self.assertEqual(sum(x['input_tokens'] or 0 for x in org['departments']),org['summary']['input_tokens'])
            self.assertEqual(dept['summary']['input_tokens'],40);self.assertEqual(dept['summary']['output_tokens'],10)
            self.assertAlmostEqual(dept['summary']['co2_g'],.5);self.assertAlmostEqual(dept['summary']['estimated_usd'],.02)
            self.assertIn('Research',org['department_options']);self.assertNotIn('Other',org['department_options'])
            self.assertEqual(report(self.mh,'Research')['summary']['calls'],0)
            self.assertNotIn('Research',report(self.mh)['department_options'])
            self.assertEqual(report(self.oh,'Other')['summary']['input_tokens'],999)
            self.assertEqual(report(self.oh,'Research')['summary']['calls'],0)
            self.assertEqual(eng['summary']['calls']+dept['summary']['calls'],org['summary']['calls'])
            with engine.begin() as c:c.execute(update(users).where(users.c.id==self.member['user']['id']).values(role='finance'))
            self.assertEqual(report(self.mh)['summary']['calls'],org['summary']['calls'])
            self.assertEqual(report(self.mh,'Research')['summary']['input_tokens'],40)
        finally:
            with engine.begin() as c:
                c.execute(update(users).where(users.c.id==self.member['user']['id']).values(role='member'))
                c.execute(delete(events).where(events.c.id.in_([r['id'] for r in rows])))
    def test_06_tool_loops(self):
        data={'kind':'tool_post','session':fingerprint('loop-test'),'hash':fingerprint('tool'),'result_hash':fingerprint('result'),'tool':'Read'}
        for _ in range(3):r=self.client.post('/api/tool',headers=self.dh,json=data)
        self.assertIn('agent_loop',[x['kind'] for x in r.json()['findings']]);r=self.client.post('/api/tool',headers=self.dh,json=data|{'kind':'tool_pre','result_hash':None});self.assertIn('redundant_tool',[x['kind'] for x in r.json()['findings']])
    def test_06a_pair_and_learned_route(self):
        from function import router
        rev='a'*40; eid='fixture-only'
        code=self.client.post('/api/devices/pair-code',headers=self.mh).json()['code']
        paired=self.client.post('/api/devices/pair',json={'code':code,'label':'Test integration'});self.assertEqual(paired.status_code,200)
        self.assertEqual(self.client.post('/api/devices/pair',json={'code':code}).status_code,400)
        ph=self.headers(paired.json())
        def spec(tier):return {'tier':tier,'billing':'token','context_limit':4096,'capabilities':['text'],'evaluation_id':eid}
        cfg=self.settings|{'routing_enabled':True,'model_catalogue':{'custom':{'expensive':spec('strong'),'cheap':spec('small')}},'routing_policies':{'custom':{'small_max':.3,'moderate_max':.7,'evaluation_id':eid,'router_revision':rev}}}
        self.assertEqual(self.client.put('/api/settings',headers=self.ah,json=cfg).status_code,422)
        prompt='Summarise a paragraph';meta,_=features(prompt,'routing-test','expensive');meta.update(platform='custom',routing_text=prompt,routing_context_complete=True,routing_consent=True,available_model_ids=['expensive','cheap'])
        with patch.object(router,'score',return_value=.1),patch.object(router,'revision',rev),patch('function.central_policy',return_value={k:cfg[k] for k in ('routing_enabled','model_catalogue','routing_policies')}),patch('function.current_rates',return_value={'expensive':{'input':10,'output':20},'cheap':{'input':2,'output':4}}):
            r=self.client.post('/api/analyse',headers=ph,json=meta);self.assertEqual(r.status_code,200,r.text)
            finding=next(f for f in r.json()['findings'] if f['kind']=='model_switch');self.assertEqual(finding['comparison']['potential_input_tokens_saved'],0);self.assertGreater(finding['comparison']['potential_usd_saved'],0);self.assertIsNone(finding['comparison']['potential_co2_g_saved'])
            from reconcile import reconcile
            from store import reconciled
            from sqlalchemy import delete
            payload=dict(platform="custom",request_id="billing-test",model="cheap",input_tokens=100,output_tokens=10,finding_id=finding["id"])
            with patch("execution.estimate_usage_cost",side_effect=lambda row,*args:0.010 if row["model"]=="expensive" else 0.004):
                self.assertEqual(self.client.post("/api/sdk/receipt",headers=self.od,json=payload).status_code,409)
                event=self.client.post("/api/sdk/receipt",headers=ph,json=payload)
                self.assertEqual(event.status_code,200,event.text)
                sid=event.json()["id"]
                try:
                    self.assertTrue(self.client.post("/api/sdk/receipt",headers=ph,json=payload).json()["duplicate"])
                    def savings():return self.client.get("/api/dashboard",headers=self.mh).json()["confirmed_savings"]
                    self.assertEqual(savings()["status"],"execution_backed_estimate")
                    self.assertAlmostEqual(savings()["usd"],0.006)
                    evidence=dict(platform="custom",request_id="billing-test",model="cheap",baseline_model="expensive",currency="USD",reviewed="yes",evidence_ref="test-only",baseline_tokens="150",baseline_co2_g="0.2",actual_co2_g="0.1",baseline_usd="0.009",charged_usd="0.004")
                    self.assertEqual(reconcile([evidence],self.member["user"]["org_id"],"test"),1)
                    self.assertAlmostEqual(savings()["usd"],0.005)
                    self.assertEqual(savings()["status"],"verified")
                    self.assertEqual(savings()["tokens"],40)
                    self.assertAlmostEqual(savings()["co2_g"],0.1)
                finally:
                    with engine.begin() as conn:
                        conn.execute(delete(reconciled).where(reconciled.c.event_id==sid))
                        conn.execute(delete(events).where(events.c.id==sid))
            for change in ({'routing_consent':False},{'routing_context_complete':False},{'available_model_ids':['expensive']},{'platform':'unconfigured'},{'routing_text':'password: private123456'}):
                response=self.client.post('/api/analyse',headers=ph,json=meta|change).json();self.assertNotIn('model_switch',[f['kind'] for f in response['findings']])
        self.assertNotIn(prompt,json.dumps(self.client.get('/api/dashboard',headers=self.ah).json()))
        self.client.post('/api/logout',headers=ph,json={})
    def test_07_device_revoke(self):
        r=self.client.get('/api/devices',headers=self.mh).json();self.assertEqual(len(r),1);did=r[0]['id'];self.assertEqual(self.client.delete('/api/devices/'+did,headers=self.oh).status_code,200);self.assertEqual(self.client.get('/api/me',headers=self.dh).status_code,200);self.client.delete('/api/devices/'+did,headers=self.mh);self.assertEqual(self.client.get('/api/me',headers=self.dh).status_code,401)
    def test_08_static_ui(self):
        import re
        page=self.client.get('/')
        self.assertEqual(page.status_code,200)
        script=re.search(r'src="(/assets/[^"]+\.js)"',page.text)
        self.assertIsNotNone(script)
        self.assertEqual(self.client.get(script.group(1)).status_code,200)
    def test_09_null_optional_price(self):
        self.assertAlmostEqual(cost({'model':'m','input_tokens':100,'output_tokens':100,'cached_tokens':None,'cache_write':None},{'m':{'input':1,'output':2,'cached':None,'write':None}}),.0003)

    def test_10_one_click_authorisation(self):
        import secrets
        from connection_flow import s256
        from unittest.mock import patch
        # Independent session; no interaction with earlier legacy device counts.
        with patch('function._attempts',{}):
            self.assertEqual(self.client.post('/api/connect/start').status_code,401)
            self.assertEqual(self.client.post('/api/connect/start',headers=self.od).status_code,403)
            start=self.client.post('/api/connect/start',headers=self.mh);self.assertEqual(start.status_code,200,start.text)
            r=start.json();route='/api/connect/'+r['id'];v=secrets.token_urlsafe(32);challenge=s256(v)
            self.assertEqual(self.client.get(route+'/status',headers=self.oh).status_code,404)
            self.assertEqual(self.client.post(route+'/approve',headers=self.mh).status_code,409)
            body={'ticket':r['ticket'],'challenge':challenge,'label':'Windows VS Code'}
            self.assertEqual(self.client.post(route+'/claim',json=body|{'ticket':secrets.token_urlsafe(32)}).status_code,409)
            self.assertEqual(self.client.post(route+'/claim',json=body).status_code,200)
            self.assertEqual(self.client.post(route+'/claim',json=body).status_code,409)
            self.assertEqual(self.client.get(route+'/status',headers=self.mh).json()['verification'],challenge[:8])
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).json(),{'state':'pending_approval'})
            self.assertEqual(self.client.post(route+'/approve',headers=self.oh).status_code,404)
            self.assertEqual(self.client.post(route+'/approve',headers=self.mh).status_code,200)
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':secrets.token_urlsafe(32)}).status_code,403)
            # Two exchanges cannot issue two tokens, even if concurrent.
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses=list(pool.map(lambda _:self.client.post(route+'/exchange',json={'verifier':v}),range(2)))
            self.assertEqual(sorted(x.status_code for x in responses),[200,409])
            issued=next(x.json() for x in responses if x.status_code==200);dh=self.headers(issued)
            self.assertEqual(issued['user']['id'],self.member['user']['id'])
            self.assertEqual(self.client.get('/api/me',headers=dh).json()['session_kind'],'device')
            self.assertNotIn('token',self.client.get(route+'/status',headers=self.mh).json())
            self.assertEqual(self.client.post(route+'/configured',headers=self.od).status_code,409)
            self.assertEqual(self.client.post(route+'/configured',headers=dh).status_code,200)
            self.assertEqual(self.client.get(route+'/status',headers=self.mh).json()['state'],'configured')
            self.assertEqual(self.client.post('/v1/traces',headers=dh,json={'resourceSpans':[]}).status_code,200)
            self.client.post('/api/logout',headers=dh,json={})
            self.assertEqual(self.client.get('/api/me',headers=dh).status_code,401)

    def test_11_cancel_expiry_and_session_binding(self):
        from connection_flow import s256
        from store import connections,ts
        from sqlalchemy import update
        import secrets
        with patch('function._attempts',{}):
            r=self.client.post('/api/connect/start',headers=self.ah).json();route='/api/connect/'+r['id'];v=secrets.token_urlsafe(32)
            self.assertEqual(self.client.post(route+'/claim',json={'ticket':r['ticket'],'challenge':s256(v),'label':'Cancel test'}).status_code,200)
            self.assertEqual(self.client.post(route+'/cancel',headers=self.ah).status_code,200)
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).status_code,409)
            r=self.client.post('/api/connect/start',headers=self.ah).json();route='/api/connect/'+r['id']
            with engine.begin() as c:c.execute(update(connections).where(connections.c.id==r['id']).values(expires=ts()-1))
            self.assertEqual(self.client.get(route+'/status',headers=self.ah).json()['state'],'expired')
            self.assertEqual(self.client.post(route+'/claim',json={'ticket':r['ticket'],'challenge':s256(v),'label':'Expired'}).status_code,409)
            session=self.client.post('/api/login',json={'email':'owner@example.com','password':self.pw}).json();sh=self.headers(session)
            r=self.client.post('/api/connect/start',headers=sh).json();route='/api/connect/'+r['id']
            self.assertEqual(self.client.post(route+'/claim',json={'ticket':r['ticket'],'challenge':s256(v),'label':'Logout test'}).status_code,200)
            self.assertEqual(self.client.post(route+'/approve',headers=self.ah).status_code,404)
            self.assertEqual(self.client.post(route+'/approve',headers=sh).status_code,200)
            self.client.post('/api/logout',headers=sh,json={})
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).status_code,403)

    def test_12_portable_installer_download(self):
        import io,zipfile,secrets
        from connection_flow import s256
        with patch('function._attempts',{}):
            path='/api/connect/installer';body={'server':'http://localhost:8000'}
            self.assertEqual(self.client.post(path,json=body).status_code,401)
            self.assertEqual(self.client.post(path,headers=self.ah,json={'server':'http://evil.test'}).status_code,400)
            result=self.client.post(path,headers=self.ah,json=body);self.assertEqual(result.status_code,200,result.text[:100] if result.status_code!=200 else '')
            with zipfile.ZipFile(io.BytesIO(result.content)) as z:
                data=json.loads(z.read('connection.json'));self.assertIn('Start-Connect.cmd',z.namelist());self.assertIn('runtime/portable_worker.py',z.namelist());self.assertNotIn('token',data)
            self.assertEqual(result.headers['x-ai-receipt-connection'],data['id']);route='/api/connect/'+data['id'];verifier=secrets.token_urlsafe(32)
            self.assertEqual(self.client.post(route+'/claim',json={'ticket':data['ticket'],'challenge':s256(verifier),'label':'Portable'}).status_code,200)
            self.assertEqual(self.client.post(route+'/approve',headers=self.oh).status_code,404)
            self.assertEqual(self.client.post(route+'/approve',headers=self.ah).status_code,200)
            exchanged=self.client.post(route+'/exchange',json={'verifier':verifier});self.assertEqual(exchanged.status_code,200);dh=self.headers(exchanged.json());self.assertEqual(self.client.get('/api/me',headers=dh).json()['session_kind'],'device');self.client.post('/api/logout',headers=dh,json={})

    def test_13_desktop_connection_reusable(self):
        import secrets
        from connection_flow import s256
        with patch('function._attempts',{}):
            v=secrets.token_urlsafe(48)
            r=self.client.post('/api/desktop/start',json={'challenge':s256(v),'label':'Desktop test'})
            self.assertEqual(r.status_code,200,r.text)
            d=r.json();route='/api/desktop/'+d['id'];proof={'proof':d['browser_proof']}
            self.assertNotIn('token',d)
            self.assertEqual(self.client.post(route+'/review',json=proof).status_code,401)
            self.assertEqual(self.client.post(route+'/review',headers=self.ah,json={'proof':secrets.token_urlsafe(32)}).status_code,403)
            self.assertEqual(self.client.post(route+'/review',headers=self.ah,json=proof).json()['verification'],s256(v)[:8])
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).json()['state'],'pending_approval')
            # Independent setup request never cancels the first request.
            another=self.client.post('/api/desktop/start',json={'challenge':s256(secrets.token_urlsafe(48)),'label':'Another setup'})
            self.assertEqual(another.status_code,200)
            self.assertEqual(self.client.post(route+'/approve',headers=self.mh,json=proof).status_code,200)
            self.assertEqual(self.client.post(route+'/approve',headers=self.oh,json=proof).status_code,409)
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':secrets.token_urlsafe(48)}).status_code,403)
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses=list(pool.map(lambda _:self.client.post(route+'/exchange',json={'verifier':v}),range(2)))
            self.assertEqual(sorted(r.status_code for r in responses),[200,409])
            issued=next(r.json() for r in responses if r.status_code==200);dh=self.headers(issued)
            self.assertEqual(issued['user']['id'],self.member['user']['id'])
            self.assertEqual(self.client.get('/api/me',headers=dh).json()['session_kind'],'device')
            self.assertEqual(self.client.post('/v1/traces',headers=dh,json={'resourceSpans':[]}).status_code,200)
            self.client.post('/api/logout',headers=dh,json={})

    def test_14_desktop_expiry_decline_and_logout(self):
        import secrets
        from connection_flow import s256
        from store import desktop_requests,ts
        from sqlalchemy import update
        with patch('function._attempts',{}):
            def start():
                v=secrets.token_urlsafe(48);d=self.client.post('/api/desktop/start',json={'challenge':s256(v),'label':'Test'}).json()
                return v,d,'/api/desktop/'+d['id'],{'proof':d['browser_proof']}
            v,d,route,proof=start()
            with engine.begin() as c:c.execute(update(desktop_requests).where(desktop_requests.c.id==d['id']).values(expires=ts()-1))
            self.assertEqual(self.client.post(route+'/approve',headers=self.ah,json=proof).status_code,410)
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).status_code,410)
            v,d,route,proof=start()
            self.assertEqual(self.client.post(route+'/decline',headers=self.ah,json=proof).status_code,200)
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).status_code,409)
            v,d,route,proof=start()
            sh=self.headers(self.client.post('/api/login',json={'email':'owner@example.com','password':self.pw}).json())
            self.assertEqual(self.client.post(route+'/approve',headers=sh,json=proof).status_code,200)
            self.client.post('/api/logout',headers=sh,json={})
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).status_code,403)

    def test_14b_currency_switch_preserves_budget(self):
        with patch('function.get_fx',return_value={'rate':92.51,'date':'2026-12-10'}):
            r=self.client.put('/api/settings',headers=self.oh,json={'preferred_currency':'INR','budget_currency':'INR','monthly_budget':'20'})
            self.assertEqual(r.status_code,200,r.text)
            r=self.client.put('/api/settings',headers=self.oh,json={'preferred_currency':'USD'})
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()['monthly_budget'],'20')
            self.assertEqual(r.json()['budget_currency'],'INR')
            self.assertEqual(r.json()['preferred_currency'],'USD')
            self.assertAlmostEqual(r.json()['budget_usd'],20/92.51)
            self.client.put('/api/settings',headers=self.oh,json={'monthly_budget':None})

    def test_15_installer_status_no_fake_download(self):
        from pathlib import Path
        exists=(ROOT/'backend/downloads/AIReceipt-Setup.exe').is_file()
        self.assertEqual(self.client.get('/api/desktop/download-status').json()['windows'],exists)
        if not exists:self.assertEqual(self.client.get('/api/desktop/windows.exe').status_code,503)


class RoleTests(unittest.TestCase):
    def test_scope_and_transfer(self):
        from sqlalchemy import insert
        from store import uid,ts
        with TestClient(app) as client,patch('function._attempts',{}):
            password="role-test-only-4321"
            def call(method,path,account=None,body=None,status=200):
                headers={"Authorization":"Bearer "+account["token"]} if account else {}
                r=client.request(method,"/api/"+path,json=body,headers=headers)
                self.assertEqual(r.status_code,status,(path,r.text[:140]))
                return r.json()
            def login(email,kind="web"):
                return call("POST","login",body=dict(email=email,password=password,kind=kind))
            owner=call("POST","register",body=dict(email="creator@roles.test",name="Creator",organisation="Roles",password=password))
            self.assertEqual(owner["user"]["role"],"owner")
            def add(name,dept,team,role,extra=None):
                email=name+"@roles.test"
                fields=dict(department=dept,team=team)
                invite=call("POST","invitations",owner,dict(email=email,**fields))
                user=call("POST","register",body=dict(email=email,name=name,password=password,invite=invite["invite"]))
                if role!="member":
                    call("PATCH","members/"+user["user"]["id"],owner,dict(**fields,role=role,extra_roles=extra or []))
                    call("GET","me",user,status=401)
                    user=login(email)
                return user
            lead=add("lead","Dev","Blue","team_lead")
            head=add("head","Dev","Green","department_head")
            employee=add("person","Dev","Blue","member")
            fin=add("finance","Sales","Blue","finance",["team_lead"])
            mgr=add("manager","Sales","Red","finance_manager")
            admin=add("second","Sales","Red","admin")
            def path(a):return "members/"+a["user"]["id"]
            with engine.begin() as c:
                for a in [lead,head,employee,fin,mgr,admin]:
                    u=a["user"]
                    c.execute(insert(events).values(id=uid(),org_id=u["org_id"],user_id=u["id"],at=ts(),source="test",kind="inference",dept=u["department"],team=u["team"],member=u["name"],failed=False,details={"private":"test"}))
            for a,count in [(lead,2),(head,3),(employee,1),(fin,6),(mgr,6),(admin,6),(owner,6)]:
                for endpoint in ("dashboard","carbon"):
                    result=call("GET",endpoint,a)
                    self.assertEqual(result["summary"]["calls"],count)
                    if endpoint=="dashboard":
                        self.assertTrue(all(not row["details"] for row in result["events"] if row["user_id"]!=a["user"]["id"]))
            self.assertEqual(call("GET","dashboard?dept=Sales",lead)["summary"]["calls"],0)
            self.assertEqual(len(call("GET","members",fin)),1)
            self.assertEqual(len(call("GET","members",head)),3)
            for a in (employee,lead,head,fin):
                call("GET","settings",a,status=403)
                call("PUT","settings",a,{"monthly_budget":10},403)
            call("POST","devices/pair-code",fin)
            device=login("finance@roles.test","device")
            call("GET","dashboard",device,status=403)
            call("PUT","settings",mgr,{"monthly_budget":25,"preferred_currency":"USD"})
            call("PUT","settings",mgr,{"cross_user_repetition":True},403)
            self.assertNotIn("cross_user_repetition",call("GET","settings",mgr))
            fields=dict(department="Dev",team="Blue")
            call("POST","invitations",lead,dict(email="ok@roles.test",**fields))
            call("POST","invitations",fin,dict(email="no@roles.test",**fields),403)
            call("PATCH",path(employee),head,dict(**fields,role="admin"),403)
            call("PATCH",path(employee),admin,dict(**fields,extra_roles=["admin"]),403)
            call("PATCH",path(employee),owner,dict(**fields,extra_roles=["owner"]),422)
            call("PATCH",path(owner),admin,dict(**fields,active=False),403)
            call("PATCH",path(employee),head,dict(department="Dev",team="Green"))
            call("GET","me",employee,status=401)
            call("POST","ownership/"+admin["user"]["id"],owner,{"password":"wrong"},403)
            call("POST","ownership/"+admin["user"]["id"],owner,{"password":password})
            for a in (owner,admin):call("GET","me",a,status=401)
            self.assertEqual(login("second@roles.test")["user"]["role"],"owner")
if __name__=="__main__": unittest.main()
