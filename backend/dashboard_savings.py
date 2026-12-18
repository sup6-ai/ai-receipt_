"""Dashboard reporting only; keep recommendation execution and billing separate."""
from sqlalchemy import case, func, select


def recommendation_totals(c, findings, conditions):
    potential = case((findings.c.kind != "repository_context", findings.c.comparison["potential_usd_saved"].as_float()))
    tokens = case((findings.c.kind != "repository_context", findings.c.comparison["potential_input_tokens_saved"].as_float()))
    review = func.coalesce(findings.c.comparison["review_id"].as_string(), findings.c.session, findings.c.id)
    accepted = findings.c.status.startswith("accepted_", autoescape=True)
    offered = findings.c.status == "offered"
    manual = findings.c.kind.in_(("semantic_candidate", "lexical_candidate", "lexical_similarity", "semantic_response_cache"))
    eligible = offered & ~manual
    # A comparable review contributes at most its highest positive alternative.
    # If already accepted, do not double count its pending alternatives.
    per_review = select(
        func.max(case((accepted, 1), else_=0)).label("accepted"),
        func.max(case((accepted, potential))).label("accepted_value"),
        func.max(case((accepted & (tokens > 0), tokens))).label("tokens"),
        func.sum(case((offered & potential.is_(None), 1), else_=0)).label("unknown"),
        func.max(case((eligible & (potential >= 0), potential), else_=None)).label("available_value"),
        func.max(case((eligible & (tokens > 0), tokens))).label("available_tokens"),
        func.max(case((eligible, 1), else_=0)).label("open_review"),
        func.max(case((eligible & potential.is_not(None), 1), else_=0)).label("priced_open"),
        func.max(case((offered & manual, 1), else_=0)).label("manual_review"),
    ).where(*conditions).group_by(findings.c.user_id, review).subquery()
    a, n, p, m, total, token_delta, unknown, open_tokens, open_count, manual_count, open_priced = c.execute(select(
        func.sum(per_review.c.accepted_value), func.count(per_review.c.accepted_value),
        func.sum(case((per_review.c.accepted == 0, per_review.c.available_value), else_=None)),
        func.count(case((per_review.c.accepted == 0, per_review.c.available_value), else_=None)),
        func.sum(per_review.c.accepted), func.sum(per_review.c.tokens), func.sum(per_review.c.unknown),
        func.sum(case((per_review.c.accepted == 0, per_review.c.available_tokens))),
        func.sum(case((per_review.c.accepted == 0, per_review.c.open_review), else_=0)),
        func.sum(per_review.c.manual_review),
        func.sum(case((per_review.c.accepted == 0, per_review.c.priced_open), else_=0)),
    ).select_from(per_review)).one()
    # Attribute the accepted monetary estimate to one alternative per review.
    # Use the same maximum as the summary, with a stable tie-breaker.
    benchmark = case((findings.c.comparison["estimate_quality"].as_string() == "reference_benchmark", 1), else_=0)
    ranked = select(findings.c.kind.label("kind"), potential.label("value"), benchmark.label("benchmark"),
        func.row_number().over(partition_by=(findings.c.user_id, review),
            order_by=(potential.desc(), benchmark.asc(), findings.c.id.asc())).label("rank")
    ).where(*conditions, accepted, potential.is_not(None)).subquery()
    breakdown = [dict(r) for r in c.execute(select(ranked.c.kind,
        func.sum(ranked.c.value).label("usd")).where(ranked.c.rank == 1)
        .group_by(ranked.c.kind)).mappings()]
    reference_count = c.execute(select(func.sum(ranked.c.benchmark)).where(ranked.c.rank == 1)).scalar() or 0
    return dict(reference_reviews=reference_count, breakdown=breakdown, accepted=a, accepted_reviews=n, available=p, available_reviews=m, unpriced_offers=unknown or 0, total_reviews=total or 0, input_tokens=token_delta,
                available_input_tokens=open_tokens, open_reviews=open_count or 0,
                manual_reviews=manual_count or 0, open_priced_reviews=open_priced or 0)
