"""Additive nearest-answer review. Existing exact routes and Redis are unchanged.

The encoder processes prompt text transiently. Only an embedding, encoder revision
and the existing answer ID/expiry are retained. A candidate is not proof of
semantic equivalence: the user must review the actual answer before reuse.
"""
import math, os
from types import SimpleNamespace
from fastapi import Depends
from pydantic import Field
from sqlalchemy import select, insert, delete, text, and_, or_
import store
from function import Strict, device, similarity_threshold, add_event, create_findings
from model_router import semantic_encoder
from privacy import safe_routing_text
from analysis_rules import fingerprint, token_estimate
from optimisation import prompt_comparison
from function import label
from rbac import require

CONTEXT = 'copilot-reviewed-standalone-v1'
PRIVATE = 'private-native-answer'

class Query(Strict):
    platform: str = Field(default="copilot", pattern=r"^[a-z0-9_-]{1,60}$")
    model: str | None = Field(default=None, max_length=180)
    prompt: str = Field(min_length=1, max_length=100000)
    session: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    private: bool = True
    shared: bool = False
    consent: bool

class Confirm(Strict):
    answer_id: str = Field(pattern=r'^[a-f0-9]{64}$')
    expires: float
    private: bool = True
    shared: bool = False
    consent: bool


def vector(value):
    v = semantic_encoder.encode(value)
    if v is None or len(v) != 384 or not all(math.isfinite(x) for x in v):
        return None
    norm = math.sqrt(sum(x*x for x in v))
    return [x/norm for x in v] if norm else None


def scope(c, u, d):
    from execution import enabled
    if not d.consent: return None
    a = store.answers.c
    permitted = []
    if d.private:
        permitted.append(and_(a.context == PRIVATE, a.author == u['id']))
    if d.shared and enabled(c, u):
        permitted.append(a.context == CONTEXT)
    if not permitted:
        return None
    return and_(a.org_id == u['org_id'], a.department == u['department'],
                a.team == u['team'], a.expires > store.ts(), or_(*permitted))


def index(c, u, d, embedding, revision):
    from execution import private_key, key
    s = scope(c, u, d)
    if s is None:
        return 0
    fp = fingerprint(d.prompt)
    p = SimpleNamespace(fingerprint=fp, context=CONTEXT)
    ids = []
    if d.private: ids.append(private_key(u,p))
    if d.shared: ids.append(key(u,p,u['department'],u['team']))
    # Never let another member attach an embedding to someone else's answer.
    rows = c.execute(select(store.answers.c.id, store.answers.c.expires).where(
        s, store.answers.c.id.in_(ids), store.answers.c.author == u['id']).with_for_update()).all()
    t = store.answer_vectors
    for aid, expiry in rows:
        c.execute(delete(t).where(t.c.answer_id == aid))
        c.execute(insert(t).values(answer_id=aid, expires=expiry, revision=revision, embedding=[] if c.dialect.name == 'postgresql' else embedding))
        if c.dialect.name == 'postgresql':
            c.execute(text('UPDATE ar_answer_vectors SET semantic_vec=CAST(:v AS vector) WHERE answer_id=:aid'),
                      {'v':'['+','.join(map(str,embedding))+']','aid':aid})
    return len(rows)


def linked(c, u, d, revision):
    a,t = store.answers,store.answer_vectors
    s = scope(c,u,d)
    if s is None: return None
    return a.join(t, and_(a.c.id==t.c.answer_id,a.c.expires==t.c.expires)), and_(s,t.c.revision==revision)


def nearest(c, u, d, embedding, revision):
    pair = linked(c,u,d,revision)
    if pair is None: return None
    joined,rules=pair
    a,t=store.answers,store.answer_vectors
    if c.dialect.name == 'postgresql':
        # text() registers the bind parameter (literal_column() would not).
        score = text('1-(ar_answer_vectors.semantic_vec <=> CAST(:semantic_query AS vector)) AS score')
        q = select(a.c.id,a.c.expires,a.c.answer,score).select_from(joined).where(
            rules,text('ar_answer_vectors.semantic_vec IS NOT NULL')).order_by(text('score DESC'),a.c.id).limit(1)
        row = c.execute(q,{'semantic_query':'['+','.join(map(str,embedding))+']'}).first()
        if row is None: return None
        return row.id,row.expires,row.answer,float(row.score)
    # SQLite is used for isolated tests and small local deployments.
    best=None
    for row in c.execute(select(a.c.id,a.c.expires,a.c.answer,t.c.embedding).select_from(joined).where(rules).order_by(a.c.id)):
        if len(row.embedding)!=len(embedding): continue
        score=sum(x*y for x,y in zip(embedding,row.embedding))
        if math.isfinite(score) and (best is None or score>best[3]):
            best=(row.id,row.expires,row.answer,score)
    return best


def install(app):
    @app.post('/api/hooks/semantic/index')
    def index_answer(d:Query,u=Depends(device)):
        require(u,'optimisation.use')
        if not d.consent or not safe_routing_text(d.prompt): return {'indexed':0}
        v=vector(d.prompt); rev=semantic_encoder.revision
        if v is None or not rev: return {'indexed':0,'reason':'encoder_unavailable_or_input_not_supported'}
        with store.engine.begin() as c:
            return {'indexed':index(c,u,d,v,rev)}

    @app.post('/api/hooks/semantic/reuse')
    def review_answer(d:Query,u=Depends(device)):
        require(u,'optimisation.use')
        if not d.consent or not safe_routing_text(d.prompt): return {'hit':False}
        cutoff=similarity_threshold()
        if cutoff is None and os.getenv('MATCH_SEMANTIC_RANK_ONLY','0') != '1':
            return {'hit':False,'reason':'calibrated_threshold_required'}
        v=vector(d.prompt); rev=semantic_encoder.revision
        if v is None or not rev: return {'hit':False,'reason':'encoder_unavailable_or_input_not_supported'}
        with store.engine.begin() as c:
            row=nearest(c,u,d,v,rev)
            if not row: return {'hit':False}
            aid,expiry,answer,score=row
            if not math.isfinite(score) or (cutoff is not None and score<cutoff):
                return {'hit':False}
            if not safe_routing_text(answer): return {'hit':False}
            # Rank-only mode is a reviewed candidate, NOT automatic equivalence.
            add_event(c,u,kind='semantic_answer_preview',details={'similarity':score,'calibrated_threshold':cutoff is not None})
            finding=create_findings(c,u,[{'kind':'semantic_response_cache',
                'reason':'Nearest authorised saved answer was offered for review; equivalence is not verified.',
                'comparison': prompt_comparison(d.platform, label(d.model), token_estimate(d.prompt), 0, store.ts(), {}, expected_output=token_estimate(answer)),
                'mode':'manual_semantic_reuse'}],d.session)[0]
            return {'hit':True,'answer_id':aid,'expires':expiry,'answer':answer,'score':max(-1.,min(1.,score)),
                    'threshold_configured':cutoff is not None,'finding_id':finding['id']}

    @app.post('/api/hooks/semantic/accept')
    def confirm_answer(d:Confirm,u=Depends(device)):
        require(u,'optimisation.use')
        rev=semantic_encoder.revision
        if not rev:return {'hit':False}
        with store.engine.begin() as c:
            pair=linked(c,u,d,rev)
            if pair is None:return {'hit':False}
            joined,rules=pair; a=store.answers.c
            row=c.execute(select(a.answer).select_from(joined).where(rules,a.id==d.answer_id,a.expires==d.expires)).scalar_one_or_none()
            if not safe_routing_text(row):return {'hit':False}
            return {'hit':True,'answer':row}
