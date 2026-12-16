# Module-level docstring establishing that savings aggregation is strictly read-only dashboard reporting, separate from recommendation execution and billing.
"""Dashboard reporting only; keep recommendation execution and billing separate."""
# Import SQLAlchemy expression helpers (`case`, `func`, `select`) to aggregate savings per review without double-counting.
from sqlalchemy import case, func, select


# Why we need it: A single prompt/session review may generate multiple alternative-model findings; summing raw rows would overstate accepted or available savings.
# What it does: Aggregates accepted savings, still-available (non-manual) offer savings, review counts, and unpriced offer counts across filtered `findings` rows.
def recommendation_totals(c, findings, conditions):
    # Extract the JSON `potential_usd_saved` field from `comparison` as a float expression for numeric aggregation.
    potential = findings.c.comparison["potential_usd_saved"].as_float()
    # Group findings belonging to the same logical review by preferring `review_id`, falling back to `session`, and finally `id`.
    review = func.coalesce(findings.c.comparison["review_id"].as_string(), findings.c.session, findings.c.id)
    # Match findings whose status starts with `"accepted_"` (escaping LIKE wildcards like `_` via `autoescape=True`).
    accepted = findings.c.status.startswith("accepted_", autoescape=True)
    # Match findings currently in the `"offered"` state awaiting user action.
    offered = findings.c.status == "offered"
    # Identify manual/cache-candidate finding kinds that should not be counted as automatic actionable `available` savings offers.
    manual = findings.c.kind.in_(("semantic_candidate", "lexical_candidate", "lexical_similarity", "semantic_response_cache"))
    # A comparable review contributes at most its highest positive alternative.
    # If already accepted, do not double count its pending alternatives.
    # Build a per-`(user_id, review)` subquery picking at most one best positive value per review for accepted vs. offered findings.
    per_review = select(
        # Flag (`1` or `0`) whether any finding in this review group has already been accepted.
        func.max(case((accepted, 1), else_=0)).label("accepted"),
        # Take the maximum non-negative accepted USD savings within this review group (NULL if none).
        func.max(case((accepted & (potential >= 0), potential), else_=None)).label("accepted_value"),
        # Take the maximum non-negative non-manual offered USD savings within this review group (NULL if none).
        func.max(case((offered & ~manual & (potential >= 0), potential), else_=None)).label("available_value"),
    # Apply caller-provided scope filters (`conditions`) and collapse rows to one row per `(user_id, review)`.
    ).where(*conditions).group_by(findings.c.user_id, review).subquery()
    # Sum and count accepted reviews alongside unaccepted reviews (`accepted == 0`) that still have available savings.
    a, n, p, m = c.execute(select(
        # Total USD saved across accepted reviews and count of accepted reviews with a value.
        func.sum(per_review.c.accepted_value), func.count(per_review.c.accepted_value),
        # Total USD available only on reviews not yet accepted (`accepted == 0`), avoiding double-counting.
        func.sum(case((per_review.c.accepted == 0, per_review.c.available_value), else_=None)),
        # Count of unaccepted reviews that have a priced available alternative.
        func.count(case((per_review.c.accepted == 0, per_review.c.available_value), else_=None)),
    # Execute the aggregation query against the per-review subquery and fetch the single summary row.
    ).select_from(per_review)).one()
    # Count individual `"offered"` findings matching `conditions` whose `potential_usd_saved` is NULL (unpriced).
    unknown = c.execute(select(func.count()).select_from(findings).where(*conditions, offered, potential.is_(None))).scalar_one()
    # Return the dashboard savings summary dictionary with accepted, available, and unpriced metrics.
    return dict(accepted=a, accepted_reviews=n, available=p, available_reviews=m, unpriced_offers=unknown)
