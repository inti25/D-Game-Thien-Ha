"""Tests for 3-layer session renewal, expiry visibility, SESSION_REPLACED safety, and task auto-resume."""

import time
from urllib.parse import quote

from fastapi.testclient import TestClient
import pytest

from dthienha import auth, cli, runtime
from dthienha.auth import (
    LoginError,
    SessionInfo,
    get_current_session_expiry_ms,
    parse_timestamp_ms,
    renew_gameplay_session,
)
from dthienha.gateway import DThienHaGateway, SessionExpiredError
from dthienha.session_store import SessionCookieStore
from dthienha.web.app import create_app


class _FakeResp:
    def __init__(self, status_code: int, body: dict, headers: dict | None = None):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}

    def json(self):
        return self._body


def test_parse_timestamp_ms_and_sessions_expiry(monkeypatch):
    assert parse_timestamp_ms(1797944400) == 1797944400000
    assert parse_timestamp_ms(1797944400000) == 1797944400000
    assert parse_timestamp_ms("2026-12-22T12:00:00Z") is not None
    assert parse_timestamp_ms(None) is None
    assert parse_timestamp_ms("bad") is None
    assert parse_timestamp_ms(float("nan")) is None
    assert parse_timestamp_ms(float("inf")) is None
    assert parse_timestamp_ms("nan") is None
    assert parse_timestamp_ms("inf") is None

    monkeypatch.setattr(
        auth,
        "_post_account",
        lambda _s, payload, **_kw: {
            "items": [
                {"id": "old", "current": False, "expires": 1797900000000},
                {"id": "cur", "current": True, "expires": 1797955500000},
            ]
        },
    )
    assert get_current_session_expiry_ms(object()) == 1797955500000


def test_renew_gameplay_session_reenters_when_requested(monkeypatch):
    ops = []

    def _fake_me(_s, **kw):
        ops.append("me")
        return SessionInfo(user_id="u1", login="quilia", play=True)

    def _fake_enter(_s, **kw):
        ops.append("enter")
        return "https://play.dgamethienha.xyz/connect#" + "a" * 64

    def _fake_exchange(_s, url, **kw):
        ops.append("exchange")
        return {"ok": True}

    monkeypatch.setattr(auth, "fetch_account_me", _fake_me)
    monkeypatch.setattr(auth, "enter_server", _fake_enter)
    monkeypatch.setattr(auth, "exchange_connect_token", _fake_exchange)

    info = renew_gameplay_session(object(), force_reenter=True)
    assert info.user_id == "u1"
    assert ops == ["me", "enter", "exchange", "me"]


def test_gateway_cookie_rotation_and_single_retry_on_401():
    calls = []
    cookies_saved = []
    recoveries = []

    class _FakeSession:
        headers = {}

        def get(self, url, headers=None, timeout=25.0):
            calls.append(url)
            if len(calls) == 1:
                return _FakeResp(401, {"error": "Tài khoản trên trình duyệt đã thay đổi.", "code": ""})
            return _FakeResp(200, {"ok": True}, headers={"Set-Cookie": "sid=rotated; Path=/"})

    def _on_expired(exc: SessionExpiredError) -> bool:
        recoveries.append(exc.code)
        return True

    gw = DThienHaGateway(
        _FakeSession(),
        "u1",
        on_cookies_updated=lambda: cookies_saved.append(True),
        on_session_expired=_on_expired,
    )
    res = gw._request("state")
    assert res == {"ok": True}
    assert len(calls) == 2
    assert len(recoveries) == 1
    assert len(cookies_saved) == 2

    # Always-401 should NOT loop infinitely (retries exactly once)
    class _Always401:
        headers = {}
        count = 0

        def get(self, url, headers=None, timeout=25.0):
            self.count += 1
            return _FakeResp(401, {"error": "Expired", "code": ""})

    s2 = _Always401()
    gw2 = DThienHaGateway(s2, "u1", on_session_expired=lambda _e: True)
    with pytest.raises(SessionExpiredError):
        gw2._request("state")
    assert s2.count == 2


def test_session_replaced_marks_expired_records_tasks_and_auto_resumes_on_relogin(tmp_path, monkeypatch):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: int(time.time() * 1000) + 7200_000)
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, cookie, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )

    sess.login(cookie="sid=initial")
    assert sess.logged_in is True
    assert sess.session_expired is False

    started_tasks = []
    monkeypatch.setattr(sess, "start_task", lambda tid: started_tasks.append(tid) or True)
    monkeypatch.setattr(
        sess.engine,
        "snapshot_statuses",
        lambda _ids: {"building": {"running": True}, "research": {"running": False}, "arena": {"running": True}},
    )

    # SESSION_REPLACED must NOT attempt recovery
    renew_called = []
    monkeypatch.setattr(sess, "renew_session", lambda **_kw: renew_called.append(True))
    recovered = sess._on_gateway_session_expired(
        SessionExpiredError("Tài khoản đã đăng nhập trên thiết bị khác.", status=401, code="SESSION_REPLACED")
    )
    assert recovered is False
    assert renew_called == []
    assert sess.session_expired is True
    assert set(sess._resume_tasks) == {"building", "arena"}

    # Re-login auto-resumes remembered tasks when auto_resume_tasks=True
    sess.profile.session.auto_resume_tasks = True
    sess.login(cookie="sid=relogin")
    assert sess.session_expired is False
    assert set(started_tasks) == {"building", "arena"}
    assert sess._resume_tasks == []

    # When auto_resume_tasks=False, tasks are NOT auto-resumed AND _resume_tasks is cleared
    started_tasks.clear()
    sess._resume_tasks = ["building"]
    sess.profile.session.auto_resume_tasks = False
    sess.login(cookie="sid=relogin2")
    assert started_tasks == []
    assert sess._resume_tasks == []
    sess.stop_all()


def test_review_regressions_session_replaced_keepalive_monotonic_and_logout(tmp_path, monkeypatch):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")

    # 1. _post_account propagates structured code on LoginError
    class _FakeHttp:
        def post(self, *a, **kw):
            return _FakeResp(401, {"error": "Replaced", "code": "SESSION_REPLACED"})

    with pytest.raises(LoginError) as exc_info:
        auth._post_account(_FakeHttp(), {"op": "watch"})
    assert exc_info.value.code == "SESSION_REPLACED"
    assert exc_info.value.status == 401

    # 2. Fresh container uptime (time.monotonic() == 1.0): proactive renew runs & 401 is NOT falsely deduped
    now_ms = int(time.time() * 1000)
    monkeypatch.setattr(runtime.time, "monotonic", lambda: 1.0)
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, cookie, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: now_ms + 600_000)
    monkeypatch.setattr(runtime, "watch_session", lambda *_a, **_kw: {"active": True, "account": "u1"})
    renews = []
    monkeypatch.setattr(
        runtime,
        "renew_gameplay_session",
        lambda *_a, **_kw: renews.append(True) or SessionInfo(user_id="u1", login="quilia", play=True),
    )
    sess.login(cookie="sid=fresh")
    assert sess._keepalive_step() == "renewed"
    assert len(renews) == 1

    # 3. watch_session returning active=False + code=SESSION_REPLACED must NOT call renew_gameplay_session
    renews.clear()
    monkeypatch.setattr(
        runtime,
        "watch_session",
        lambda *_a, **_kw: {"active": False, "code": "SESSION_REPLACED", "error": "Kicked"},
    )
    assert sess._keepalive_step() == "expired"
    assert sess.session_expired is True
    assert renews == []

    # 4. Once session_expired=True, generic 401 on gateway MUST return False (never kick other device)
    assert sess._on_gateway_session_expired(SessionExpiredError("Generic 401", status=401, code="")) is False
    assert renews == []

    # 5. Manual renew_session from session_expired=True resumes remembered tasks
    resumed = []
    monkeypatch.setattr(sess, "start_task", lambda tid: resumed.append(tid) or True)
    sess.profile.session.auto_resume_tasks = True
    sess._resume_tasks = ["building"]
    sess.renew_session(force_reenter=True, reason="thủ công")
    assert sess.session_expired is False
    assert resumed == ["building"]

    # 6. Manual renew_session auth failure marks session_expired=True
    monkeypatch.setattr(
        runtime,
        "renew_gameplay_session",
        lambda *_a, **_kw: (_ for _ in ()).throw(LoginError("Expired", status=401, code="SESSION_EXPIRED")),
    )
    with pytest.raises(LoginError):
        sess.renew_session(force_reenter=True, reason="thủ công")
    assert sess.session_expired is True

    # 7. logout() prevents cookie resurrection via stale generation token
    sess.login(cookie="sid=before_logout")
    old_gen = sess._session_gen
    sess.logout()
    sess._persist_cookies(seed_cookie="sid=zombie", expected_gen=old_gen)
    assert mgr.cookie_store.load_cookie(sess.key) == ""


def test_cli_gateway_renewal_single_flight_and_auto_renew_flag(tmp_path, monkeypatch):
    store = SessionCookieStore(base_dir=tmp_path)

    class _FakeSess:
        cookies = {"sid": "c1"}

    gw_calls = []
    s = _FakeSess()
    gw = DThienHaGateway(s, "u1")

    renew_calls = []
    monkeypatch.setattr(
        cli,
        "renew_gameplay_session",
        lambda *_a, **_kw: renew_calls.append(True) or SessionInfo(user_id="u1", login="quilia", play=True),
    )

    cli._attach_cli_gateway_renewal(
        gw,
        s,
        username="quilia",
        server_id="S1",
        base_url="https://play.dgamethienha.xyz",
        auto_renew=True,
        initial_cookie="",
        cookie_store=store,
    )
    # Initial cookie was persisted directly to store
    assert store.load_cookie("quilia @ S1") == "sid=c1"

    # Two back-to-back generic 401s coalesce into ONE single-flight renewal
    assert gw._on_session_expired(SessionExpiredError("err1", status=401)) is True
    assert gw._on_session_expired(SessionExpiredError("err2", status=401)) is True
    assert len(renew_calls) == 1

    # auto_renew=False does not call renew_gameplay_session
    renew_calls.clear()
    gw2 = DThienHaGateway(s, "u1")
    cli._attach_cli_gateway_renewal(
        gw2,
        s,
        username="quilia",
        server_id="S1",
        base_url="https://play.dgamethienha.xyz",
        auto_renew=False,
        initial_cookie="sid=c1",
        cookie_store=store,
    )
    assert gw2._on_session_expired(SessionExpiredError("err", status=401)) is False
    assert renew_calls == []
    assert gw_calls == []


def test_keepalive_proactive_renew_and_cooldown(tmp_path, monkeypatch):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    now_ms = int(time.time() * 1000)
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, cookie, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: now_ms + 600_000)
    monkeypatch.setattr(runtime, "watch_session", lambda *_a, **_kw: {"active": True, "account": "u1"})

    renew_calls = []

    def _fake_renew(**kw):
        renew_calls.append(kw)
        return {"ok": True, "account": sess.to_summary()}

    monkeypatch.setattr(sess, "renew_session", _fake_renew)
    sess.login(cookie="sid=init")
    sess.profile.session.renew_before_seconds = 1800

    # Within renew_before_seconds -> triggers proactive renew once
    assert sess._keepalive_step() == "renewed"
    assert len(renew_calls) == 1

    # Immediate second call respects 600s cooldown
    assert sess._keepalive_step() == "ok"
    assert len(renew_calls) == 1
    sess.stop_all()


def test_web_api_renew_session_and_profile_session_roundtrip(tmp_path, monkeypatch):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)

    acc = client.post("/api/accounts", json={"username": "quilia", "server_id": "S1"}).json()["account"]
    key = acc["key"]
    enc = quote(key, safe="")
    sess = app.state.manager.get_session(key)

    future_ms = int(time.time() * 1000) + 10_800_000
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: future_ms)
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, cookie, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )
    monkeypatch.setattr(
        runtime,
        "renew_gameplay_session",
        lambda *_a, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )
    sess.login(cookie="sid=web1")

    html = client.get("/").text
    assert "btn-renew-session" in html
    assert "btn-relogin" in html
    assert "hdr-auto-renew" in html
    assert "hdr-auto-resume" in html

    # Profile session section round-trip
    prof = client.get(f"/api/accounts/{enc}/profile").json()["profile"]
    prof["session"]["auto_renew"] = False
    prof["session"]["auto_resume_tasks"] = False
    saved = client.put(f"/api/accounts/{enc}/profile", json=prof)
    assert saved.status_code == 200
    assert saved.json()["profile"]["session"]["auto_renew"] is False
    assert saved.json()["profile"]["session"]["auto_resume_tasks"] is False

    # Manual renew endpoint
    r = client.post(f"/api/accounts/{enc}/session/renew")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["account"]["session_expires_at"] == future_ms
    assert r.json()["account"]["session_expires_label"] != ""
    sess.stop_all()


def test_sync_response_cookies_dedupes_domains_and_handles_expiry_and_hook(tmp_path):
    import requests
    from requests.cookies import RequestsCookieJar

    s = requests.Session()
    s.cookies.set("sid", "old_val", domain="play.dgamethienha.xyz", path="/")
    s.cookies.set("keep", "1", domain="play.dgamethienha.xyz", path="/")

    # 1. resp.cookies with different domain (.dgamethienha.xyz) replaces old host-only sid cleanly
    resp_jar = RequestsCookieJar()
    resp_jar.set("sid", "new_val", domain=".dgamethienha.xyz", path="/")

    class _MockResp:
        def __init__(self, cookies=None, headers=None, body=None):
            self.cookies = cookies
            self.headers = headers or {}
            self._body = body or {"ok": True}
            self.status_code = 200

        def json(self):
            return self._body

    assert auth.sync_response_cookies(s, _MockResp(cookies=resp_jar)) is True
    hdr = auth.format_cookie_header(s.cookies)
    assert hdr == "keep=1; sid=new_val" or hdr == "sid=new_val; keep=1"
    assert "old_val" not in hdr

    # 2. Fallback Set-Cookie header updates cookie & Max-Age=0 deletes cookie
    assert auth.sync_response_cookies(s, _MockResp(headers={"Set-Cookie": "sid=hdr_val; Path=/"})) is True
    assert auth.parse_cookie_header(auth.format_cookie_header(s.cookies))["sid"] == "hdr_val"

    assert auth.sync_response_cookies(s, _MockResp(headers={"Set-Cookie": "keep=; Max-Age=0; Path=/"})) is True
    assert "keep" not in auth.parse_cookie_header(auth.format_cookie_header(s.cookies))

    # 3. install_response_cookie_hook is idempotent & persists on every response via AccountSession
    events = []
    auth.install_response_cookie_hook(s, on_cookies_updated=lambda: events.append(True))
    auth.install_response_cookie_hook(s, on_cookies_updated=lambda: events.append(True))
    assert len([fn for fn in s.hooks["response"] if getattr(fn, "_dth_cookie_hook", False)]) == 1
    s.hooks["response"][0](_MockResp(headers={"Set-Cookie": "sid=hook_val; Path=/"}))
    assert len(events) == 1
    assert auth.parse_cookie_header(auth.format_cookie_header(s.cookies))["sid"] == "hook_val"

    # 4. DThienHaGateway._request syncs cookies & notifies on EVERY response (with or without Set-Cookie)
    cb_count = []
    s2 = requests.Session()
    s2.cookies.set("sid", "v1", domain="play.dgamethienha.xyz", path="/")
    s2.get = lambda *a, **kw: (
        _MockResp(headers={})
        if len(cb_count) == 0
        else _MockResp(headers={"Set-Cookie": "sid=v2; Path=/"})
    )
    gw = DThienHaGateway(s2, "u1", on_cookies_updated=lambda: cb_count.append(True))
    gw._request("state")
    assert len(cb_count) == 1  # Called even when response has no Set-Cookie header
    gw._request("state")
    assert len(cb_count) == 2
    assert auth.parse_cookie_header(auth.format_cookie_header(s2.cookies))["sid"] == "v2"
