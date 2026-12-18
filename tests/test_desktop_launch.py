import io
from pathlib import Path
import sys
import zipfile
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / 'integration'), str(root / 'backend')]
import desktop_service
from main import app


def test_link_proposes_a_server_without_pairing():
    assert desktop_service.requested_server([], "default") == "default"
    assert desktop_service.requested_server(
        ["aireceipt://connect?server=https%3A%2F%2Fexample.org"], "") == "https://example.org"
    for value in ["http://example.org", "https://example.org/path", "https://user@example.org",
                  "https://example.org&token=extra", "https://a&server=https://b"]:
        with pytest.raises(ValueError):
            desktop_service.requested_server(["aireceipt://connect?server=" + value], "")


def test_hosted_setup_never_starts_local_server():
    with patch("desktop_service.subprocess.Popen") as start:
        desktop_service.ensure_local("https://example.org")
        start.assert_not_called()


def test_desktop_client_download():
    with TestClient(app) as client:
        response = client.get('/api/desktop/setup.zip')
        assert response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            assert archive.testzip() is None
            assert archive.read("Install-AI-Receipt.vbs") and archive.read("install_desktop.py")
            for file in ("integration/desktop_service.py",
                         "integration/desktop_setup.py", "integration/hook.py"):
                assert archive.read(file) == (root / file).read_bytes()
            assert "requirements-local.txt" in archive.namelist()
            assert not any(name.startswith("backend/") or name.endswith((".env", ".db", "device.json"))
                           for name in archive.namelist())


def test_codex_only_can_enable_review_without_vscode():
    import desktop_config
    cfg = {"user": {"id": "account"}}
    with patch.object(desktop_config, "request", return_value={"session_kind": "device", "id": "account"}), \
         patch.object(desktop_config, "save"), patch.object(desktop_config, "start_helper"), \
         patch.object(desktop_config, "configure_advice", return_value=None):
        desktop_config.configure(cfg, ["codex"], "", "observe", True, True, False, ["codex"], False)
    assert cfg["private_reuse_enabled"] and cfg["repo_index"]
    assert not cfg["auto_cache"] and not cfg["auto_share_answers"]
