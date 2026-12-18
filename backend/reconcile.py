# Module for offline operator import of independently reviewed billing comparisons against recorded optimisation events.
"""Offline operator import for independently reviewed billing comparisons."""

# Import standard-library modules: argparse for CLI flags, csv for reading comparison exports, and hashlib for hashing evidence references.
import argparse, csv, hashlib
# Import Decimal for exact financial and carbon arithmetic without binary floating-point rounding errors.
from decimal import Decimal
# Import SQLAlchemy query builders for locked row selection, event detail updates, and reconciliation inserts.
from sqlalchemy import select, insert, update
# Import the database engine, target table definitions (events, reconciled), and UTC timestamp helper.
from store import engine, events, reconciled, ts
# Import receipt_id to deterministically reconstruct an event's primary key from org, platform, and request_id.
from execution import receipt_id


# Why we need it: Offline billing and sustainability audits must be atomically matched, validated, and persisted against recorded optimisation events without trusting unreviewed or mismatched rows.
# What it does: Validates reviewer metadata and each CSV comparison row, updates the matching event's details with reviewed token/carbon deltas, inserts a hashed reconciliation record, and returns the imported row count.
def reconcile(rows, org, reviewer):
    # Reject blank reviewer names or values exceeding the 120-character database column limit before starting a transaction.
    if not reviewer.strip() or len(reviewer) > 120:
        # Raise immediately so no database work is attempted with an invalid reviewer.
        raise ValueError("Reviewer required")
    # Track how many reviewed comparison rows are successfully imported in this batch.
    count = 0
    # Run the entire batch inside a single database transaction so any validation or lookup failure rolls back all changes.
    with engine.begin() as c:
        # Process each comparison row from the input iterable one by one.
        for r in rows:
            # Derive the deterministic event primary key matching the original recorded execution receipt.
            eid = receipt_id(org, r["platform"], r["request_id"])
            # Fetch and row-lock (`FOR UPDATE`) the target event scoped to `org` to prevent concurrent reconciliation races.
            event = (
                c.execute(
                    select(events)
                    .where(events.c.id == eid, events.c.org_id == org)
                    .with_for_update()
                )
                .mappings()
                .one()
            )
            # Read the existing JSON details dictionary attached to the event row.
            details = event["details"]
            # Ensure the event actually has an optimisation finding and both executed and baseline models match the CSV row.
            if (
                not details.get("finding")
                or event["model"] != r["model"]
                or details.get("baseline_model") != r["baseline_model"]
            ):
                # Abort the import if the comparison does not correspond to the recorded optimisation.
                raise ValueError(
                    "The reviewed comparison must match an executed optimisation"
                )
            # Require a non-empty evidence reference, exact USD currency, and explicit "yes" review sign-off.
            if (
                not r["evidence_ref"].strip()
                or r["currency"] != "USD"
                or r["reviewed"] != "yes"
            ):
                # Abort if any row lacks signed-off USD evidence.
                raise ValueError(
                    "Require reviewed USD evidence with a unique reference"
                )
            # Parse both baseline and charged USD figures as exact Decimal values to check range and precision safely.
            amounts = [Decimal(r[k]) for k in ("baseline_usd", "charged_usd")]
            # Reject non-finite values (NaN/Inf), negative amounts, amounts >= 10^18, or precision finer than 12 decimal places.
            if any(
                not x.is_finite() or x < 0 or x >= 10**18 or x.as_tuple().exponent < -12
                for x in amounts
            ):
                # Fail the batch if either dollar amount violates bounds or scale rules.
                raise ValueError(
                    "Amounts must be nonnegative with at most 12 decimal places"
                )
            # Shallow-copy the event details dict so we can safely add reviewed delta metrics before writing back.
            metrics = dict(details)
            # If the row supplies a baseline token count, validate it and record the reviewed token savings delta.
            if r.get("baseline_tokens"):
                # Parse the baseline token count as an integer.
                total = int(r["baseline_tokens"])
                # Verify the baseline token count is within [0, 10^12] and the event recorded both input and output token counts.
                if not 0 <= total <= 10**12 or None in (
                    event["input_tokens"],
                    event["output_tokens"],
                ):
                    # Abort if token evidence is out of bounds or the event is missing recorded token counts.
                    raise ValueError("Check token evidence")
                # Store reviewed token delta as baseline tokens minus actual input and output tokens.
                metrics["reviewed_token_delta"] = (
                    total - event["input_tokens"] - event["output_tokens"]
                )
            # If either baseline or actual CO2 grams is supplied, validate both and record the reviewed carbon delta.
            if r.get("baseline_co2_g") or r.get("actual_co2_g"):
                # Parse both baseline and actual CO2 gram values as exact Decimals.
                pair = [Decimal(r[k]) for k in ("baseline_co2_g", "actual_co2_g")]
                # Reject non-finite or out-of-range carbon figures outside [0, 10^12] grams.
                if any(not x.is_finite() or not 0 <= x <= 10**12 for x in pair):
                    # Abort if either carbon figure fails sanity bounds.
                    raise ValueError("Check carbon evidence")
                # Record the reviewed carbon delta (baseline minus actual) as a JSON-compatible float in grams.
                metrics["reviewed_carbon_delta_g"] = float(pair[0] - pair[1])
            # Persist the updated details JSON object back to the locked event row.
            c.execute(update(events).where(events.c.id == eid).values(details=metrics))
            # Insert the immutable reconciliation audit row with a SHA-256 hash of the trimmed evidence reference.
            c.execute(
                insert(reconciled).values(
                    # Link the reconciliation record to the event primary key.
                    event_id=eid,
                    # Hash the trimmed evidence reference with SHA-256 for unique tracking without storing raw reference strings.
                    evidence=hashlib.sha256(
                        r["evidence_ref"].strip().encode()
                    ).hexdigest(),
                    # Record the human reviewer identifier supplied for this batch.
                    reviewer=reviewer,
                    # Stamp the current UTC epoch timestamp from the store helper.
                    reviewed_at=ts(),
                    # Format baseline USD as a fixed-point decimal string (no scientific notation).
                    baseline_usd=format(amounts[0], "f"),
                    # Format charged USD as a fixed-point decimal string (no scientific notation).
                    charged_usd=format(amounts[1], "f"),
                )
            )
            # Increment the count of successfully reconciled rows.
            count += 1
    # Return the total number of imported comparison rows after commit.
    return count


# Run as an offline CLI utility when invoked directly.
if __name__ == "__main__":
    # Create an argument parser using the module docstring as its CLI description.
    p = argparse.ArgumentParser(description=__doc__)
    # Register the positional path to the input CSV file.
    p.add_argument("csv_file")
    # Register the required organisation ID flag scoping the event lookup.
    p.add_argument("--org", required=True)
    # Register the required reviewer identifier flag recorded on every imported row.
    p.add_argument("--reviewer", required=True)
    # Parse command-line arguments from sys.argv.
    args = p.parse_args()
    # Open the CSV file using utf-8-sig to strip any BOM and newline="" as required by Python's csv module.
    with open(args.csv_file, encoding="utf-8-sig", newline="") as f:
        # Stream rows through csv.DictReader into reconcile and print the count of imported comparisons.
        print(
            "Reviewed comparisons imported",
            reconcile(csv.DictReader(f), args.org, args.reviewer),
        )
