# Module-level docstring defining the additive nearest-answer review mechanism and its retention/review guarantees.
"""Additive nearest-answer review. Existing exact routes and Redis are unchanged.

The encoder processes prompt text transiently. Only an embedding, encoder revision
and the existing answer ID/expiry are retained. A candidate is not proof of
semantic equivalence: the user must review the actual answer before reuse.
"""
# Import math (for finiteness checks and L2 norm calculation) and os (for reading environment variable flags).
import math, os
# Import SimpleNamespace to construct a lightweight prompt-like object expected by `execution.private_key` and `execution.key`.
from types import SimpleNamespace
# Import Depends to inject the authenticated device/user context into FastAPI route handlers.
from fastapi import Depends
# Import Field to enforce validation bounds and regex patterns on request schema attributes.
from pydantic import Field
# Import SQLAlchemy query builders and boolean operators used to index and search answer vectors.
from sqlalchemy import select, insert, delete, text, and_, or_
# Import the persistence module providing database table metadata, engine transactions, and current timestamp helpers.
import store
# Import strict schema base class, device auth dependency, similarity threshold helper, and audit event/finding writers.
from function import Strict, device, similarity_threshold, add_event, create_findings
# Import the configured semantic encoder used to compute prompt embeddings and expose its active model revision.
from model_router import semantic_encoder
# Import the privacy filter to ensure sensitive or unsafe prompt/answer text is excluded from semantic indexing and reuse.
from privacy import safe_routing_text
# Import deterministic prompt fingerprinting so embeddings link back to exact stored answer keys.
from analysis_rules import fingerprint
# Import RBAC permission checker to gate semantic reuse endpoints behind the `optimisation.use` capability.
from rbac import require

# Define the shared-cache context identifier matching standalone copilot answers eligible for team reuse.
CONTEXT = 'copilot-reviewed-standalone-v1'
# Define the private-cache context identifier for single-user native answers.
PRIVATE = 'private-native-answer'

# Why we need it: Validates incoming semantic index and reuse requests while rejecting unknown fields via `Strict`.
# What it does: Defines the request payload schema containing prompt text, optional session hash, visibility scopes, and explicit user consent.
class Query(Strict):
    # Require a non-empty prompt bounded to 100,000 characters so oversized payloads cannot overwhelm the encoder.
    prompt: str = Field(min_length=1, max_length=100000)
    # Accept an optional 64-character lowercase hex session ID for linking generated review findings.
    session: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    # Allow searching or indexing the caller's own private answers by default.
    private: bool = True
    # Disable shared team-wide scope unless the caller explicitly requests it.
    shared: bool = False
    # Require an explicit boolean consent flag before processing or matching prompts semantically.
    consent: bool

# Why we need it: Validates requests to retrieve the full text of a previously previewed candidate answer after user confirmation.
# What it does: Defines the confirmation payload schema with answer ID, expiry timestamp, visibility scopes, and consent.
class Confirm(Strict):
    # Require the 64-character hex SHA-256 answer identifier returned by the preview endpoint.
    answer_id: str = Field(pattern=r'^[a-f0-9]{64}$')
    # Require the exact answer expiration timestamp to prevent matching stale or overwritten records.
    expires: float
    # Allow looking up the confirmed answer in the caller's private scope by default.
    private: bool = True
    # Disable shared scope lookup unless explicitly requested.
    shared: bool = False
    # Require explicit user consent to fetch and reuse the confirmed answer.
    consent: bool


# Why we need it: Similarity search requires unit-length 384-dimensional finite float vectors so dot products equal cosine similarity.
# What it does: Encodes `value` with `semantic_encoder`, validates its shape and finiteness, and returns the L2-normalized vector or `None`.
def vector(value):
    # Encode the input text into a raw embedding vector using the active semantic encoder.
    v = semantic_encoder.encode(value)
    # Reject missing vectors, unexpected dimensions (must be 384), or any NaN/Inf values.
    if v is None or len(v) != 384 or not all(math.isfinite(x) for x in v):
        # Return `None` so callers abort indexing or lookup cleanly when encoding fails.
        return None
    # Compute the Euclidean (L2) norm of the embedding vector for unit normalization.
    norm = math.sqrt(sum(x*x for x in v))
    # Return the unit-normalized vector if `norm` is non-zero; otherwise return `None` to avoid division by zero.
    return [x/norm for x in v] if norm else None


# Why we need it: Semantic queries must strictly respect user consent, org/department/team boundaries, expiry, and shared-cache enablement.
# What it does: Builds a SQLAlchemy `WHERE` clause filtering `store.answers` to authorized, unexpired rows for user `u` and request `d`, or returns `None`.
def scope(c, u, d):
    # Import `enabled` lazily to avoid circular import dependencies with `execution`.
    from execution import enabled
    # Abort immediately if the user has not granted consent for semantic processing.
    if not d.consent:
        # Return `None` to signal that no answers are eligible under current consent settings.
        return None
    # Alias the `store.answers` columns collection for concise filter expressions.
    a = store.answers.c
    # Collect per-visibility-mode predicates (`private` and/or `shared`) to combine with logical OR.
    permitted = []
    # Include the user's own private answers when `d.private` is enabled.
    if d.private:
        # Restrict private matches to the private context authored by the current user `u['id']`.
        permitted.append(and_(a.context == PRIVATE, a.author == u['id']))
    # Include shared team answers only when requested and shared caching is enabled for this org/user.
    if d.shared and enabled(c, u):
        # Match records stored under the shared standalone copilot context.
        permitted.append(a.context == CONTEXT)
    # If neither private nor permitted shared scope applies, no records can be accessed.
    if not permitted:
        # Return `None` so callers skip database queries when scope is empty.
        return None
    # Enforce tenant isolation (org, department, team), non-expiration, and at least one permitted visibility branch.
    return and_(a.org_id == u['org_id'], a.department == u['department'],
                a.team == u['team'], a.expires > store.ts(), or_(*permitted))


# Why we need it: Associates a normalized prompt embedding and encoder revision with the caller's own existing cached answer(s) without storing raw prompt text.
# What it does: Locates matching non-expired answers authored by `u` for the prompt's keys, replaces their rows in `store.answer_vectors`, and returns the indexed count.
def index(c, u, d, embedding, revision):
    # Import key-derivation helpers lazily to avoid circular imports with `execution`.
    from execution import private_key, key
    # Build the authorization and expiry filter for this user and request.
    s = scope(c, u, d)
    # Exit early with 0 indexed rows if scope validation failed or consent was missing.
    if s is None:
        # Return zero to indicate no answer vectors were written.
        return 0
    # Compute the deterministic SHA-256 fingerprint of the prompt to derive answer lookup keys.
    fp = fingerprint(d.prompt)
    # Construct a minimal namespace holding the fingerprint and shared context expected by the key builders.
    p = SimpleNamespace(fingerprint=fp, context=CONTEXT)
    # Initialize the list of candidate answer IDs corresponding to the requested visibility scopes.
    ids = []
    # Add the user-private deterministic answer key when private indexing is requested.
    if d.private:
        # Derive and append the private answer ID for user `u` and prompt `p`.
        ids.append(private_key(u,p))
    # Add the team-shared deterministic answer key when shared indexing is requested.
    if d.shared:
        # Derive and append the shared answer ID scoped to `u`'s department and team.
        ids.append(key(u,p,u['department'],u['team']))
    # Never let another member attach an embedding to someone else's answer.
    # Query matching authorized, unexpired answers authored by `u` and lock them for update during vector replacement.
    rows = c.execute(select(store.answers.c.id, store.answers.c.expires).where(
        s, store.answers.c.id.in_(ids), store.answers.c.author == u['id']).with_for_update()).all()
    # Alias the `store.answer_vectors` table for delete and insert statements.
    t = store.answer_vectors
    # Upsert the new embedding and revision for each matched answer ID.
    for aid, expiry in rows:
        # Remove any existing vector row for `aid` so only the latest embedding revision is stored.
        c.execute(delete(t).where(t.c.answer_id == aid))
        # Insert the vector metadata row; PostgreSQL stores the vector in `semantic_vec` instead of the JSON `embedding` column.
        c.execute(insert(t).values(answer_id=aid, expires=expiry, revision=revision, embedding=[] if c.dialect.name == 'postgresql' else embedding))
        # On PostgreSQL, populate the pgvector `semantic_vec` column via an explicit cast from the serialized array string.
        if c.dialect.name == 'postgresql':
            # Execute a parameterized update casting the formatted vector string into the `vector` type.
            c.execute(text('UPDATE ar_answer_vectors SET semantic_vec=CAST(:v AS vector) WHERE answer_id=:aid'),
                      {'v':'['+','.join(map(str,embedding))+']','aid':aid})
    # Return the number of answer records that were indexed or refreshed.
    return len(rows)


# Why we need it: Both similarity search and answer confirmation need a consistent join between valid answers and matching-revision vectors.
# What it does: Joins `store.answers` and `store.answer_vectors` on ID and expiry, returning `(joined_table, filter_clause)` or `None` if unauthorized.
def linked(c, u, d, revision):
    # Alias the answers and answer_vectors tables for building the join.
    a,t = store.answers,store.answer_vectors
    # Compute the authorized, unexpired answer scope for user `u` and request `d`.
    s = scope(c,u,d)
    # Abort if the caller has no valid authorized scope.
    if s is None:
        # Return `None` so callers report a cache miss without querying the database.
        return None
    # Return the inner-joined selectable (matching both ID and exact expiry) alongside the scope and encoder-revision predicates.
    return a.join(t, and_(a.c.id==t.c.answer_id,a.c.expires==t.c.expires)), and_(s,t.c.revision==revision)


# Why we need it: Finds the single highest-similarity authorized answer for a query embedding using pgvector on PostgreSQL or in-Python dot product on SQLite.
# What it does: Queries matching vectors for the active `revision` and returns `(id, expires, answer, score)` for the best candidate, or `None`.
def nearest(c, u, d, embedding, revision):
    # Build the authorized join and filter predicates for the current encoder revision.
    pair = linked(c,u,d,revision)
    # Stop if the user lacks consent or valid scope.
    if pair is None:
        # Return `None` to indicate no candidate could be retrieved.
        return None
    # Unpack the joined table expression and combined `WHERE` filter rules.
    joined,rules=pair
    # Alias tables for column access in backend-specific queries.
    a,t=store.answers,store.answer_vectors
    # Use native pgvector cosine distance (`<=>`) in SQL when running on PostgreSQL.
    if c.dialect.name == 'postgresql':
        # text() registers the bind parameter (literal_column() would not).
        # Compute cosine similarity as `1 - cosine_distance` so higher scores mean closer matches.
        score = text('1-(ar_answer_vectors.semantic_vec <=> CAST(:semantic_query AS vector)) AS score')
        # Select the top-scoring non-null vector row, breaking ties deterministically by `a.c.id`.
        q = select(a.c.id,a.c.expires,a.c.answer,score).select_from(joined).where(
            rules,text('ar_answer_vectors.semantic_vec IS NOT NULL')).order_by(text('score DESC'),a.c.id).limit(1)
        # Execute the query with the query embedding formatted as a pgvector literal string.
        row = c.execute(q,{'semantic_query':'['+','.join(map(str,embedding))+']'}).first()
        # Return `None` when no matching vector row exists.
        if row is None:
            # Signal a semantic miss to the caller.
            return None
        # Return the matched answer details and float cosine similarity score.
        return row.id,row.expires,row.answer,float(row.score)
    # SQLite is used for isolated tests and small local deployments.
    # Track the highest-scoring `(id, expires, answer, score)` tuple across candidate rows.
    best=None
    # Scan all eligible candidate vectors ordered deterministically by answer ID.
    for row in c.execute(select(a.c.id,a.c.expires,a.c.answer,t.c.embedding).select_from(joined).where(rules).order_by(a.c.id)):
        # Skip any corrupted or mismatched-dimension embeddings rather than failing or mis-scoring.
        if len(row.embedding)!=len(embedding):
            # Continue scanning remaining candidate vectors.
            continue
        # Compute cosine similarity via dot product since both query and stored vectors are L2-normalized.
        score=sum(x*y for x,y in zip(embedding,row.embedding))
        # Update `best` when the score is finite and strictly beats the current best score.
        if math.isfinite(score) and (best is None or score>best[3]):
            # Store the new top candidate tuple.
            best=(row.id,row.expires,row.answer,score)
    # Return the highest-scoring candidate tuple found, or `None` if no valid vectors matched.
    return best


# Why we need it: Exposes the semantic indexing, candidate preview, and confirmation HTTP endpoints on the FastAPI application.
# What it does: Registers the `/api/hooks/semantic/index`, `/api/hooks/semantic/reuse`, and `/api/hooks/semantic/accept` POST routes on `app`.
def install(app):
    # Why we need it: Allows clients to attach semantic embeddings to their own already-stored answers for later similarity preview.
    # What it does: Validates consent, safety, and encoder availability, then indexes embeddings for the caller's matching answers.
    @app.post('/api/hooks/semantic/index')
    def index_answer(d:Query,u=Depends(device)):
        # Enforce that the authenticated user holds the `optimisation.use` permission.
        require(u,'optimisation.use')
        # Refuse indexing when consent is absent or the prompt fails routing privacy/safety checks.
        if not d.consent or not safe_routing_text(d.prompt):
            # Return zero indexed rows without invoking the encoder.
            return {'indexed':0}
        # Compute the normalized embedding vector for the prompt.
        v=vector(d.prompt)
        # Read the active encoder revision identifier to version the stored embedding.
        rev=semantic_encoder.revision
        # Abort if encoding failed or the encoder has no valid revision string.
        if v is None or not rev:
            # Report zero indexed rows along with an explicit unavailability reason.
            return {'indexed':0,'reason':'encoder_unavailable_or_input_not_supported'}
        # Open a database transaction and upsert the embedding for matching caller-authored answers.
        with store.engine.begin() as c:
            # Run `index` inside the transaction and return the count of indexed records.
            return {'indexed':index(c,u,d,v,rev)}

    # Why we need it: Offers the closest authorized prior answer for human review when a new prompt resembles an existing one.
    # What it does: Checks threshold/rank-only policy, finds the nearest safe candidate, logs preview audit records, and returns the candidate for review.
    @app.post('/api/hooks/semantic/reuse')
    def review_answer(d:Query,u=Depends(device)):
        # Enforce that the authenticated user holds the `optimisation.use` permission.
        require(u,'optimisation.use')
        # Return a miss immediately if user consent is missing or the prompt is unsafe for routing.
        if not d.consent or not safe_routing_text(d.prompt):
            # Report a cache miss without running similarity search.
            return {'hit':False}
        # Fetch the calibrated similarity threshold if configured in settings.
        cutoff=similarity_threshold()
        # Block rank-only preview if no calibrated threshold is set and `MATCH_SEMANTIC_RANK_ONLY` is explicitly disabled.
        if cutoff is None and os.getenv('MATCH_SEMANTIC_RANK_ONLY','1') != '1':
            # Return a miss explaining that a calibrated threshold is required by configuration.
            return {'hit':False,'reason':'calibrated_threshold_required'}
        # Encode the incoming prompt into a unit-normalized embedding vector.
        v=vector(d.prompt)
        # Read the current semantic encoder revision to match only compatible stored vectors.
        rev=semantic_encoder.revision
        # Return a miss with reason if the encoder is unavailable or produced an invalid vector.
        if v is None or not rev:
            # Inform the caller why semantic lookup could not proceed.
            return {'hit':False,'reason':'encoder_unavailable_or_input_not_supported'}
        # Open a database transaction to query the nearest vector and record preview telemetry/findings.
        with store.engine.begin() as c:
            # Retrieve the highest-scoring authorized candidate answer for this embedding and revision.
            row=nearest(c,u,d,v,rev)
            # Return a miss if no candidate vector matched within scope.
            if not row:
                # Signal no candidate found.
                return {'hit':False}
            # Unpack the candidate answer ID, expiry timestamp, answer text, and cosine score.
            aid,expiry,answer,score=row
            # Reject non-finite scores or scores below the configured calibrated similarity cutoff.
            if not math.isfinite(score) or (cutoff is not None and score<cutoff):
                # Return a miss when the candidate fails the similarity threshold.
                return {'hit':False}
            # Re-verify the stored answer passes routing safety checks before surfacing it to the user.
            if not safe_routing_text(answer):
                # Suppress the candidate as a miss if its answer text is no longer safe to route.
                return {'hit':False}
            # Rank-only mode is a reviewed candidate, NOT automatic equivalence.
            # Record an audit event noting the previewed similarity score and whether a calibrated cutoff was active.
            add_event(c,u,kind='semantic_answer_preview',details={'similarity':score,'calibrated_threshold':cutoff is not None})
            # Create a manual semantic reuse finding linked to the session so the user/UI tracks that equivalence is unverified.
            finding=create_findings(c,u,[{'kind':'semantic_response_cache',
                'reason':'Nearest authorised saved answer was offered for review; equivalence is not verified.',
                'mode':'manual_semantic_reuse'}],d.session)[0]
            # Return the candidate answer payload with score clamped to `[-1.0, 1.0]` and the generated finding ID.
            return {'hit':True,'answer_id':aid,'expires':expiry,'answer':answer,'score':max(-1.,min(1.,score)),
                    'threshold_configured':cutoff is not None,'finding_id':finding['id']}

    # Why we need it: Re-validates authorization, expiry, encoder revision, and safety at the moment a user accepts a previewed semantic candidate.
    # What it does: Looks up the exact confirmed answer ID/expiry within the caller's authorized scope and returns the answer text if safe.
    @app.post('/api/hooks/semantic/accept')
    def confirm_answer(d:Confirm,u=Depends(device)):
        # Enforce that the authenticated user holds the `optimisation.use` permission.
        require(u,'optimisation.use')
        # Read the active semantic encoder revision to verify the accepted vector belongs to the current revision.
        rev=semantic_encoder.revision
        # Return a miss if no encoder revision is currently active.
        if not rev:
            # Refuse confirmation when encoder metadata is unavailable.
            return {'hit':False}
        # Open a database transaction to fetch and validate the confirmed answer row.
        with store.engine.begin() as c:
            # Build the authorized join and revision filter for this user and confirmation request.
            pair=linked(c,u,d,rev)
            # Return a miss if consent is missing or scope authorization fails.
            if pair is None:
                # Signal that the answer cannot be accessed under current authorization.
                return {'hit':False}
            # Unpack the joined selectable and filter clauses, and alias `store.answers` columns.
            joined,rules=pair
            a=store.answers.c
            # Query the exact answer text matching both the confirmed `answer_id` and `expires` timestamp.
            row=c.execute(select(a.answer).select_from(joined).where(rules,a.id==d.answer_id,a.expires==d.expires)).scalar_one_or_none()
            # Ensure the retrieved answer exists and still passes routing safety validation.
            if not safe_routing_text(row):
                # Return a miss if no row matched or the answer text failed safety validation.
                return {'hit':False}
            # Return the confirmed answer text to the caller.
            return {'hit':True,'answer':row}
