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
    monkeypatch.setattr(
        runtime,
        "fetch_account_me",
        lambda *_a, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )
    renews = []
    monkeypatch.setattr(
        runtime,
        "renew_gameplay_session",
        lambda *_a, **_kw: renews.append(True) or SessionInfo(user_id="u1", login="quilia", play=True),
    )
    sess.login(cookie="sid=fresh")
    assert sess._keepalive_step() == "ok"
    assert len(renews) == 0

    # 3. fetch_account_me reporting user=None + sessionNotice must mark replaced & NOT call renew_gameplay_session
    renews.clear()
    monkeypatch.setattr(
        runtime,
        "fetch_account_me",
        lambda *_a, **_kw: SessionInfo(
            user_id="",
            login="",
            play=False,
            raw={"user": None, "sessionNotice": "Kicked"},
        ),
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


def test_keepalive_ignores_portal_403_and_time_based_expiry(tmp_path, monkeypatch):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    past_ms = int(time.time() * 1000) - 3600_000
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, cookie, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: past_ms)
    monkeypatch.setattr(
        runtime,
        "fetch_account_me",
        lambda *_a, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )

    renew_calls = []
    monkeypatch.setattr(sess, "renew_session", lambda **kw: renew_calls.append(kw))
    sess.login(cookie="sid=init")
    sess.profile.session.renew_before_seconds = 1800
    sess.session_expires_at = past_ms

    # Even when local session_expires_at is in the past, valid server me() keeps session alive
    assert sess._keepalive_step() == "ok"
    assert sess.session_expired is False
    assert renew_calls == []

    # Non-expiry errors (portal-only 403, network timeout, 5xx) must NOT mark expired
    for err in (
        LoginError("Vui lòng về trang chủ.", status=403),
        LoginError("timeout", status=0),
        LoginError("server error", status=502),
    ):
        monkeypatch.setattr(
            runtime,
            "fetch_account_me",
            lambda *_a, _e=err, **_kw: (_ for _ in ()).throw(_e),
        )
        assert sess._keepalive_step() == "error"
        assert sess.session_expired is False
        assert renew_calls == []
    sess.stop_all()


def test_keepalive_marks_expired_only_when_game_server_reports_expiry(tmp_path, monkeypatch):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, cookie, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: None)
    sess.login(cookie="sid=init")

    class _SlowTask:
        def run_step(self):
            time.sleep(0.2)
            return "ok"

    # Case 1: user=None without sessionNotice -> marks expired and stops tasks without duplicate Đang dừng...
    sess.engine.start("research", _SlowTask(), interval=10)
    sess.engine.start("building", _SlowTask(), interval=10)
    time.sleep(0.05)
    monkeypatch.setattr(
        runtime,
        "fetch_account_me",
        lambda *_a, **_kw: SessionInfo(user_id="", login="", play=False, raw={"user": None}),
    )
    assert sess._keepalive_step() == "expired"
    assert sess.session_expired is True
    time.sleep(0.35)
    stopping_research = [
        l["message"] for l in sess.get_logs() if l["message"] == "Trạng thái research: Đang dừng..."
    ]
    assert len(stopping_research) == 1

    # Case 2: user=None with sessionNotice -> marks replaced and does NOT renew
    sess2 = mgr.upsert_account("quilia", "S2")
    sess2.login(cookie="sid=init2")
    renew_calls = []
    monkeypatch.setattr(sess2, "renew_session", lambda **kw: renew_calls.append(kw))
    monkeypatch.setattr(
        runtime,
        "fetch_account_me",
        lambda *_a, **_kw: SessionInfo(
            user_id="",
            login="",
            play=False,
            raw={"user": None, "sessionNotice": "Thiết bị khác"},
        ),
    )
    assert sess2._keepalive_step() == "expired"
    assert sess2.session_expired is True
    assert renew_calls == []
    assert any("Phiên bị thay thế bởi thiết bị khác" in l["message"] for l in sess2.get_logs())

    # Case 3: fetch_account_me raising SESSION_REPLACED -> marks expired without renewing
    sess3 = mgr.upsert_account("quilia", "S3")
    sess3.login(cookie="sid=init3")
    monkeypatch.setattr(sess3, "renew_session", lambda **kw: renew_calls.append(kw))
    monkeypatch.setattr(
        runtime,
        "fetch_account_me",
        lambda *_a, **_kw: (_ for _ in ()).throw(LoginError("Replaced", status=401, code="SESSION_REPLACED")),
    )
    assert sess3._keepalive_step() == "expired"
    assert sess3.session_expired is True
    assert renew_calls == []
    sess.stop_all()
    sess2.stop_all()
    sess3.stop_all()


def test_renew_session_403_does_not_mark_expired_and_play_fallback(tmp_path, monkeypatch):
    # 1. renew_gameplay_session returns valid info when enter_server returns 403 on play host
    monkeypatch.setattr(
        auth,
        "fetch_account_me",
        lambda *_a, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )
    monkeypatch.setattr(
        auth,
        "enter_server",
        lambda *_a, **_kw: (_ for _ in ()).throw(LoginError("Vui lòng về trang chủ.", status=403)),
    )
    info = renew_gameplay_session(object(), force_reenter=True)
    assert info.user_id == "u1"
    assert info.play is True

    # 2. sess.renew_session raises 403 LoginError without setting session_expired=True
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, cookie, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: None)
    sess.login(cookie="sid=init")
    monkeypatch.setattr(
        runtime,
        "renew_gameplay_session",
        lambda *_a, **_kw: (_ for _ in ()).throw(LoginError("Vui lòng về trang chủ.", status=403)),
    )
    with pytest.raises(LoginError):
        sess.renew_session(force_reenter=True, reason="thủ công")
    assert sess.session_expired is False
    sess.stop_all()


def test_gateway_blocks_construction_after_session_expired_and_tasks_propagate(tmp_path):
    from dthienha.engine import TaskRunnerThread, TaskStatus
    from dthienha.profile import BuildingPlan, TechPlan
    from dthienha.tasks.building import BuildingTask
    from dthienha.tasks.research import ResearchTask

    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")

    post_calls = []

    class _FakeHttp:
        headers = {}
        cookies = {}

        def get(self, url, **kw):
            sess._mark_session_expired("Phiên đã hết hạn.", replaced=False)
            return _FakeResp(
                200,
                {
                    "city": {
                        "id": "c1",
                        "title": "Đồn",
                        "works": [],
                        "queued": [],
                        "buildings": [
                            {"type": "watch", "copy": 1, "level": 14, "upgrade": {"action": "upgrade", "target": 15}}
                        ],
                    },
                    "resources": {},
                    "world": {"clock": {"now": 1000}},
                },
            )

        def post(self, url, json=None, **kw):
            post_calls.append((url, json))
            return _FakeResp(200, {"ok": True})

    sess.session = _FakeHttp()
    sess.logged_in = True
    sess.gateway = DThienHaGateway(
        sess.session,
        "u1",
        on_session_expired=sess._on_gateway_session_expired,
        is_session_expired=lambda: sess.session_expired,
    )
    bt = BuildingTask(
        sess.gateway,
        "c1",
        [BuildingPlan(type="watch", copy=1, target_level=15, enabled=True)],
        notify=lambda _m: None,
    )
    with pytest.raises(SessionExpiredError):
        bt.run_step()
    assert sess.session_expired is True
    assert post_calls == []

    # ResearchTask also propagates SessionExpiredError
    class _ResHttp:
        headers = {}
        cookies = {}

        def get(self, url, **kw):
            return _FakeResp(
                200,
                {
                    "city": {
                        "id": "c1",
                        "title": "Đồn",
                        "main": True,
                        "buildings": [{"type": "academy", "copy": 1, "level": 10}],
                    },
                    "services": {"technology": {"farming": 1}, "learned": {"farming": 1}, "research": [], "researchSlots": 1},
                    "resources": {"gold": 999999},
                    "world": {"clock": {"now": 1000}},
                },
            )

        def post(self, url, json=None, **kw):
            return _FakeResp(401, {"error": "Expired", "code": "SESSION_EXPIRED"})

    gw_res = DThienHaGateway(_ResHttp(), "u1")
    rt = ResearchTask(
        gw_res,
        "c1",
        [TechPlan(subject="farming", target_level=5, enabled=True)],
        notify=lambda _m: None,
    )
    with pytest.raises(SessionExpiredError):
        rt.run_step()

    # TaskRunnerThread.stop() is idempotent and does not emit WAITING after stop()
    statuses = []
    started = time.monotonic()

    class _StepTask:
        def run_step(self):
            time.sleep(0.15)
            return "ok"

    runner = TaskRunnerThread(
        "building",
        _StepTask(),
        interval=10.0,
        status_cb=lambda _tid, st: statuses.append(st),
    )
    runner.start()
    time.sleep(0.05)
    runner.stop()
    runner.stop()
    runner.join(timeout=2.0)
    assert statuses.count(TaskStatus.STOPPING) == 1
    stop_idx = statuses.index(TaskStatus.STOPPING)
    assert TaskStatus.WAITING not in statuses[stop_idx:]
    assert statuses[-1] == TaskStatus.STOPPED
    assert time.monotonic() - started < 2.0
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
