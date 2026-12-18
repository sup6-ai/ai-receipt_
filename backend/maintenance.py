"""Expire metadata and credentials, not accounting receipts."""
import logging
from sqlalchemy import delete
from store import engine,ts,match_history_seconds,prompts,sessions,invites,enrolments,connections,desktop_requests,answers
log=logging.getLogger(__name__)
def purge():
    now=ts()
    with engine.begin() as c:
        c.execute(delete(prompts).where(prompts.c.at<now-match_history_seconds()))
        for table in (sessions,invites,enrolments,connections,desktop_requests,answers):c.execute(delete(table).where(table.c.expires<now))
def worker(stop):
    while not stop.is_set():
        try:purge()
        except Exception as exc:log.warning('Retention job failed (%s)',type(exc).__name__)
        stop.wait(3600)
