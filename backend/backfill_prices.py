# Module-level docstring summarizing the batch backfill utility that populates missing cost and optional carbon metrics without overwriting existing values.
"""Recover eligible missing values only. Bounded transactions; never overwrite priced receipts."""
# Import argparse to parse command-line flags (specifically `--carbon`) when running this script directly.
import argparse
# Import SQLAlchemy query builders (`select`, `update`, `or_`) to query and update inference event rows safely.
from sqlalchemy import select,update,or_
# Import the database `engine` and `events` table definition from `store` to read and update persisted receipt records.
from store import engine,events
# Import `estimate_usage_cost` from `price` to compute USD cost estimates from stored token/model details.
from price import estimate_usage_cost
# Import `proxy` and `BASIS` from `environment` to estimate energy/carbon footprints and record the methodology tag.
from environment import proxy,BASIS

# Why we need it: Backfilling the entire events table in one transaction would lock rows too long and exhaust memory; bounded batches keep updates safe and resumable.
# What it does: Processes up to `limit` inference rows after `last`, filling missing USD cost (and optionally carbon/energy) without overwriting existing values, returning `(next_cursor, updated_count)`.
def backfill_batch(last='',limit=500,include_carbon=False):
    # Initialize the counter of rows actually updated in this batch.
    n=0
    # Open a transactional database connection so all updates in this batch commit atomically or roll back together.
    with engine.begin() as c:
        # Start the filter condition with rows missing an `estimated_usd` cost.
        condition=events.c.estimated_usd.is_(None)
        # If carbon backfilling is requested, broaden the filter to also include rows missing `co2_g`.
        if include_carbon:
            condition=or_(condition,events.c.co2_g.is_(None))
        # Query up to `limit` inference events strictly after cursor `last`, ordered by `id` for deterministic keyset pagination.
        rows=c.execute(select(events).where(events.c.kind=='inference',condition,events.c.id>last).order_by(events.c.id).limit(limit)).mappings().all()
        # Iterate over each fetched event mapping to compute eligible missing fields.
        for row in rows:
            # Advance the keyset pagination cursor to the current row's primary ID.
            last=row['id']
            # Initialize a dict of column updates for this row.
            values={}
            # Copy the row's JSON `details` dict (defaulting to empty dict if None) so metadata updates don't mutate the read mapping.
            details=dict(row['details'] or {})
            # Estimate USD cost only when `estimated_usd` is currently None and `estimate_usage_cost` returns a valid price without fetching external rates.
            if row['estimated_usd'] is None and (p:=estimate_usage_cost(dict(row)|{'details':details},refresh_missing=False)) is not None:
                # Stage the computed USD estimate for update.
                values['estimated_usd']=p
            # Check whether carbon backfilling is enabled and `co2_g` is currently missing on this row.
            if include_carbon and row['co2_g'] is None:
                # Compute proxy energy (kWh) and emissions (`g` in kg CO2e, scaled below) for the event row.
                e,g=proxy(row)
                # Only update environmental columns when the proxy yields a valid emission estimate.
                if g is not None:
                    # Record energy in kWh and convert CO2e from kg to grams (`g * 1000`).
                    values.update(energy_kwh=e,co2_g=g*1000)
                    # Tag the row's `details` with the environmental estimation basis version/label.
                    details['environment_basis']=BASIS
            # Execute a guarded UPDATE only if at least one missing column was successfully computed.
            if values:
                # Build an UPDATE statement targeting this specific event row by ID.
                stmt=update(events).where(events.c.id==last)
                # Add a compare-and-set guard so concurrent writers that already priced `estimated_usd` are never overwritten.
                if 'estimated_usd' in values:
                    stmt=stmt.where(events.c.estimated_usd.is_(None))
                # Apply the staged column values and updated `details` JSON, accumulating the affected row count.
                n+=c.execute(stmt.values(**values,details=details)).rowcount
    # Return `last` to continue pagination if the batch was full (`len(rows) == limit`), or `''` when exhausted, alongside the update count `n`.
    return (last if len(rows)==limit else ''),n

# Why we need it: Operators need a single entry point to run bounded backfill batches sequentially across the entire `events` table.
# What it does: Repeatedly calls `backfill_batch` until no cursor remains and prints the total number of updated receipts.
def backfill(include_carbon=False):
    # Start keyset pagination before the first event ID.
    last=''
    # Track total rows updated across all batches.
    n=0
    # Loop batch-by-batch until `backfill_batch` signals completion by returning an empty cursor.
    while True:
        # Process the next batch of up to 500 rows and add its updated count to `n`.
        last,count=backfill_batch(last,include_carbon=include_carbon)
        n+=count
        # Exit the loop once the final partial/empty batch has been processed.
        if not last:
            break
    # Report the total number of updated receipts to stdout while noting unpriceable rows were left untouched.
    print(f'Updated {n} receipts; missing/unknown values without valid data preserved.')
# Execute the CLI entry point only when this module is run directly as a script.
if __name__=='__main__':
    # Create an argument parser for CLI flags.
    p=argparse.ArgumentParser()
    # Add `--carbon` flag to optionally backfill missing energy and CO2e estimates alongside USD costs.
    p.add_argument('--carbon',action='store_true')
    # Parse CLI arguments and run the full backfill loop.
    backfill(p.parse_args().carbon)
