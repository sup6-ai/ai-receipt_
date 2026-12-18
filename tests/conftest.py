"""Isolate database imports during pytest collection, before any test imports store."""
import os
import tempfile
from pathlib import Path

_database = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(_database.name) / "suite.db")
os.environ["PROMPT_MATCH_KEY_FILE"] = str(Path(_database.name) / "suite.key")
for name in ("POSTGRES_PASSWORD", "REDIS_URL", "REFERENCE_REFRESH"):
    os.environ.pop(name, None)
