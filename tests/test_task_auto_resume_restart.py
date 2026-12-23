"""Tests for persisting running tasks and auto-resuming them across service restarts."""

import time
from urllib.parse import quote

from fastapi.testclient import TestClient

from dthienha import runtime
from dthienha.auth import LoginError, SessionInfo
from dthienha.engine import TaskStatus
from dthienha.profile import BuildingCityConfig, BuildingPlan, CraftCityConfig, CraftPlan
from dthienha.task_state_store import TaskStateStore
from dthienha.web.app import create_app


class _FakeRestartGW:
    def get_state(self, city_id=None, full_sync=False):
        return {
            "world": {"clock": {"now": 1_000_000}},
            "city": {
                "id": str(city_id or "c1"),
                "title": "Hứa Xương",
                "level": 3,
                "main": True,
                "buildings": [
                    {"type": "court", "copy": 1, "level": 5},
                    {"type": "armory", "copy": 1, "level": 10},
                ],
                "quarter": {"plots": []},
                "works": [],
                "queued": [],
            },
            "colonies": {
                "main": {"id": "c1", "title": "Hứa Xương", "level": 3},
                "cities": [],
            },
            "resources": {"grain": 100_000, "wood": 100_000, "stone": 100_000, "iron": 100_000, "gold": 100_000},
            "services": {
                "technology": {"armorForge": 5},
                "military": {"jobs": [], "workshops": {"armory": []}},
            },
        }

    def district_action(self, *args, **kwargs):
        return {"ok": True}

    def pulse_gifts(self, *args, **kwargs):
        return {"ok": True}

    def claim_stipend(self, *args, **kwargs):
        return {"ok": True}


def _configure_building_and_craft(sess: runtime.AccountSession) -> None:
    prof = sess.profile
    prof.building.interval_seconds = 60
    prof.building.cities["c1"] = BuildingCityConfig(
        enabled=True,
        name="Hứa Xương",
        plans=[BuildingPlan(type="court", copy=1, target_level=20, enabled=True)],
    )
    prof.craft.interval_seconds = 60
    prof.craft.cities["c1"] = CraftCityConfig(
        enabled=True,
        name="Hứa Xương",
        plans=[CraftPlan(gear_id="gear:armor:1", target_count=0, enabled=True)],
    )
    prof.welfare.auto_stipend = False
    prof.welfare.auto_online_gift = False
    sess.save_profile(prof)


def _patch_login_and_gw(monkeypatch, gw_factory=_FakeRestartGW):
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, cookie, **_kw: SessionInfo(user_id="u1", login="quilia", play=True),
    )
    monkeypatch.setattr(
        runtime,
        "get_current_session_expiry_ms",
        lambda *_a, **_kw: int(time.time() * 1000) + 7_200_000,
    )
    monkeypatch.setattr(
        runtime,
        "DThienHaGateway",
        lambda *a, **kw: gw_factory(),
    )


def test_task_state_store_crud_and_corruption_recovery(tmp_path):
    store = TaskStateStore(base_dir=tmp_path)
    assert store.load_tasks("quilia @ S1") == []

    store.add_task("quilia @ S1", "building")
    store.add_task("quilia @ S1", "building")  # deduplicated
    store.add_task("quilia @ S1", "craft")
    assert store.load_tasks("quilia @ S1") == ["building", "craft"]
    assert store.load_tasks("quilia @ S1", allowed=("craft",)) == ["craft"]

    assert store.remove_task("quilia @ S1", "building") is True
    assert store.remove_task("quilia @ S1", "missing") is False
    assert store.load_tasks("quilia @ S1") == ["craft"]

    # Removing last task deletes the account entry
    assert store.remove_task("quilia @ S1", "craft") is True
    assert store.load_tasks("quilia @ S1") == []
    assert store._read_raw()["accounts"] == {}

    store.save_tasks("quilia @ S1", ["research", "welfare", "research"], allowed=("building", "research"))
    assert store.load_tasks("quilia @ S1") == ["research"]
    assert store.delete_account("quilia @ S1") is True
    assert store.delete_account("quilia @ S1") is False

    # Corrupt JSON recovers gracefully
    store.path.write_text("{not valid json", encoding="utf-8")
    assert store.load_tasks("quilia @ S1") == []
    store.add_task("quilia @ S1", "arena")
    assert store.load_tasks("quilia @ S1") == ["arena"]


def test_service_restart_auto_resumes_running_tasks(tmp_path, monkeypatch):
    _patch_login_and_gw(monkeypatch)

    mgr1 = runtime.WorkspaceManager(base_dir=tmp_path)
    sess1 = mgr1.upsert_account("quilia", "S1")
    _configure_building_and_craft(sess1)
    sess1.login(cookie="sid=abc")
    assert sess1.start_task("building") is True
    assert sess1.start_task("craft") is True
    assert mgr1.task_state_store.load_tasks(sess1.key) == ["building", "craft"]
    assert "welfare" not in mgr1.task_state_store.load_tasks(sess1.key)

    # Graceful shutdown must keep persisted tasks intact
    mgr1.stop_all()
    assert mgr1.task_state_store.load_tasks(sess1.key) == ["building", "craft"]

    # Simulate service restart
    mgr2 = runtime.WorkspaceManager(base_dir=tmp_path)
    try:
        res = mgr2.restore_saved_sessions()
        assert res[sess1.key] is True
        sess2 = mgr2.get_session(sess1.key)
        assert sess2 is not None
        assert sess2.engine.is_running("building") is True
        assert sess2.engine.is_running("craft") is True
        assert mgr2.task_state_store.load_tasks(sess2.key) == ["building", "craft"]
    finally:
        mgr2.stop_all()


def test_explicit_stop_task_does_not_restart(tmp_path, monkeypatch):
    _patch_login_and_gw(monkeypatch)

    mgr1 = runtime.WorkspaceManager(base_dir=tmp_path)
    sess1 = mgr1.upsert_account("quilia", "S1")
    _configure_building_and_craft(sess1)
    sess1.login(cookie="sid=abc")
    assert sess1.start_task("building") is True
    assert sess1.start_task("craft") is True
    assert sess1.stop_task("craft") is True
    assert mgr1.task_state_store.load_tasks(sess1.key) == ["building"]
    mgr1.stop_all()

    mgr2 = runtime.WorkspaceManager(base_dir=tmp_path)
    try:
        mgr2.restore_saved_sessions()
        sess2 = mgr2.get_session(sess1.key)
        assert sess2 is not None
        assert sess2.engine.is_running("building") is True
        assert sess2.engine.is_running("craft") is False
    finally:
        mgr2.stop_all()


def test_completed_task_removed_and_does_not_restart(tmp_path, monkeypatch):
    _patch_login_and_gw(monkeypatch)

    mgr1 = runtime.WorkspaceManager(base_dir=tmp_path)
    sess1 = mgr1.upsert_account("quilia", "S1")
    _configure_building_and_craft(sess1)
    sess1.login(cookie="sid=abc")
    assert sess1.start_task("building") is True
    assert mgr1.task_state_store.load_tasks(sess1.key) == ["building"]

    sess1._on_task_status("building", TaskStatus.COMPLETED)
    assert mgr1.task_state_store.load_tasks(sess1.key) == []
    mgr1.stop_all()

    mgr2 = runtime.WorkspaceManager(base_dir=tmp_path)
    try:
        mgr2.restore_saved_sessions()
        sess2 = mgr2.get_session(sess1.key)
        assert sess2 is not None
        assert sess2.engine.is_running("building") is False
    finally:
        mgr2.stop_all()


def test_auto_resume_disabled_prevents_restart_and_clears_stale_state(tmp_path, monkeypatch):
    _patch_login_and_gw(monkeypatch)

    mgr1 = runtime.WorkspaceManager(base_dir=tmp_path)
    sess1 = mgr1.upsert_account("quilia", "S1")
    _configure_building_and_craft(sess1)
    prof = sess1.profile
    prof.session.auto_resume_tasks = False
    sess1.save_profile(prof)
    sess1.login(cookie="sid=abc")
    assert sess1.start_task("building") is True
    mgr1.stop_all()
    assert mgr1.task_state_store.load_tasks(sess1.key) == ["building"]

    mgr2 = runtime.WorkspaceManager(base_dir=tmp_path)
    try:
        mgr2.restore_saved_sessions()
        sess2 = mgr2.get_session(sess1.key)
        assert sess2 is not None
        assert sess2.engine.is_running("building") is False
        assert mgr2.task_state_store.load_tasks(sess2.key) == []
    finally:
        mgr2.stop_all()


def test_logout_and_remove_account_clear_persisted_tasks(tmp_path, monkeypatch):
    _patch_login_and_gw(monkeypatch)

    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    _configure_building_and_craft(sess)
    sess.login(cookie="sid=abc")
    assert sess.start_task("building") is True
    assert mgr.task_state_store.load_tasks(sess.key) == ["building"]

    sess.logout()
    assert mgr.task_state_store.load_tasks(sess.key) == []
    assert sess._resume_tasks == []

    # Also test remove_account directly
    sess.login(cookie="sid=abc2")
    assert sess.start_task("craft") is True
    assert mgr.task_state_store.load_tasks(sess.key) == ["craft"]
    assert mgr.remove_account(sess.key) is True
    assert mgr.task_state_store.load_tasks(sess.key) == []


def test_expired_cookie_on_restart_defers_resume_until_relogin(tmp_path, monkeypatch):
    _patch_login_and_gw(monkeypatch)

    mgr1 = runtime.WorkspaceManager(base_dir=tmp_path)
    sess1 = mgr1.upsert_account("quilia", "S1")
    _configure_building_and_craft(sess1)
    sess1.login(cookie="sid=old")
    assert sess1.start_task("building") is True
    mgr1.stop_all()

    # Restart with expired saved cookie
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, cookie, **_kw: (_ for _ in ()).throw(LoginError("expired", status=401, code="SESSION_EXPIRED"))
        if cookie == "sid=old"
        else SessionInfo(user_id="u1", login="quilia", play=True),
    )

    mgr2 = runtime.WorkspaceManager(base_dir=tmp_path)
    try:
        res = mgr2.restore_saved_sessions()
        assert res[sess1.key] is False
        sess2 = mgr2.get_session(sess1.key)
        assert sess2 is not None
        assert sess2._resume_tasks == ["building"]
        assert mgr2.task_state_store.load_tasks(sess2.key) == ["building"]
        assert sess2.engine.is_running("building") is False

        # Manual re-login resumes deferred task
        sess2.login(cookie="sid=new")
        assert sess2.engine.is_running("building") is True
        assert mgr2.task_state_store.load_tasks(sess2.key) == ["building"]
    finally:
        mgr2.stop_all()


def test_web_app_lifespan_restart_resumes_tasks(tmp_path, monkeypatch):
    _patch_login_and_gw(monkeypatch)

    app1 = create_app(base_dir=tmp_path, allow_no_auth=True)
    with TestClient(app1) as client1:
        mgr1 = app1.state.manager
        sess1 = mgr1.upsert_account("quilia", "S1")
        _configure_building_and_craft(sess1)
        sess1.login(cookie="sid=web")
        enc = quote(sess1.key, safe="")
        resp = client1.post(f"/api/accounts/{enc}/tasks/start", json={"task_id": "building"})
        assert resp.status_code == 200
        assert resp.json()["account"]["tasks"]["building"]["running"] is True

    # Exiting `with TestClient(app1)` triggered lifespan shutdown (`manager.stop_all()`)
    assert TaskStateStore(base_dir=tmp_path).load_tasks("quilia @ S1") == ["building"]

    app2 = create_app(base_dir=tmp_path, allow_no_auth=True)
    with TestClient(app2) as client2:
        deadline = time.monotonic() + 3.0
        running = False
        while time.monotonic() < deadline:
            data = client2.get("/api/accounts").json()["accounts"]
            if data and data[0]["tasks"]["building"]["running"]:
                running = True
                break
            time.sleep(0.05)
        assert running is True
