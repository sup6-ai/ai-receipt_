"""Start the local web server and open the user's browser on Windows."""
import os
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.request import urlopen
import json

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
URL = "http://127.0.0.1:8000"
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def ready():
    try:
        with urlopen(URL + "/api/health", timeout=1) as response:
            data = json.load(response)
            return isinstance(data, dict) and data.get("status") == "ok" and "matching" in data
    except (OSError, ValueError):
        return False


def start():
    if ready():
        return
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", 8000)) == 0:
            raise RuntimeError("Port 8000 is in use. Close the other local server and try again.")
    env = BACKEND / ".venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    requirements = BACKEND / "requirements-local.txt"
    stamp = env / "installed-requirements.txt"
    with (BACKEND / "website.log").open("a", encoding="utf-8") as log:
        def run(args):
            subprocess.run(args, check=True, cwd=BACKEND, creationflags=FLAGS,
                           stdout=log, stderr=log, stdin=subprocess.DEVNULL)
        if not python.exists():
            launcher = ["py", "-3.12"] if os.name == "nt" else [sys.executable]
            run([*launcher, "-m", "venv", str(env)])
        if not stamp.exists() or stamp.read_bytes() != requirements.read_bytes():
            run([str(python), "-m", "pip", "install", "-r", str(requirements)])
            stamp.write_bytes(requirements.read_bytes())
        settings = os.environ.copy()
        for key in ("POSTGRES_PASSWORD", "REDIS_URL", "PYTHONPATH", "PROMPT_MATCH_MANAGED_KEY"):
            settings.pop(key, None)
        settings.update(DATABASE_URL="sqlite:///./receipt.db", PROMPT_MATCH_KEY_FILE=str(BACKEND/"receipt.match-key"),
                        REFERENCE_REFRESH="1", REFERENCE_CACHE=str(BACKEND/"reference"/"fx.json"))
        process = subprocess.Popen([str(python), "-m", "uvicorn", "main:app", "--host", "127.0.0.1",
                                    "--port", "8000", "--no-access-log"], cwd=BACKEND, env=settings,
                                   stdout=log, stderr=log, stdin=subprocess.DEVNULL, creationflags=FLAGS)
        for _ in range(120):
            if ready():
                return
            if process.poll() is not None:
                break
            time.sleep(.25)
        raise RuntimeError("The website could not start.")


if __name__ == "__main__":
    try:
        start()
        webbrowser.open(URL)
    except Exception as exc:
        from tkinter import messagebox
        messagebox.showerror("AI Receipt", f"{exc}\nCheck Python 3.12, your internet connection and {BACKEND / 'website.log'}.")
