"""Tests for WebSocket realtime hub, WorkspaceManager pub/sub, and NoCacheStaticFiles."""

import asyncio
from urllib.parse import quote

from fastapi.testclient import TestClient

from dthienha import runtime
from dthienha.auth import SessionInfo
from dthienha.web.app import WebSocketHub, create_app


def _recv_event(ws, expected_event: str, *, max_frames: int = 20) -> dict:
    for _ in range(max_frames):
        msg = ws.receive_json()
        if msg.get("event") == expected_event:
            return msg
    raise AssertionError(f"Did not receive event '{expected_event}' within {max_frames} frames")


def test_static_no_cache_and_ws_pill_in_index(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)

    idx = client.get("/")
    assert idx.status_code == 200
    assert "ws-realtime-pill" in idx.text
    assert "no-cache" in idx.headers.get("cache-control", "")

    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert js.headers.get("cache-control") == "no-cache, no-store, must-revalidate"
    assert js.headers.get("pragma") == "no-cache"
    assert js.headers.get("expires") == "0"


def test_ws_connect_snapshot_and_ping_pong(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["event"] == "connected"
            assert hello["accounts"] == []

            ws.send_text("ping")
            assert ws.receive_text() == "pong"


def test_ws_broadcasts_accounts_logs_profile_status_and_browser_login(tmp_path, monkeypatch):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    manager = app.state.manager

    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, cookie, **_kw: SessionInfo(user_id="u1", login="quilia", play=True)
        if "sid=ws123" in cookie
        else None,
    )
    monkeypatch.setattr(
        runtime,
        "get_current_session_expiry_ms",
        lambda _s, **_kw: None,
    )

    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["event"] == "connected"

            # 1. Create account -> accounts_changed
            res = client.post("/api/accounts", json={"username": "quilia", "server_id": "S1"})
            assert res.status_code == 200
            key = res.json()["account"]["key"]
            enc = quote(key, safe="")

            ev_acc = _recv_event(ws, "accounts_changed")
            assert ev_acc["account_key"] == key
            assert len(ev_acc["payload"]["accounts"]) == 1

            # 2. Log append -> log
            sess = manager.get_session(key)
            assert sess is not None
            sess._append_log("thaophat", "hello realtime")

            ev_log = _recv_event(ws, "log")
            assert ev_log["account_key"] == key
            assert ev_log["payload"]["channel"] == "thaophat"
            assert ev_log["payload"]["message"] == "hello realtime"
            assert ev_log["payload"]["seq"] >= 1

            # 3. Clear logs -> logs_cleared
            clr = client.post(f"/api/accounts/{enc}/logs/clear", json={"channel": "thaophat"})
            assert clr.status_code == 200
            ev_clr = _recv_event(ws, "logs_cleared")
            assert ev_clr["account_key"] == key
            assert ev_clr["payload"]["channel"] == "thaophat"

            # 4. Update profile -> profile_updated
            prof = client.get(f"/api/accounts/{enc}/profile").json()["profile"]
            prof["thao_phat"]["min_morale"] = 75
            upd = client.put(f"/api/accounts/{enc}/profile", json=prof)
            assert upd.status_code == 200
            ev_prof = _recv_event(ws, "profile_updated")
            assert ev_prof["account_key"] == key
            assert ev_prof["payload"]["thao_phat"]["min_morale"] == 75

            # 5. Login & logout -> status_changed
            sess.login(cookie="sid=ws123")
            ev_login = _recv_event(ws, "status_changed")
            assert ev_login["account_key"] == key
            assert ev_login["payload"]["logged_in"] is True

            out = client.post(f"/api/accounts/{enc}/logout")
            assert out.status_code == 200
            ev_logout = _recv_event(ws, "status_changed")
            assert ev_logout["account_key"] == key
            assert ev_logout["payload"]["logged_in"] is False

            # 6. Browser login broadcast helper check
            manager._broadcast(key, "browser_login_updated", {"job_id": "job1", "state": "running", "message": "Đang mở..."})
            ev_bl = _recv_event(ws, "browser_login_updated")
            assert ev_bl["account_key"] == key
            assert ev_bl["payload"]["job_id"] == "job1"

            # 7. Delete account -> accounts_changed empty
            dl = client.delete(f"/api/accounts/{enc}")
            assert dl.status_code == 200
            ev_del = _recv_event(ws, "accounts_changed")
            assert ev_del["payload"]["accounts"] == []


def test_workspace_manager_subscribe_unsubscribe_and_hub_dead_client(tmp_path):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    received: list[tuple[str, str, dict]] = []

    def bad_listener(_k, _e, _p):
        raise RuntimeError("boom")

    def good_listener(k, e, p):
        received.append((k, e, p))

    mgr.subscribe(bad_listener)
    mgr.subscribe(good_listener)
    mgr.subscribe(good_listener)  # duplicate ignored

    mgr._broadcast("acc @ S1", "ping_ev", {"n": 1})
    assert received == [("acc @ S1", "ping_ev", {"n": 1})]

    mgr.unsubscribe(good_listener)
    mgr._broadcast("acc @ S1", "ping_ev", {"n": 2})
    assert len(received) == 1

    # Verify dead WebSocket clients are pruned safely
    class _DeadWS:
        async def send_json(self, _msg):
            raise RuntimeError("closed")

    class _AliveWS:
        def __init__(self):
            self.messages = []

        async def send_json(self, msg):
            self.messages.append(msg)

    hub = WebSocketHub()
    dead = _DeadWS()
    alive = _AliveWS()
    hub._clients.add(dead)  # type: ignore[arg-type]
    hub._clients.add(alive)  # type: ignore[arg-type]

    asyncio.run(hub._broadcast({"event": "test", "payload": {"ok": True}}))
    assert dead not in hub._clients
    assert alive in hub._clients
    assert alive.messages == [{"event": "test", "payload": {"ok": True}}]
