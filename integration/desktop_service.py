"""Launch a private SQLite server only for the installed, local Windows edition."""
import os
import re
import hashlib
import hmac
import sys
import subprocess
import time
import urllib.parse
from pathlib import Path
from client import HOME, request, validate_url

LOCAL = {"http://localhost:8000", "http://127.0.0.1:8000"}


def requested_action(args, default):
    if len(args) != 1 or not args[0].startswith("aireceipt://"):
        return "connect", default, None
    link = urllib.parse.urlsplit(args[0])
    if link.netloc not in ("connect", "disconnect") or link.path not in ("", "/") or link.fragment:
        raise ValueError("Invalid AI Receipt connection link")
    values = urllib.parse.parse_qs(link.query, strict_parsing=True)
    keys = {"server"} if link.netloc == "connect" else {"server", "device"}
    if set(values) != keys or any(len(v) != 1 for v in values.values()):
        raise ValueError("Invalid connection parameters")
    device = values.get("device", [None])[0]
    if device is not None and not re.fullmatch(r"[a-f0-9]{64}", device):
        raise ValueError("Invalid device identifier")
    return link.netloc, validate_url(values["server"][0]), device


def requested_server(args, default):
    return requested_action(args, default)[1]


def matches_device(cfg, url, device):
    # A browser link is only a local launch hint, never authorisation to log out.
    return bool(cfg.get("token") and cfg.get("url") == url and device and
                hmac.compare_digest(hashlib.sha256(cfg["token"].encode()).hexdigest(), device))


def ensure_local(url):
    backend = Path(__file__).resolve().parents[1] / "backend"
    if url not in LOCAL or backend != HOME / "Desktop" / "backend" or not (backend / "main.py").is_file():
        return
    def ready():
        try:
            health = request("/api/health", config={"url": url}, timeout=1)
            return health.get("status") == "ok" and "matching" in health
        except (OSError, ValueError):
            return False
    if ready():
        return
    data = HOME / "LocalData"
    data.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    for key in ("POSTGRES_PASSWORD", "REDIS_URL", "PYTHONPATH", "PROMPT_MATCH_MANAGED_KEY"):
        env.pop(key, None)
    env.update(DATABASE_URL="sqlite:///" + (data / "receipt.db").as_posix(),
               PROMPT_MATCH_KEY_FILE=str(data / "receipt.match-key"),
               REFERENCE_REFRESH="1", REFERENCE_CACHE=str(data / "fx.json"))
    with (data / "startup.log").open("a", encoding="utf-8") as log:
        process = subprocess.Popen([str(Path(sys.executable).with_name("python.exe")) if sys.platform == "win32" else sys.executable,
            "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8000",
            "--no-access-log", "--log-level", "warning"], cwd=backend, env=env,
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(80):
        if ready():
            return
        if process.poll() is not None:
            break
        time.sleep(.25)
    raise ValueError(f"Local server unavailable. Check {data / 'startup.log'}.")
