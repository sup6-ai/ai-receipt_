# Database engine configuration, SQLAlchemy Core schema definitions, ID/timestamp helpers, and idempotent startup migrations.
# Import standard-library modules: os for environment config, time for Unix timestamps, and uuid for primary-key generation.
import os, time, uuid
# Import SQLAlchemy Core schema primitives, column types, constraints, raw SQL text helper, and connection event hooks.
from sqlalchemy import create_engine, MetaData, Table, Column, String, Text, Float, Integer, BigInteger, Boolean, JSON, ForeignKey, Index, UniqueConstraint, text, event
# Import SQLAlchemy URL helpers (make_url kept for callers/inspection) to safely construct Postgres connection strings.
from sqlalchemy.engine import URL, make_url
# Read the configured database connection URI, defaulting to a local SQLite database file for zero-setup development.
DB=os.getenv('DATABASE_URL','sqlite:///./receipt.db')
# If Postgres credentials are provided without an explicit DATABASE_URL, assemble the psycopg connection URL for the Compose db service.
if os.getenv('POSTGRES_PASSWORD') and not os.getenv('DATABASE_URL'):
    # Build a full postgresql+psycopg URL with the unmasked password so SQLAlchemy can authenticate directly.
    DB=URL.create('postgresql+psycopg',username='receipt',password=os.environ['POSTGRES_PASSWORD'],host='db',port=5432,database='receipt').render_as_string(hide_password=False)
# Normalize legacy `postgresql://` URIs to use the installed psycopg v3 driver (`postgresql+psycopg://`).
if DB.startswith('postgresql://'):
    # Replace only the leading scheme prefix once.
    DB=DB.replace('postgresql://','postgresql+psycopg://',1)
# Create the shared SQLAlchemy engine with pre-ping health checks and SQLite concurrency/threading options when using SQLite.
engine=create_engine(DB, pool_pre_ping=True, **({'connect_args':{'check_same_thread':False,'timeout':30}} if DB.startswith('sqlite') else {}))
# Register per-connection SQLite PRAGMAs so foreign keys and lock timeouts behave safely across concurrent threads.
if DB.startswith('sqlite'):
    # Why we need it: SQLite disables foreign-key enforcement by default and uses a short lock timeout that causes busy errors under concurrent requests.
    # What it does: Attaches a connect listener that enables `PRAGMA foreign_keys=ON` and sets a 30-second busy timeout on every new SQLite connection.
    @event.listens_for(engine,'connect')
    def sqlite_setup(dbapi,rec):
        # Open a raw DB-API cursor to run connection-level PRAGMA statements.
        cur=dbapi.cursor()
        # Enforce declared foreign-key constraints on all writes in this SQLite connection.
        cur.execute('PRAGMA foreign_keys=ON')
        # Wait up to 30,000 ms for SQLite write locks to clear instead of failing immediately.
        cur.execute('PRAGMA busy_timeout=30000')
        # Close the temporary setup cursor cleanly.
        cur.close()
# Shared SQLAlchemy MetaData registry collecting all tables and indexes for schema creation.
metadata=MetaData()
# Why we need it: Entities such as organisations, users, events, findings, and connections require collision-free 36-character string primary keys.
# What it does: Generates and returns a new random UUIDv4 string.
def uid():
    # Return a canonical hyphenated UUID4 string.
    return str(uuid.uuid4())
# Why we need it: Events, sessions, invites, and audit records require consistent UTC Unix epoch timestamps.
# What it does: Returns the current wall-clock time as a floating-point seconds-since-epoch timestamp.
def ts():
    # Read current epoch seconds via standard-library time.time().
    return time.time()
# Why we need it: Prompt fingerprint retention for similarity matching must be configurable by environment without crashing on bad env values.
# What it does: Parses `MATCH_HISTORY_TTL_SECONDS` as a positive integer, falling back to 30 days (2,592,000 seconds) if unset, non-numeric, or non-positive.
def match_history_seconds():
    # Guard against non-integer environment overrides.
    try:
        # Read the TTL env var with a 30-day default in seconds.
        value=int(os.getenv('MATCH_HISTORY_TTL_SECONDS','2592000'))
    # Fall back to the 30-day default if parsing raises ValueError.
    except ValueError:
        value=2592000
    # Reject zero or negative TTLs by returning the 30-day default when `value` is not strictly positive.
    return value if value>0 else 2592000
# Organisations table storing tenant IDs, display names, and per-org JSON settings (currency, budgets, policies).
orgs=Table('ar_organisations',metadata,Column('id',String(36),primary_key=True),Column('name',String(120),nullable=False),Column('config',JSON,nullable=False,default=dict))
# Monthly monitoring allocations. Empty team identifies a department allocation.
# Scoped budgets table storing optional monthly currency budgets and token allowances per `(org_id, department, team)`.
scoped_budgets = Table('ar_scoped_budgets', metadata,
    Column('org_id', String(36), ForeignKey('ar_organisations.id'), primary_key=True),
    Column('department', String(120), primary_key=True),
    Column('team', String(120), primary_key=True),
    Column('budget_currency', String(3), nullable=False),
    Column('monthly_budget', Text),  # exact decimal, matching organisation settings
    Column('monthly_token_allowance', BigInteger))
# Users table storing account identity, org membership, department/team hierarchy, primary/extra RBAC roles, password hash, and active flag.
users=Table('ar_users',metadata,Column('id',String(36),primary_key=True),Column('org_id',String(36),ForeignKey('ar_organisations.id'),nullable=False,index=True),Column('email',String(254),unique=True,nullable=False),Column('name',String(120),nullable=False),Column('department',String(120),nullable=False),Column('team',String(120),nullable=False),Column('role',String(16),nullable=False),Column('extra_roles',JSON),Column('password',Text,nullable=False),Column('active',Boolean,nullable=False,default=True))
# Sessions table storing hashed browser session and API token credentials with kind, label, expiration, and creation timestamps.
sessions=Table('ar_sessions',metadata,Column('token_hash',String(64),primary_key=True),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False,index=True),Column('kind',String(16),nullable=False),Column('label',String(120),nullable=False),Column('expires',Float,nullable=False),Column('created',Float,nullable=False))
# Invites table storing hashed single-use invite tokens bound to an organisation, email, department, team, and expiry.
invites=Table('ar_invites',metadata,Column('hash',String(64),primary_key=True),Column('org_id',String(36),ForeignKey('ar_organisations.id'),nullable=False),Column('email',String(254),nullable=False),Column('department',String(120),nullable=False),Column('team',String(120),nullable=False),Column('expires',Float,nullable=False))
# Enrolments table storing short-lived hashed enrolment codes linking a user to device/CLI onboarding flows.
enrolments=Table('ar_enrolments',metadata,Column('hash',String(64),primary_key=True),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False),Column('expires',Float,nullable=False))
# Additive schema: no changes to existing receipts or accounts.
# Connections table tracking browser-approved device pairing handshakes (PKCE challenge, ticket/browser/device hashes, state, expiry).
connections=Table('ar_connections',metadata,
    Column('id',String(36),primary_key=True),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False,index=True),
    Column('browser_hash',String(64),nullable=False),Column('ticket_hash',String(64),nullable=False),
    Column('challenge',String(43)),Column('label',String(120)),Column('state',String(20),nullable=False),
    Column('expires',Float,nullable=False,index=True),Column('device_hash',String(64)))
# Events table recording executed AI receipts with token counts, latency, cost/carbon estimates, failure status, details JSON, and org/team attribution.
events=Table('ar_events',metadata,Column('id',String(150),primary_key=True),Column('org_id',String(36),ForeignKey('ar_organisations.id'),nullable=False),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False),Column('at',Float,nullable=False),Column('source',String(80),nullable=False),Column('kind',String(40),nullable=False),Column('trace',String(180)),Column('session',String(180)),Column('model',String(180)),Column('input_tokens',Float),Column('output_tokens',Float),Column('cached_tokens',Float),Column('cache_write',Float),Column('duration_ms',Float),Column('failed',Boolean,nullable=False,default=False),Column('details',JSON,nullable=False,default=dict),Column('estimated_usd',Float),Column('co2_g',Float),Column('energy_kwh',Float),Column('dept',String(120),nullable=False),Column('team',String(120),nullable=False),Column('member',String(120),nullable=False))
# Composite index accelerating per-org, per-user, time-ordered receipt queries.
Index('ar_event_scope_time',events.c.org_id,events.c.user_id,events.c.at)
# Prompts table storing SHA-256 prompt fingerprints, embedding vectors, timestamps, and optional org-sharing flag without raw prompt text.
prompts=Table('ar_prompts',metadata,Column('id',String(36),primary_key=True),Column('org_id',String(36),ForeignKey('ar_organisations.id'),nullable=False),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False),Column('hash',String(64),nullable=False),Column('embedding_kind',String(32),nullable=False),Column('embedding',JSON,nullable=False),Column('at',Float,nullable=False),Column('shared',Boolean,nullable=False,server_default=text('false')),UniqueConstraint('user_id','hash','embedding_kind'))
# Index supporting fast exact prompt-hash lookups within an organisation.
Index('ar_prompt_hash',prompts.c.org_id,prompts.c.hash)
# Index supporting per-user prompt history pruning and recent-window scans.
Index('ar_prompt_user_time',prompts.c.user_id,prompts.c.at)
# Findings table storing optimisation recommendations, comparisons, user decisions, and timestamps.
findings=Table('ar_findings',metadata,Column('id',String(36),primary_key=True),Column('org_id',String(36),ForeignKey('ar_organisations.id'),nullable=False),Column('user_id',String(36),ForeignKey('ar_users.id'),nullable=False),Column('at',Float,nullable=False),Column('kind',String(60),nullable=False),Column('reason',Text,nullable=False),Column('mode',String(40),nullable=False),Column('comparison',JSON),Column('status',String(40),nullable=False),Column('decision_at',Float),Column('session',String(180)))
# Composite index accelerating per-org, per-user, time-ordered findings queries.
Index('ar_findings_scope_time',findings.c.org_id,findings.c.user_id,findings.c.at)

# Why we need it: Application startup must ensure all tables exist and apply additive schema/index migrations safely across both SQLite and PostgreSQL.
# What it does: Creates missing tables via SQLAlchemy metadata, adds incremental columns/indexes, migrates unambiguous single-admin orgs to `owner`, and enables pgvector columns/HNSW index on PostgreSQL.
def init():
    # Create any tables and indexes declared in `metadata` that do not already exist.
    metadata.create_all(engine)
    # Additive migration: earlier fingerprints are private and age out normally.
    # Import SQLAlchemy's runtime schema inspector locally for additive column checks.
    from sqlalchemy import inspect
    # Run additive table alterations and index creation inside a single database transaction.
    with engine.begin() as c:
        # Add the `extra_roles` JSON column on legacy `ar_users` tables that predate multi-role support.
        if 'extra_roles' not in {x['name'] for x in inspect(c).get_columns('ar_users')}:
            # Append nullable `extra_roles` JSON column to `ar_users`.
            c.execute(text("ALTER TABLE ar_users ADD COLUMN extra_roles JSON"))
        # Only migrate an unambiguous legacy creator. Never choose between admins.
        # Promote a lone active legacy `admin` to `owner` per organisation when no ambiguity exists.
        c.execute(text("""UPDATE ar_users SET role='owner' WHERE role='admin' AND active
            AND org_id IN (SELECT org_id FROM ar_users WHERE role IN ('owner','admin') GROUP BY org_id HAVING COUNT(*)=1)"""))
        # Enforce at most one `owner` user per organisation via a partial unique index.
        c.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ar_one_owner ON ar_users(org_id) WHERE role='owner'"))
        # Add the `shared` boolean column on legacy `ar_prompts` tables defaulting existing rows to private (`FALSE`).
        if 'shared' not in {x['name'] for x in inspect(c).get_columns('ar_prompts')}:
            # Append `shared` column with NOT NULL DEFAULT FALSE so existing fingerprints stay private.
            c.execute(text('ALTER TABLE ar_prompts ADD COLUMN shared BOOLEAN NOT NULL DEFAULT FALSE'))
        # Create composite index supporting org-wide shared prompt similarity queries ordered by timestamp.
        c.execute(text('CREATE INDEX IF NOT EXISTS ar_prompt_shared_time ON ar_prompts (org_id, shared, embedding_kind, at)'))
    # Enable pgvector extension, native 384-D vector columns, and HNSW cosine index only when running on PostgreSQL.
    if engine.dialect.name=='postgresql':
        # Apply pgvector DDL statements atomically in a dedicated PostgreSQL transaction.
        with engine.begin() as c:
            # Ensure the `vector` extension is installed in the target PostgreSQL database.
            c.execute(text('CREATE EXTENSION IF NOT EXISTS vector'))
            # Add native 384-dimensional vector column to `ar_answer_vectors` if not already present.
            c.execute(text('ALTER TABLE ar_answer_vectors ADD COLUMN IF NOT EXISTS semantic_vec vector(384)'))
            # Keep embeddings separate per algorithm; the native semantic vector index is 384D.
            # Add native 384-dimensional vector column to `ar_prompts` for fast ANN similarity search.
            c.execute(text('ALTER TABLE ar_prompts ADD COLUMN IF NOT EXISTS semantic_vec vector(384)'))
            # Create an HNSW cosine-distance index on `ar_prompts.semantic_vec` if it does not already exist.
            c.execute(text('CREATE INDEX IF NOT EXISTS ar_prompt_semantic ON ar_prompts USING hnsw (semantic_vec vector_cosine_ops)'))

# Device-initiated setup. No account is attached until the browser approves.
# Desktop requests table tracking unauthenticated device-initiated pairing requests awaiting browser confirmation.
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
# Team answers table storing cached exact-match or team-shared Q&A entries scoped by org, author, department, team, and context.
answers = Table("ar_team_answers", metadata,
    Column("id",String(64),primary_key=True),
    Column("org_id",String(36),ForeignKey("ar_organisations.id"),nullable=False,index=True),
    Column("author",String(36),ForeignKey("ar_users.id"),nullable=False),
    Column("department",String(120),nullable=False),Column("team",String(120),nullable=False),
    Column("context",String(120),nullable=False),Column("answer",Text,nullable=False),
    Column("expires",Float,nullable=False,index=True))
# Additive answer-to-embedding index. Deleting an answer also deletes its vector.
# Answer vectors table storing semantic embeddings for cached answers with cascading deletes on answer expiration/removal.
answer_vectors = Table('ar_answer_vectors', metadata,
    Column('answer_id', String(64), ForeignKey('ar_team_answers.id', ondelete='CASCADE'), primary_key=True),
    Column('expires', Float, nullable=False), Column('revision', String(120), nullable=False),
    Column('embedding', JSON, nullable=False))
# Reconciled table storing immutable human-reviewed billing comparison audit rows linked one-to-one with `ar_events`.
reconciled = Table("ar_reconciled",metadata,
    Column("event_id",String(150),ForeignKey("ar_events.id"),primary_key=True),
    Column("evidence",String(64),unique=True,nullable=False),
    Column("reviewer",String(120),nullable=False),
    Column("reviewed_at",Float,nullable=False),
    Column("baseline_usd",String(48),nullable=False),Column("charged_usd",String(48),nullable=False))
