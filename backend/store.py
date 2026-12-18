import os, time, uuid
from sqlalchemy import create_engine, MetaData, Table, Column, String, Text, Float, Integer, BigInteger, Boolean, JSON, ForeignKey, Index, UniqueConstraint, text, event
from sqlalchemy.engine import URL, make_url
DB=os.getenv('DATABASE_URL','sqlite:///./receipt.db')
if os.getenv('POSTGRES_PASSWORD') and not os.getenv('DATABASE_URL'):
    DB=URL.create('postgresql+psycopg',username='receipt',password=os.environ['POSTGRES_PASSWORD'],host='db',port=5432,database='receipt').render_as_string(hide_password=False)
if DB.startswith('postgresql://'): DB=DB.replace('postgresql://','postgresql+psycopg://',1)
engine=create_engine(DB, pool_pre_ping=True, **({'connect_args':{'check_same_thread':False,'timeout':30}} if DB.startswith('sqlite') else {}))
if DB.startswith('sqlite'):
    @event.listens_for(engine,'connect')
    def sqlite_setup(dbapi,rec):
        cur=dbapi.cursor();cur.execute('PRAGMA foreign_keys=ON');cur.execute('PRAGMA busy_timeout=30000');cur.close()
metadata=MetaData()
def uid(): return str(uuid.uuid4())
def ts(): return time.time()
def match_history_seconds():
    try: value=int(os.getenv('MATCH_HISTORY_TTL_SECONDS','2592000'))
    except ValueError:value=2592000
    return value if value>0 else 2592000
orgs=Table('ar_organisations',metadata,Column('id',String(36),primary_key=True),Column('name',String(120),nullable=False),Column('config',JSON,nullable=False,default=dict))
# Monthly monitoring allocations. Empty team identifies a department allocation.
scoped_budgets = Table('ar_scoped_budgets', metadata,
    Column('org_id', String(36), ForeignKey('ar_organisations.id'), primary_key=True),
    Column('department', String(120), primary_key=True),
    Column('team', String(120), primary_key=True),
    Column('budget_currency', String(3), nullable=False),
    Column('monthly_budget', Text),  # exact decimal, matching organisation settings
    Column('monthly_token_allowance', BigInteger))
users=Table('ar_users',metadata,Column('id',String(36),primary_key=True),Column('org_id',String(36),ForeignKey('ar_organisations.id'),nullable=False,index=True),Column('email',String(254),unique=True,nullable=False),Column('name',String(120),nullable=False),Column('department',String(120),nullable=False),Column('team',String(120),nullable=False),Column('role',String(16),nullable=False),Column('extra_roles',JSON),Column('password',Text,nullable=False),Column('active',Boolean,nullable=False,default=True))
sessions=Table('ar_sessions',metadata,Column('token_hash',String(64),primary_key=True),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False,index=True),Column('kind',String(16),nullable=False),Column('label',String(120),nullable=False),Column('expires',Float,nullable=False),Column('created',Float,nullable=False))
invites=Table('ar_invites',metadata,Column('hash',String(64),primary_key=True),Column('org_id',String(36),ForeignKey('ar_organisations.id'),nullable=False),Column('email',String(254),nullable=False),Column('department',String(120),nullable=False),Column('team',String(120),nullable=False),Column('expires',Float,nullable=False))
enrolments=Table('ar_enrolments',metadata,Column('hash',String(64),primary_key=True),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False),Column('expires',Float,nullable=False))
# Additive schema: no changes to existing receipts or accounts.
connections=Table('ar_connections',metadata,
    Column('id',String(36),primary_key=True),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False,index=True),
    Column('browser_hash',String(64),nullable=False),Column('ticket_hash',String(64),nullable=False),
    Column('challenge',String(43)),Column('label',String(120)),Column('state',String(20),nullable=False),
    Column('expires',Float,nullable=False,index=True),Column('device_hash',String(64)))
events=Table('ar_events',metadata,Column('id',String(150),primary_key=True),Column('org_id',String(36),ForeignKey('ar_organisations.id'),nullable=False),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False),Column('at',Float,nullable=False),Column('source',String(80),nullable=False),Column('kind',String(40),nullable=False),Column('trace',String(180)),Column('session',String(180)),Column('model',String(180)),Column('input_tokens',Float),Column('output_tokens',Float),Column('cached_tokens',Float),Column('cache_write',Float),Column('duration_ms',Float),Column('failed',Boolean,nullable=False,default=False),Column('details',JSON,nullable=False,default=dict),Column('estimated_usd',Float),Column('co2_g',Float),Column('energy_kwh',Float),Column('dept',String(120),nullable=False),Column('team',String(120),nullable=False),Column('member',String(120),nullable=False))
Index('ar_event_scope_time',events.c.org_id,events.c.user_id,events.c.at)
prompts=Table('ar_prompts',metadata,Column('id',String(36),primary_key=True),Column('org_id',String(36),ForeignKey('ar_organisations.id'),nullable=False),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False),Column('hash',String(64),nullable=False),Column('embedding_kind',String(32),nullable=False),Column('embedding',JSON,nullable=False),Column('at',Float,nullable=False),Column('shared',Boolean,nullable=False,server_default=text('false')),UniqueConstraint('user_id','hash','embedding_kind'))
Index('ar_prompt_hash',prompts.c.org_id,prompts.c.hash)
Index('ar_prompt_user_time',prompts.c.user_id,prompts.c.at)
findings=Table('ar_findings',metadata,Column('id',String(36),primary_key=True),Column('org_id',String(36),ForeignKey('ar_organisations.id'),nullable=False),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False),Column('at',Float,nullable=False),Column('kind',String(60),nullable=False),Column('reason',Text,nullable=False),Column('mode',String(40),nullable=False),Column('comparison',JSON),Column('status',String(40),nullable=False),Column('decision_at',Float),Column('session',String(180)))
Index('ar_findings_scope_time',findings.c.org_id,findings.c.user_id,findings.c.at)

def init():
    metadata.create_all(engine)
    # Additive migration: earlier fingerprints are private and age out normally.
    from sqlalchemy import inspect
    with engine.begin() as c:
        c.execute(text("CREATE INDEX IF NOT EXISTS ar_events_org_time ON ar_events (org_id, at)"))
        c.execute(text("CREATE INDEX IF NOT EXISTS ar_events_dept_time ON ar_events (org_id, dept, at)"))
        c.execute(text("CREATE INDEX IF NOT EXISTS ar_events_session_time ON ar_events (user_id, session, at)"))
        if 'extra_roles' not in {x['name'] for x in inspect(c).get_columns('ar_users')}:
            c.execute(text("ALTER TABLE ar_users ADD COLUMN extra_roles JSON"))
        # Only migrate an unambiguous legacy creator. Never choose between admins.
        c.execute(text("""UPDATE ar_users SET role='owner' WHERE role='admin' AND active
            AND org_id IN (SELECT org_id FROM ar_users WHERE role IN ('owner','admin') GROUP BY org_id HAVING COUNT(*)=1)"""))
        c.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ar_one_owner ON ar_users(org_id) WHERE role='owner'"))
        if 'shared' not in {x['name'] for x in inspect(c).get_columns('ar_prompts')}:
            c.execute(text('ALTER TABLE ar_prompts ADD COLUMN shared BOOLEAN NOT NULL DEFAULT FALSE'))
        c.execute(text('CREATE INDEX IF NOT EXISTS ar_prompt_shared_time ON ar_prompts (org_id, shared, embedding_kind, at)'))
    if engine.dialect.name=='postgresql':
        with engine.begin() as c:
            c.execute(text('CREATE EXTENSION IF NOT EXISTS vector'))
            c.execute(text('ALTER TABLE ar_answer_vectors ADD COLUMN IF NOT EXISTS semantic_vec vector(384)'))
            # Keep embeddings separate per algorithm; the native semantic vector index is 384D.
            c.execute(text('ALTER TABLE ar_prompts ADD COLUMN IF NOT EXISTS semantic_vec vector(384)'))
            c.execute(text('CREATE INDEX IF NOT EXISTS ar_prompt_semantic ON ar_prompts USING hnsw (semantic_vec vector_cosine_ops)'))

# Device-initiated setup. No account is attached until the browser approves.
desktop_requests=Table('ar_desktop_requests',metadata,
    Column('id',String(36),primary_key=True),
    Column('browser_proof_hash',String(64),nullable=False),
    Column('challenge',String(43),nullable=False),
    Column('label',String(120),nullable=False),
    Column('state',String(20),nullable=False),
    Column('expires',Float,nullable=False,index=True),
    Column('user_id',String(36),ForeignKey('ar_users.id')),
    Column('browser_hash',String(64)))

# Exact answers: separate account-private and team-shared key namespaces.
answers = Table("ar_team_answers", metadata,
    Column("id",String(64),primary_key=True),
    Column("org_id",String(36),ForeignKey("ar_organisations.id"),nullable=False,index=True),
    Column("author",String(36),ForeignKey("ar_users.id"),nullable=False),
    Column("department",String(120),nullable=False),Column("team",String(120),nullable=False),
    Column("context",String(120),nullable=False),Column("answer",Text,nullable=False),
    Column("expires",Float,nullable=False,index=True))
# Additive answer-to-embedding index. Deleting an answer also deletes its vector.
answer_vectors = Table('ar_answer_vectors', metadata,
    Column('answer_id', String(64), ForeignKey('ar_team_answers.id', ondelete='CASCADE'), primary_key=True),
    Column('expires', Float, nullable=False), Column('revision', String(120), nullable=False),
    Column('embedding', JSON, nullable=False))
reconciled = Table("ar_reconciled",metadata,
    Column("event_id",String(150),ForeignKey("ar_events.id"),primary_key=True),
    Column("evidence",String(64),unique=True,nullable=False),
    Column("reviewer",String(120),nullable=False),
    Column("reviewed_at",Float,nullable=False),
    Column("baseline_usd",String(48),nullable=False),Column("charged_usd",String(48),nullable=False))

# Client-observed execution evidence, separate from provider usage receipts.
# Additive table: existing databases and history are not rewritten.
optimisation_executions = Table('ar_optimisation_executions', metadata,
    Column('finding_id', String(36), ForeignKey('ar_findings.id', ondelete='CASCADE'), primary_key=True),
    Column('org_id', String(36), ForeignKey('ar_organisations.id'), nullable=False),
    Column('user_id', String(36), ForeignKey('ar_users.id'), nullable=False),
    Column('dept', String(120), nullable=False), Column('team', String(120), nullable=False),
    Column('at', Float, nullable=False), Column('evidence_id', String(64), nullable=False),
    Column('basis', String(40), nullable=False),
    UniqueConstraint('org_id', 'user_id', 'evidence_id'))
Index('ar_optimisation_execution_scope_time', optimisation_executions.c.org_id,
      optimisation_executions.c.user_id, optimisation_executions.c.at)
