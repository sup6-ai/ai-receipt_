# Module-level docstring stating that retention cleanup expires transient metadata and credentials while keeping accounting receipts intact.
"""Expire metadata and credentials, not accounting receipts."""
# Import standard-library logging to record retention job failures without crashing the background worker thread.
import logging
# Import SQLAlchemy's `delete` statement builder for executing typed row-expiration queries.
from sqlalchemy import delete
# Import the database engine, timestamp/retention helpers, and ephemeral table definitions from `store`.
from store import engine,ts,match_history_seconds,prompts,sessions,invites,enrolments,connections,desktop_requests,answers
# Create a module-scoped logger for reporting background retention errors.
log=logging.getLogger(__name__)
# Why we need it: Ephemeral prompts, auth sessions, invites, and connection/request tokens must be periodically purged to honor retention limits and limit exposure.
# What it does: Deletes expired rows from `prompts` (by match-history age) and six expiring credential/state tables inside a single database transaction.
def purge():
    # Capture the current epoch timestamp once so every table deletion uses a consistent cutoff.
    now=ts()
    # Open an atomic database transaction so all retention deletes commit together or roll back on error.
    with engine.begin() as c:
        # Delete cached prompt entries older than the configured match-history retention window.
        c.execute(delete(prompts).where(prompts.c.at<now-match_history_seconds()))
        # Iterate through every transient state and credential table that tracks an explicit `expires` timestamp.
        for table in (sessions,invites,enrolments,connections,desktop_requests,answers):
            # Delete all rows in the current table whose expiration timestamp is strictly earlier than `now`.
            c.execute(delete(table).where(table.c.expires<now))
# Why we need it: Retention cleanup must run continuously in the background while shutting down promptly when the application signals `stop`.
# What it does: Repeatedly runs `purge()`, logs any exception type on failure without exiting, and waits up to 3600 seconds between runs.
def worker(stop):
    # Loop until the threading/shutdown `Event` `stop` is set.
    while not stop.is_set():
        # Guard each retention pass so transient database errors do not kill the background worker.
        try:
            # Execute the database retention cleanup pass.
            purge()
        # Catch unexpected failures and log only the exception class name to avoid leaking sensitive details.
        except Exception as exc:
            # Emit a warning with the exception type name before sleeping until the next cycle.
            log.warning('Retention job failed (%s)',type(exc).__name__)
        # Sleep for 1 hour (3600 seconds) or wake immediately if `stop` is signaled.
        stop.wait(3600)
