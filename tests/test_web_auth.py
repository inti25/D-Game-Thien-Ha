"""Tests for WebAdminAuth, FastAPI auth guards, WebSocket 4401 close, and CLI/server flags."""

import json
import re
import time

from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from dthienha import cli
from dthienha.security import (
    SESSION_COOKIE_NAME,
    WEB_COOKIE_SECURE_ENV,
    WEB_PASSWORD_ENV,
    WebAdminAuth,
)
from dthienha.web import app as web_app_module
from dthienha.web.app import create_app
from dthienha.web.server import build_parser as build_server_parser


def test_web_admin_auth_first_run_generates_persists_and_verifies(tmp_path):
    auth = WebAdminAuth(base_dir=tmp_path, host="127.0.0.1")
    info = auth.startup_info()
    assert info.auth_enabled is True
    assert info.username == "admin"
    assert info.generated_password is not None and len(info.generated_password) >= 12
    assert auth.path.is_file()

    raw_text = auth.path.read_text(encoding="utf-8")
    assert info.generated_password not in raw_text
    stored = json.loads(raw_text)
    assert stored["password_record"]["scheme"] == "pbkdf2_sha256"

    assert auth.verify_credentials("admin", info.generated_password) is True
    assert auth.verify_credentials("admin", "wrong-password") is False
    assert auth.verify_credentials("other", info.generated_password) is False

    # Reload from disk should not regenerate password
    auth2 = WebAdminAuth(base_dir=tmp_path, host="127.0.0.1")
    assert auth2.startup_info().generated_password is None
    assert auth2.verify_credentials("admin", info.generated_password) is True

    # Session token sign, tamper check, expiry check
    token = auth2.create_session_token(ttl_seconds=60)
    assert auth2.verify_session_token(token) is True
    assert auth2.verify_session_token(token[:-2] + ("AA" if not token.endswith("AA") else "BB")) is False
    expired_token = auth2.create_session_token(ttl_seconds=-5)
    assert auth2.verify_session_token(expired_token) is False

    # Change password validation and update
    with pytest.raises(ValueError):
        auth2.change_password("12345")
    auth2.change_password("newSecret99", new_username="rootadmin")
    assert auth2.username == "rootadmin"
    assert auth2.verify_credentials("rootadmin", "newSecret99") is True
    assert auth2.verify_credentials("admin", info.generated_password) is False
    assert auth2.verify_session_token(token) is False  # old username token invalid


def test_web_admin_auth_env_override_and_loopback_no_auth_guard(tmp_path, monkeypatch):
    monkeypatch.setenv(WEB_PASSWORD_ENV, "envPass123")
    auth_env = WebAdminAuth(base_dir=tmp_path, host="0.0.0.0", allow_no_auth=True)
    info = auth_env.startup_info()
    assert info.auth_enabled is True
    assert info.password_from_env is True
    assert info.generated_password is None
    assert auth_env.verify_credentials("admin", "envPass123") is True

    for host in ("127.0.0.1", "localhost", "::1"):
        a = WebAdminAuth(base_dir=tmp_path, host=host, allow_no_auth=True)
        assert a.auth_enabled is False

    for host in ("0.0.0.0", "192.168.1.10"):
        a = WebAdminAuth(base_dir=tmp_path, host=host, allow_no_auth=True)
        assert a.auth_enabled is True


def test_web_api_and_ws_require_admin_auth(tmp_path):
    app = create_app(base_dir=tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/health").json() == {"ok": True, "auth_enabled": True}
        st = client.get("/api/auth/status").json()
        assert st["auth_enabled"] is True
        assert st["authenticated"] is False

        assert client.get("/api/accounts").status_code == 401
        assert client.get("/api/catalogs").status_code == 401
        assert client.post("/api/accounts", json={"username": "u1", "server_id": "S1"}).status_code == 401
        assert (
            client.post(
                "/api/auth/password",
                json={"current_password": "x", "new_password": "newPassword1"},
            ).status_code
            == 401
        )

        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()
        assert exc_info.value.code == 4401


def test_web_admin_login_change_password_ws_and_logout_flow(tmp_path):
    app = create_app(base_dir=tmp_path)
    init_pwd = app.state.auth.generated_password
    assert init_pwd

    with TestClient(app) as client:
        # Wrong password -> 401
        bad = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        assert bad.status_code == 401

        # Correct password -> HttpOnly cookie set
        ok = client.post("/api/auth/login", json={"username": "admin", "password": init_pwd})
        assert ok.status_code == 200
        set_cookie = ok.headers.get("set-cookie", "")
        assert SESSION_COOKIE_NAME in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()

        assert client.get("/api/accounts").status_code == 200
        assert client.get("/api/auth/status").json()["authenticated"] is True

        # WebSocket allowed with session cookie
        with client.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["event"] == "connected"

        # Change username & password -> auto-reissues cookie
        chg = client.post(
            "/api/auth/password",
            json={
                "current_password": init_pwd,
                "new_password": "updatedPassword9",
                "new_username": "commander",
            },
        )
        assert chg.status_code == 200
        assert chg.json()["username"] == "commander"
        assert client.get("/api/accounts").status_code == 200
        assert app.state.auth.verify_credentials("admin", init_pwd) is False
        assert app.state.auth.verify_credentials("commander", "updatedPassword9") is True

        # Logout clears cookie -> 401 again
        out = client.post("/api/auth/logout")
        assert out.status_code == 200
        assert client.get("/api/accounts").status_code == 401


def test_web_cookie_secure_flag_behind_https_proxy(tmp_path, monkeypatch):
    monkeypatch.delenv(WEB_COOKIE_SECURE_ENV, raising=False)
    app = create_app(base_dir=tmp_path)
    init_pwd = app.state.auth.generated_password
    assert init_pwd

    client = TestClient(app)
    r_http = client.post("/api/auth/login", json={"username": "admin", "password": init_pwd})
    assert r_http.status_code == 200
    assert "secure" not in r_http.headers.get("set-cookie", "").lower()

    r_https = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": init_pwd},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert r_https.status_code == 200
    assert "secure" in r_https.headers.get("set-cookie", "").lower()


def test_cli_and_server_parser_no_auth_and_data_dir_flags():
    cli_args = cli.build_parser().parse_args(
        ["web", "--host", "0.0.0.0", "--port", "9090", "--data-dir", "tmpdata", "--no-auth"]
    )
    assert cli_args.host == "0.0.0.0"
    assert cli_args.port == 9090
    assert cli_args.data_dir == "tmpdata"
    assert cli_args.no_auth is True

    srv_args = build_server_parser().parse_args(
        ["--host", "127.0.0.1", "--port", "8181", "--data-dir", "ddata", "--no-auth"]
    )
    assert srv_args.host == "127.0.0.1"
    assert srv_args.port == 8181
    assert srv_args.data_dir == "ddata"
    assert srv_args.no_auth is True


def test_web_index_injects_content_hash_and_cdn_no_store_headers(tmp_path):
    app = create_app(base_dir=tmp_path)
    client = TestClient(app)

    resp = client.get("/")
    assert resp.status_code == 200
    assert "no-store" in resp.headers.get("cache-control", "")
    assert resp.headers.get("cdn-cache-control") == "no-store"
    assert resp.headers.get("cloudflare-cdn-cache-control") == "no-store"

    script_match = re.search(r'<script src="([^"]+)">', resp.text)
    style_match = re.search(r'<link rel="stylesheet" href="([^"]+)">', resp.text)
    assert script_match is not None
    assert style_match is not None
    script_src = script_match.group(1)
    style_href = style_match.group(1)

    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{12}", script_src)
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{12}", style_href)

    js_resp = client.get(script_src)
    assert js_resp.status_code == 200
    assert "no-store" in js_resp.headers.get("cache-control", "")
    assert js_resp.headers.get("cdn-cache-control") == "no-store"
    assert js_resp.headers.get("cloudflare-cdn-cache-control") == "no-store"
    assert "/api/auth/status" in js_resp.text

    css_resp = client.get(style_href)
    assert css_resp.status_code == 200
    assert "no-store" in css_resp.headers.get("cache-control", "")
    assert css_resp.headers.get("cdn-cache-control") == "no-store"
    assert css_resp.headers.get("cloudflare-cdn-cache-control") == "no-store"


def test_web_index_asset_hash_changes_when_static_files_update(tmp_path, monkeypatch):
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(
        '<!doctype html><html><head><link rel="stylesheet" href="/static/styles.css"></head>'
        '<body><script src="/static/app.js"></script></body></html>',
        encoding="utf-8",
    )
    (static_dir / "styles.css").write_text("body { color: #000; }", encoding="utf-8")
    (static_dir / "app.js").write_text("console.log('v1');", encoding="utf-8")

    monkeypatch.setattr(web_app_module, "STATIC_DIR", static_dir)
    app = create_app(base_dir=tmp_path)
    client = TestClient(app)

    html_v1 = client.get("/").text
    src_v1 = re.search(r'<script src="([^"]+)">', html_v1).group(1)
    href_v1 = re.search(r'<link rel="stylesheet" href="([^"]+)">', html_v1).group(1)

    (static_dir / "styles.css").write_text("body { color: #fff; background: #111; }", encoding="utf-8")
    (static_dir / "app.js").write_text("console.log('v2-updated-content');", encoding="utf-8")

    html_v2 = client.get("/").text
    src_v2 = re.search(r'<script src="([^"]+)">', html_v2).group(1)
    href_v2 = re.search(r'<link rel="stylesheet" href="([^"]+)">', html_v2).group(1)

    assert src_v1 != src_v2
    assert href_v1 != href_v2
