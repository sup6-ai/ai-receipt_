"""Execution-backed optimisation estimates, separate from usage and invoices.

A device report is a client attestation, not an independently verified bill.
Native compression requires a completed transcript whose model-facing message
matches the approved rewrite. SDK reuse is a real client-side short circuit.
No inference event is fabricated for a blocked/reused request.
"""
import math
from typing import Literal
from fastapi import Depends, HTTPException
from pydantic import Field
from sqlalchemy import select, update, insert, func, and_
from sqlalchemy.exc import IntegrityError
from function import Strict, device
from store import engine, findings, optimisation_executions, ts
from rbac import require
from currency import convert, number


class ExecutionProof(Strict):
    finding_id: str = Field(min_length=36, max_length=36)
    evidence_id: str = Field(pattern=r'^[a-f0-9]{64}$')
    session: str = Field(pattern=r'^[a-f0-9]{64}$')
    basis: Literal['native_transformed_turn', 'sdk_reuse']


def confirm(d, u):
    require(u, 'optimisation.use')
    f, e = findings.c, optimisation_executions.c
    scope = and_(f.id == d.finding_id, f.org_id == u['org_id'], f.user_id == u['id'])
    with engine.begin() as c:
        row = c.execute(select(findings).where(scope).with_for_update()).mappings().first()
        if not row:
            raise HTTPException(404, 'Optimisation not found')
        existing = c.execute(select(optimisation_executions).where(e.finding_id == d.finding_id)).mappings().first()
        if existing:
            if existing['evidence_id'] != d.evidence_id or existing['basis'] != d.basis or row['session'] != d.session:
                raise HTTPException(409, 'Conflicting execution evidence')
            return {'id': d.finding_id, 'duplicate': True}
        comp = row.get('comparison') or {}
        saved = comp.get('potential_input_tokens_saved')
        if not isinstance(saved, (int, float)) or not math.isfinite(saved) or saved <= 0 or row['session'] != d.session:
            raise HTTPException(409, 'Missing or inconsistent optimisation measurement')
        if d.basis == 'native_transformed_turn':
            allowed = row['kind'] == 'prompt_compression' and row['status'] == 'accepted_transform_requested' and comp.get('platform') == 'copilot'
        else:
            allowed = row['kind'] == 'exact_response_cache' and row['mode'] == 'manual_local' and row['status'] == 'accepted_block_requested' and (comp.get('after') or {}).get('input') == 0
        if not allowed:
            raise HTTPException(409, 'Approval does not match execution evidence')
        now = ts()
        try:
            with c.begin_nested():
                c.execute(insert(optimisation_executions).values(
                    finding_id=d.finding_id, org_id=u['org_id'], user_id=u['id'],
                    dept=u['department'], team=u['team'], at=now,
                    evidence_id=d.evidence_id, basis=d.basis))
                changed = c.execute(update(findings).where(scope, f.status == row['status']).values(
                    status='accepted_executed',
                    comparison={**comp, 'execution_basis': d.basis},
                    reason=row['reason'] + (' Completed model-facing rewrite observed by the local integration.' if d.basis == 'native_transformed_turn' else ' SDK returned the authorised cached answer without invoking its provider.'))).rowcount
                if changed != 1:
                    raise HTTPException(409, 'Decision changed before execution confirmation')
        except IntegrityError:
            # A concurrent retry can win. Only the identical finding/evidence is idempotent.
            previous = c.execute(select(optimisation_executions).where(e.finding_id == d.finding_id)).mappings().first()
            if previous and previous['evidence_id'] == d.evidence_id and previous['basis'] == d.basis:
                return {'id': d.finding_id, 'duplicate': True}
            raise HTTPException(409, 'Execution evidence already used')
    return {'id': d.finding_id, 'duplicate': False}


def totals(c, filters):
    # Use the current comparison (late pricing recovery can improve an estimate).
    value = findings.c.comparison['potential_usd_saved'].as_float()
    reference = findings.c.comparison['estimate_quality'].as_string() == 'reference_benchmark'
    from sqlalchemy import case
    amount, priced, executions, references = c.execute(select(
        func.sum(value), func.count(value), func.count(),
        func.sum(case((reference & value.is_not(None), 1), else_=0))
    ).select_from(optimisation_executions.join(findings, and_(
        findings.c.id == optimisation_executions.c.finding_id,
        findings.c.org_id == optimisation_executions.c.org_id,
        findings.c.user_id == optimisation_executions.c.user_id)))
      .where(*filters, findings.c.status == 'accepted_executed')).one()
    return dict(usd=amount, priced=priced or 0, executions=executions or 0, reference_executions=references or 0)


def install(app):
    @app.post('/api/hooks/execution')
    def execution(d: ExecutionProof, u=Depends(device)):
        return confirm(d, u)
