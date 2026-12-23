"""Tests for AlwaysFlow Python Starlette/WebSocket server."""

from __future__ import annotations

from starlette.testclient import TestClient

from alwaysflow.ui_server import AlwaysFlowBackend, create_app
from alwaysflow.config import Config


def test_alwaysflow_server_endpoints(tmp_path):
    cfg = Config(
        provider="openrouter:google/gemma-4-31b-it:free",
        decider="local",
        runs_dir=str(tmp_path / "runs"),
        data_dir=str(tmp_path / "data"),
    )
    backend = AlwaysFlowBackend(cfg, token_saver=True)
    app = create_app(backend)
    with TestClient(app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["app"] == "AlwaysFlow"

        st = client.get("/api/state").json()
        assert st["provider"] == "openrouter:google/gemma-4-31b-it:free"
        assert st["model_info"]["is_free"] is True
        assert st["token_saver"] is True

        r_rect = client.post("/api/ui-rect", json={"rect": [100, 200, 660, 280], "hwnd": 12345})
        assert r_rect.status_code == 200
        assert backend._ui_rect == (100, 200, 660, 280)

        r_dash = client.get("/api/dashboard")
        assert r_dash.status_code == 200
        assert len(r_dash.json()["models"]) >= 5

        with client.websocket_connect("/ws") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "state"
            assert msg["state"]["app"] == "AlwaysFlow"


def test_alwaysflow_auto_free_toggle(tmp_path, monkeypatch):
    monkeypatch.setattr("alwaysflow.token_opt.prefs_path", lambda: tmp_path / "prefs.json")
    cfg = Config(
        provider="openrouter:anthropic/claude-haiku-5.5",
        decider="local",
        runs_dir=str(tmp_path / "runs"),
        data_dir=str(tmp_path / "data"),
    )
    backend = AlwaysFlowBackend(cfg, token_saver=True, auto_free=False)
    app = create_app(backend)
    with TestClient(app) as client:
        st_on = client.post("/api/config", json={"auto_free": True}).json()
        assert st_on["auto_free"] is True
        assert st_on["model_info"]["is_free"] is True
        assert ":free" in st_on["provider"]

        st_off = client.post("/api/config", json={"auto_free": False}).json()
        assert st_off["auto_free"] is False
        assert st_off["provider"] == "openrouter:anthropic/claude-haiku-5.5"

        bad_key = client.post("/api/key", json={"vendor": "unknown", "key": "abc"}).json()
        assert bad_key["ok"] is False

        assert st_off["onboarded"] is False
        st_done = client.post("/api/config", json={"onboarded": True}).json()
        assert st_done["onboarded"] is True
