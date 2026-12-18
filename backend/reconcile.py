"""Offline operator import for independently reviewed billing comparisons."""

import argparse, csv, hashlib
from decimal import Decimal
from sqlalchemy import select, insert, update
from store import engine, events, reconciled, ts
from execution import receipt_id


def reconcile(rows, org, reviewer):
    if not reviewer.strip() or len(reviewer) > 120:
        raise ValueError("Reviewer required")
    count = 0
    with engine.begin() as c:
        for r in rows:
            eid = receipt_id(org, r["platform"], r["request_id"])
            event = (
                c.execute(
                    select(events)
                    .where(events.c.id == eid, events.c.org_id == org)
                    .with_for_update()
                )
                .mappings()
                .one()
            )
            details = event["details"]
            if (
                not details.get("finding")
                or event["model"] != r["model"]
                or details.get("baseline_model") != r["baseline_model"]
            ):
                raise ValueError(
                    "The reviewed comparison must match an executed optimisation"
                )
            if (
                not r["evidence_ref"].strip()
                or r["currency"] != "USD"
                or r["reviewed"] != "yes"
            ):
                raise ValueError(
                    "Require reviewed USD evidence with a unique reference"
                )
            amounts = [Decimal(r[k]) for k in ("baseline_usd", "charged_usd")]
            if any(
                not x.is_finite() or x < 0 or x >= 10**18 or x.as_tuple().exponent < -12
                for x in amounts
            ):
                raise ValueError(
                    "Amounts must be nonnegative with at most 12 decimal places"
                )
            metrics = dict(details)
            if r.get("baseline_tokens"):
                total = int(r["baseline_tokens"])
                if not 0 <= total <= 10**12 or None in (
                    event["input_tokens"],
                    event["output_tokens"],
                ):
                    raise ValueError("Check token evidence")
                metrics["reviewed_token_delta"] = (
                    total - event["input_tokens"] - event["output_tokens"]
                )
            if r.get("baseline_co2_g") or r.get("actual_co2_g"):
                pair = [Decimal(r[k]) for k in ("baseline_co2_g", "actual_co2_g")]
                if any(not x.is_finite() or not 0 <= x <= 10**12 for x in pair):
                    raise ValueError("Check carbon evidence")
                metrics["reviewed_carbon_delta_g"] = float(pair[0] - pair[1])
            c.execute(update(events).where(events.c.id == eid).values(details=metrics))
            c.execute(
                insert(reconciled).values(
                    event_id=eid,
                    evidence=hashlib.sha256(
                        r["evidence_ref"].strip().encode()
                    ).hexdigest(),
                    reviewer=reviewer,
                    reviewed_at=ts(),
                    baseline_usd=format(amounts[0], "f"),
                    charged_usd=format(amounts[1], "f"),
                )
            )
            count += 1
    return count


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("csv_file")
    p.add_argument("--org", required=True)
    p.add_argument("--reviewer", required=True)
    args = p.parse_args()
    with open(args.csv_file, encoding="utf-8-sig", newline="") as f:
        print(
            "Reviewed comparisons imported",
            reconcile(csv.DictReader(f), args.org, args.reviewer),
        )
