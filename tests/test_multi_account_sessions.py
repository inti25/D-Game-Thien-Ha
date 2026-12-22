"""Regression tests for multi-account session isolation, identity verification, dedup, and restore races."""

from pathlib import Path
import threading
import time

from fastapi.testclient import TestClient
import pytest

from dthienha import runtime
from dthienha.auth import SessionInfo
from dthienha.browser_login import AccountMismatchError, BrowserLoginResult
from dthienha.web.app import create_app


def _wait_for_job(mgr: runtime.WorkspaceManager, job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = mgr.get_browser_login_job(job_id)
        assert job is not None
        if job["state"] != "running":
            return job
        time.sleep(0.03)
    raise AssertionError(f"Browser login job {job_id} did not finish within {timeout}s")


def test_quick_browser_login_uses_isolated_ephemeral_profile_and_cleans_up(tmp_path, monkeypatch):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    seen_dirs: list[Path] = []
    users = iter([("alice", "u_a", "sid=alice1"), ("bob", "u_b", "sid=bob2")])

    def _fake_browser_login(**kwargs):
        pdir = Path(kwargs["profile_dir"])
        assert pdir.is_dir()
        (pdir / "Cookies").write_text("dummy", encoding="utf-8")
        seen_dirs.append(pdir)
        login_name, uid, cookie_hdr = next(users)
        return BrowserLoginResult(
            cookie_header=cookie_hdr,
            session_info=SessionInfo(user_id=uid, login=login_name, play=True),
            cookies={"sid": cookie_hdr.split("=", 1)[1]},
            browser_path="chrome.exe",
        )

    def _fake_login_with_cookie(_s, cookie, **_kw):
        if cookie == "sid=alice1":
            return SessionInfo(user_id="u_a", login="alice", play=True)
        if cookie == "sid=bob2":
            return SessionInfo(user_id="u_b", login="bob", play=True)
        raise AssertionError(f"Unexpected cookie: {cookie}")

    monkeypatch.setattr(runtime, "login_via_browser", _fake_browser_login)
    monkeypatch.setattr(runtime, "login_with_cookie", _fake_login_with_cookie)
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: None)

    try:
        j1 = mgr.start_browser_login(None, server_id="S1")
        r1 = _wait_for_job(mgr, j1["job_id"])
        assert r1["state"] == "succeeded"
        assert r1["account_key"] == "alice @ S1"

        j2 = mgr.start_browser_login(None, server_id="S1")
        r2 = _wait_for_job(mgr, j2["job_id"])
        assert r2["state"] == "succeeded"
        assert r2["account_key"] == "bob @ S1"

        assert len(seen_dirs) == 2
        assert seen_dirs[0] != seen_dirs[1]
        assert seen_dirs[0].name != "quick_S1"
        assert seen_dirs[1].name != "quick_S1"
        assert not seen_dirs[0].exists()
        assert not seen_dirs[1].exists()

        assert mgr.cookie_store.load_cookie("alice @ S1") == "sid=alice1"
        assert mgr.cookie_store.load_cookie("bob @ S1") == "sid=bob2"
    finally:
        mgr.stop_all()


def test_quick_browser_login_with_username_enforces_expected_username_and_profile(tmp_path, monkeypatch):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    captured: dict = {}

    def _fake_browser_login(**kwargs):
        captured["expected_username"] = kwargs["expected_username"]
        captured["profile_dir"] = Path(kwargs["profile_dir"])
        return BrowserLoginResult(
            cookie_header="sid=bob99",
            session_info=SessionInfo(user_id="u_b", login="bob", play=True),
            cookies={"sid": "bob99"},
            browser_path="chrome.exe",
        )

    monkeypatch.setattr(runtime, "login_via_browser", _fake_browser_login)
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda *_a, **_kw: SessionInfo(user_id="u_b", login="bob", play=True),
    )
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: None)

    try:
        with TestClient(app) as client:
            resp = client.post("/api/browser-login", json={"username": "bob", "server_id": "S1"})
            assert resp.status_code == 200
            job_id = resp.json()["job"]["job_id"]
            done = _wait_for_job(app.state.manager, job_id)
            assert done["state"] == "succeeded"
            assert captured["expected_username"] == "bob"
            assert captured["profile_dir"].name == "bob_S1"
    finally:
        app.state.manager.stop_all()


def test_manual_login_rejects_mismatched_account_cookie_and_preserves_store(tmp_path, monkeypatch):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    alice = mgr.upsert_account("alice", "S1")
    bob = mgr.upsert_account("bob", "S1")

    ensure_calls: list[str] = []

    def _fake_login_with_cookie(_s, cookie, **_kw):
        if cookie == "sid=alice":
            return SessionInfo(user_id="u_alice", login="alice", play=False)
        raise AssertionError(f"Unexpected cookie: {cookie}")

    def _fake_ensure(_s, info, **_kw):
        ensure_calls.append(info.login)
        return SessionInfo(user_id=info.user_id, login=info.login, play=True)

    monkeypatch.setattr(runtime, "login_with_cookie", _fake_login_with_cookie)
    monkeypatch.setattr(runtime, "ensure_gameplay_session", _fake_ensure)
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: None)

    try:
        alice.login(cookie="sid=alice")
        assert alice.logged_in is True
        assert ensure_calls == ["alice"]

        ensure_calls.clear()
        with pytest.raises(AccountMismatchError):
            bob.login(cookie="sid=alice")

        assert ensure_calls == []
        assert bob.logged_in is False
        assert mgr.cookie_store.load_cookie("bob @ S1") == ""
        assert mgr.cookie_store.load_cookie("alice @ S1") == "sid=alice"
    finally:
        mgr.stop_all()


def test_upsert_account_dedupes_case_variants_and_isolates_multi_server_loggers(tmp_path):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    s1 = mgr.upsert_account("Quilia", "S1")
    s1_dup = mgr.upsert_account("quilia", "S1", proxy="http://1.2.3.4:8080")
    assert s1 is s1_dup
    assert len(mgr.sessions) == 1
    assert s1.key == "Quilia @ S1"
    assert s1.entry.proxy == "http://1.2.3.4:8080"

    s2 = mgr.upsert_account("quilia", "S2")
    assert s1.logger is not s2.logger
    assert s1.logger.name != s2.logger.name

    s1._append_log("system", "ONLY_ON_SERVER_S1_MARKER")
    s2._append_log("system", "ONLY_ON_SERVER_S2_MARKER")

    s1_log = (tmp_path / "logs" / "Quilia_S1.log").read_text(encoding="utf-8")
    s2_log = (tmp_path / "logs" / "quilia_S2.log").read_text(encoding="utf-8")
    assert "ONLY_ON_SERVER_S1_MARKER" in s1_log
    assert "ONLY_ON_SERVER_S2_MARKER" not in s1_log
    assert "ONLY_ON_SERVER_S2_MARKER" in s2_log
    assert "ONLY_ON_SERVER_S1_MARKER" not in s2_log


def test_restore_saved_session_does_not_overwrite_manual_login_or_resurrect_after_logout(tmp_path, monkeypatch):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    alice = mgr.upsert_account("alice", "S1")
    mgr.cookie_store.save_cookie("alice @ S1", "sid=old")

    entered_login = threading.Event()
    allow_finish = threading.Event()
    login_calls: list[str] = []

    def _blocking_login(_s, cookie, **_kw):
        login_calls.append(cookie)
        if cookie == "sid=old":
            entered_login.set()
            assert allow_finish.wait(timeout=3.0)
        return SessionInfo(user_id="u_alice", login="alice", play=True)

    monkeypatch.setattr(runtime, "login_with_cookie", _blocking_login)
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: None)

    try:
        # Case A: logout during slow restore must NOT resurrect session
        t = threading.Thread(target=alice.restore_saved_session)
        t.start()
        assert entered_login.wait(timeout=3.0)
        alice.logout()
        allow_finish.set()
        t.join(timeout=3.0)

        assert alice.logged_in is False
        assert mgr.cookie_store.load_cookie("alice @ S1") == ""

        # Case B: active manual login must NOT be overwritten by restore_saved_session
        login_calls.clear()
        alice.login(cookie="sid=fresh")
        mgr.cookie_store.save_cookie("alice @ S1", "sid=old")
        login_calls.clear()

        info = alice.restore_saved_session()
        assert info is not None
        assert info.user_id == "u_alice"
        assert login_calls == []
    finally:
        mgr.stop_all()


def test_restore_saved_sessions_runs_concurrently_for_multiple_accounts(tmp_path, monkeypatch):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    for name in ("a1", "a2", "a3"):
        mgr.upsert_account(name, "S1")
        mgr.cookie_store.save_cookie(f"{name} @ S1", f"sid={name}")

    def _slow_login(_s, cookie, **_kw):
        time.sleep(0.15)
        name = cookie.split("=", 1)[1]
        return SessionInfo(user_id=f"u_{name}", login=name, play=True)

    monkeypatch.setattr(runtime, "login_with_cookie", _slow_login)
    monkeypatch.setattr(runtime, "get_current_session_expiry_ms", lambda *_a, **_kw: None)

    try:
        t0 = time.monotonic()
        results = mgr.restore_saved_sessions()
        elapsed = time.monotonic() - t0
        assert results == {"a1 @ S1": True, "a2 @ S1": True, "a3 @ S1": True}
        assert elapsed < 0.35, f"Expected concurrent restore <0.35s, got {elapsed:.3f}s"
    finally:
        mgr.stop_all()


def test_web_app_js_multi_account_guards():
    js = Path("dthienha/web/static/app.js").read_text(encoding="utf-8")

    # showLoginView clears gl-cookie and gl-connect
    show_login_block = js.split("function showLoginView(", 1)[1].split("function ", 1)[0]
    assert 'gl-cookie' in show_login_block
    assert 'gl-connect' in show_login_block

    # selectAccount guards stale async responses using selectSeq
    select_block = js.split("async function selectAccount(", 1)[1].split("async function syncBuildings", 1)[0]
    assert "selectSeq" in select_block

    # startBrowserLogin sends username when calling /api/browser-login
    bl_block = js.split("async function startBrowserLogin(", 1)[1].split("async function cancelBrowserLogin", 1)[0]
    assert "username:" in bl_block
