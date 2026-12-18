"""Dashboard reporting only; keep recommendation execution and billing separate."""
from sqlalchemy import case, func, select


def recommendation_totals(c, findings, conditions):
    potential = findings.c.comparison["potential_usd_saved"].as_float()
    review = func.coalesce(findings.c.comparison["review_id"].as_string(), findings.c.session, findings.c.id)
    accepted = findings.c.status.startswith("accepted_", autoescape=True)
    offered = findings.c.status == "offered"
    manual = findings.c.kind.in_(("semantic_candidate", "lexical_candidate", "lexical_similarity", "semantic_response_cache"))
    # A comparable review contributes at most its highest positive alternative.
    # If already accepted, do not double count its pending alternatives.
    per_review = select(
        func.max(case((accepted, 1), else_=0)).label("accepted"),
        func.max(case((accepted & (potential >= 0), potential), else_=None)).label("accepted_value"),
        func.max(case((offered & ~manual & (potential >= 0), potential), else_=None)).label("available_value"),
    ).where(*conditions).group_by(findings.c.user_id, review).subquery()
    a, n, p, m = c.execute(select(
        func.sum(per_review.c.accepted_value), func.count(per_review.c.accepted_value),
        func.sum(case((per_review.c.accepted == 0, per_review.c.available_value), else_=None)),
        func.count(case((per_review.c.accepted == 0, per_review.c.available_value), else_=None)),
    ).select_from(per_review)).one()
    unknown = c.execute(select(func.count()).select_from(findings).where(*conditions, offered, potential.is_(None))).scalar_one()
    return dict(accepted=a, accepted_reviews=n, available=p, available_reviews=m, unpriced_offers=unknown)
