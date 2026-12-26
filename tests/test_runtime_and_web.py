"""Tests for ProfileStore, SessionCookieStore, CLI parser, GUI labels, and FastAPI Web Dashboard."""

import json
import time
from urllib.parse import quote

from fastapi.testclient import TestClient

from dthienha import cli, runtime
from dthienha.auth import SessionInfo
from dthienha.browser_login import BrowserLoginResult
from dthienha.catalog import (
    ADVISOR_PLAN_OPTIONS,
    BUILDING_LABELS,
    CAMPAIGN_LABELS,
    CIVIC_AID_LABELS,
    FORMATIONS,
    GEAR_LABELS,
    LOG_CHANNEL_LABELS,
    SPEED_BUILD_MODES,
    STAGE_MODES,
    TACTICS,
    TASK_LABELS,
    TECH_LABELS,
    TRAIN_MORALE_GOALS,
    WORKSHOP_LABELS,
)
from dthienha.gui import LabelMapping
from dthienha.profile import (
    BuildingCityConfig,
    BuildingPlan,
    BuildingProfile,
    Profile,
    ProfileStore,
    TechPlan,
    group_building_plans_by_type,
    merge_city_building_plans,
    merge_research_plans,
)
from dthienha.session_store import SessionCookieStore
from dthienha.web.app import create_app


def test_profile_store_roundtrip(tmp_path):
    store = ProfileStore("quilia", "S1", base_dir=tmp_path)
    prof = Profile(username="quilia", server_id="S1")
    prof.building.cities["c1"] = BuildingCityConfig(
        enabled=True,
        plans=[BuildingPlan(type="court", copy=1, target_level=12)],
    )
    prof.research.plans = [TechPlan(subject="logging", target_level=8)]
    prof.thao_phat.camp_id = "raiders"
    prof.thao_phat.retreat_below = 20

    store.save(prof)
    loaded = store.load()
    assert loaded.building.cities["c1"].plans[0].target_level == 12
    assert loaded.research.plans[0].subject == "logging"
    assert loaded.thao_phat.camp_id == "raiders"
    assert loaded.thao_phat.retreat_below == 20


def test_cli_parser_subcommands():
    parser = cli.build_parser()
    for cmd in ("login", "inspect", "build", "research", "craft", "thao-phat", "battle", "arena", "run", "web"):
        args = parser.parse_args([cmd])
        assert args.command == cmd
    args_bl = parser.parse_args(["inspect", "--browser-login"])
    assert args_bl.browser_login is True


def test_cli_authenticate_uses_saved_cookie_store(tmp_path, monkeypatch):
    monkeypatch.setenv("DTHIENHA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DTHIENHA_COOKIE", raising=False)
    monkeypatch.delenv("DTHIENHA_CONNECT_URL", raising=False)
    monkeypatch.delenv("DTHIENHA_PASSWORD", raising=False)

    cli._save_cli_session("quilia", "S1", "sid=saved123")
    monkeypatch.setattr(
        cli,
        "login_with_cookie",
        lambda _s, cookie, **_kw: SessionInfo(user_id="u1", login="quilia", play=True)
        if cookie == "sid=saved123"
        else None,
    )
    args = cli.build_parser().parse_args(["inspect"])
    gw, username, server_id = cli._authenticate(args, {})
    assert username == "quilia"
    assert server_id == "S1"
    assert gw.account_id == "u1"


def test_account_session_persists_restores_and_clears_cookie(tmp_path, monkeypatch):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, cookie, **_kw: SessionInfo(user_id="u1", login="quilia", play=True)
        if "sid=abc" in cookie
        else None,
    )
    info = sess.login(cookie="sid=abc")
    assert info.user_id == "u1"
    assert SessionCookieStore(base_dir=tmp_path).load_cookie("quilia @ S1") == "sid=abc"

    # Tạo manager mới mô phỏng khởi động lại app
    mgr2 = runtime.WorkspaceManager(base_dir=tmp_path)
    sess2 = mgr2.get_session("quilia @ S1")
    assert sess2 is not None
    assert sess2.restore_saved_session() is not None
    assert sess2.logged_in is True

    sess2.logout()
    assert SessionCookieStore(base_dir=tmp_path).load_cookie("quilia @ S1") == ""


def test_gui_label_mapping_roundtrip_all_catalogs():
    for mapping in (
        BUILDING_LABELS,
        TECH_LABELS,
        CAMPAIGN_LABELS,
        STAGE_MODES,
        FORMATIONS,
        TACTICS,
        ADVISOR_PLAN_OPTIONS,
        SPEED_BUILD_MODES,
        CIVIC_AID_LABELS,
        TRAIN_MORALE_GOALS,
        TASK_LABELS,
        LOG_CHANNEL_LABELS,
        WORKSHOP_LABELS,
        GEAR_LABELS,
    ):
        lm = LabelMapping(mapping)
        for key, label in mapping.items():
            assert lm.label_for(key) == label
            assert lm.key_for(label) == key


def test_web_api_accounts_catalogs_and_profile(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)

    assert client.get("/").status_code == 200
    cats = client.get("/api/catalogs").json()
    expected_groups = {
        "buildings",
        "technologies",
        "workshops",
        "gears",
        "gear_order",
        "campaigns",
        "stage_modes",
        "formations",
        "tactics",
        "advisor_plans",
        "speedup_modes",
        "civic_aids",
        "train_morale_goals",
        "tasks",
        "log_channels",
    }
    assert expected_groups.issubset(set(cats.keys()))
    assert cats["tasks"]["craft"] == "Quân giới"
    assert cats["log_channels"]["craft"] == "Quân giới"
    assert len(cats["gear_order"]) == 16
    assert cats["buildings"]["court"] == "Quan Phủ"
    assert cats["stage_modes"]["repeat_cleared"] == "Đánh lại ải đã qua"
    assert cats["civic_aids"]["alms"] == "Phát chẩn"
    assert cats["advisor_plans"]["flood"] == "Thủy công"
    assert cats["tasks"]["thaophat"] == "Thảo phạt"

    res = client.post("/api/accounts", json={"username": "quilia", "server_id": "S1"})
    assert res.status_code == 200
    key = res.json()["account"]["key"]
    enc = quote(key, safe="")

    assert len(client.get("/api/accounts").json()["accounts"]) == 1

    prof = client.get(f"/api/accounts/{enc}/profile").json()["profile"]
    prof["research"]["plans"] = [{"subject": "farming", "target_level": 6, "enabled": True}]
    upd = client.put(f"/api/accounts/{enc}/profile", json=prof)
    assert upd.status_code == 200
    assert upd.json()["profile"]["research"]["plans"][0]["subject"] == "farming"

    assert client.get(f"/api/accounts/{enc}/logs").status_code == 200
    assert client.delete(f"/api/accounts/{enc}").status_code == 200
    assert client.get("/api/accounts").json()["accounts"] == []


def test_web_api_browser_login_quick_and_account_cancel(tmp_path, monkeypatch):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)

    monkeypatch.setattr(
        runtime,
        "login_via_browser",
        lambda **_kw: BrowserLoginResult(
            cookie_header="sid=browser99",
            session_info=SessionInfo(user_id="u77", login="newbie", play=True),
            cookies={"sid": "browser99"},
            browser_path="chrome.exe",
        ),
    )
    monkeypatch.setattr(
        runtime,
        "login_with_cookie",
        lambda _s, _cookie, **_kw: SessionInfo(user_id="u77", login="newbie", play=True),
    )

    start = client.post("/api/browser-login", json={"server_id": "S1"})
    assert start.status_code == 200
    job_id = start.json()["job"]["job_id"]

    job = None
    for _ in range(40):
        poll = client.get(f"/api/browser-login/{job_id}")
        assert poll.status_code == 200
        job = poll.json()["job"]
        if job["state"] != "running":
            break
        time.sleep(0.05)

    assert job is not None
    assert job["state"] == "succeeded"
    assert job["account_key"] == "newbie @ S1"
    assert SessionCookieStore(base_dir=tmp_path).load_cookie("newbie @ S1") == "sid=browser99"

    # Kiểm tra cancel cho tài khoản có sẵn
    def _blocking_login(**kwargs):
        ev = kwargs["cancel_event"]
        ev.wait(timeout=3.0)
        raise runtime.BrowserLoginCancelledError("Đã hủy đăng nhập trình duyệt.")

    monkeypatch.setattr(runtime, "login_via_browser", _blocking_login)
    enc = quote("newbie @ S1", safe="")
    start2 = client.post(f"/api/accounts/{enc}/browser-login")
    assert start2.status_code == 200
    job2_id = start2.json()["job"]["job_id"]
    cancel = client.post(f"/api/browser-login/{job2_id}/cancel")
    assert cancel.status_code == 200
    for _ in range(40):
        poll2 = client.get(f"/api/browser-login/{job2_id}").json()["job"]
        if poll2["state"] != "running":
            assert poll2["state"] == "cancelled"
            break
        time.sleep(0.05)


def test_merge_city_building_plans_non_destructive():
    existing = [
        BuildingPlan(type="homes", copy=1, target_level=18, enabled=True),
        BuildingPlan(type="court", copy=1, target_level=15, enabled=False),
    ]
    live = [
        {"type": "court", "copy": 1, "level": 8},
        {"type": "homes", "copy": 1, "level": 12},
        {"type": "homes", "copy": 101, "level": 14},  # vượt default 10 -> target = 14
        {"type": "barracks", "copy": 1, "level": 3},  # dưới default 10 -> target = 10
    ]
    merged = merge_city_building_plans(existing, live, default_target=10)
    assert [(p.type, p.copy, p.target_level, p.enabled) for p in merged] == [
        ("homes", 1, 18, True),
        ("court", 1, 15, False),
        ("homes", 101, 14, False),
        ("barracks", 1, 10, False),
    ]


def test_merge_research_plans_all_21_techs():
    existing = [
        TechPlan(subject="logging", target_level=22, enabled=True),
        TechPlan(subject="unknown_tech", target_level=99, enabled=True),
        TechPlan(subject="farming", target_level=16, enabled=True),
    ]
    merged = merge_research_plans(existing, default_target=12)
    assert len(merged) == len(TECH_LABELS) == 21
    assert merged[0] == TechPlan(subject="logging", target_level=22, enabled=True)
    assert merged[1] == TechPlan(subject="farming", target_level=16, enabled=True)
    assert all(not p.enabled and p.target_level == 12 for p in merged[2:])


def test_group_building_plans_by_type_preserves_order():
    plans = [
        BuildingPlan(type="court", copy=1, target_level=10),
        BuildingPlan(type="homes", copy=1, target_level=10),
        BuildingPlan(type="barracks", copy=1, target_level=10),
        BuildingPlan(type="homes", copy=101, target_level=12),
    ]
    grouped = group_building_plans_by_type(plans)
    assert [t for t, _ in grouped] == ["court", "homes", "barracks"]
    assert [p.copy for p in grouped[1][1]] == [1, 101]


def test_account_session_sync_buildings_and_technologies_multi_city(tmp_path):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    sess.logged_in = True
    # Thiết lập sẵn quy hoạch cũ cho thành c2 để kiểm tra không bị xóa khi sync c1
    sess.profile.building.cities["c2"] = BuildingCityConfig(
        enabled=True,
        name="Thành Phụ",
        plans=[BuildingPlan(type="wall", copy=1, target_level=20, enabled=True)],
    )
    sess.profile.building.cities["c1"] = BuildingCityConfig(
        enabled=True,
        name="Thành Chính",
        plans=[BuildingPlan(type="court", copy=1, target_level=19, enabled=True)],
    )

    class _FakeGateway:
        def get_state(self, city_id=None, full_sync=False):
            return {
                "city": {
                    "id": city_id or "c1",
                    "title": "Lạc Dương",
                    "level": 5,
                    "main": True,
                    "buildings": [
                        {"type": "court", "copy": 1, "level": 6},
                        {"type": "homes", "copy": 1, "level": 4},
                    ],
                    "quarter": {
                        "plots": [
                            {"id": 1, "type": "homes", "level": 3},  # copy = 101
                        ]
                    },
                },
                "colonies": {
                    "main": {"id": "c1", "title": "Lạc Dương", "level": 5},
                    "cities": [{"id": "c2", "title": "Hứa Xương", "level": 3}],
                },
                "services": {
                    "technology": {"logging": 5, "farming": 2},
                    "learned": {"logging": 5, "farming": 2},
                    "research": [],
                    "researchSlots": 2,
                    "military": {"armies": []},
                    "missions": {"camps": {}},
                },
                "resources": {"grain": 1000},
                "lord": {"funds": {"coin": 50}},
            }

    sess.gateway = _FakeGateway()
    res_b = sess.sync_city_buildings("c1")
    assert res_b["city_id"] == "c1"
    c1_plans = sess.profile.building.cities["c1"].plans
    assert [(p.type, p.copy, p.target_level, p.enabled) for p in c1_plans] == [
        ("court", 1, 19, True),
        ("homes", 1, 10, False),
        ("homes", 101, 10, False),
    ]
    assert res_b["state"]["building_levels"]["homes:101"] == 3
    # Thành c2 phải còn nguyên kế hoạch và được cập nhật tên mới
    assert sess.profile.building.cities["c2"].name == "Hứa Xương"
    assert sess.profile.building.cities["c2"].plans[0] == BuildingPlan(type="wall", copy=1, target_level=20, enabled=True)

    res_t = sess.sync_technologies()
    assert len(sess.profile.research.plans) == 21
    assert res_t["state"]["tech_levels"]["logging"] == 5

    # Kiểm tra clear_logs theo kênh
    sess._append_log("building", "log xây")
    sess._append_log("thaophat", "log thảo phạt")
    sess.clear_logs(channel="thaophat")
    assert sess.get_logs(channel="thaophat") == []
    assert len(sess.get_logs(channel="building")) == 1


def test_web_api_sync_export_clear_logs_and_no_global_start_all(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)

    html = client.get("/").text
    assert "btn-start-all" not in html
    assert "btn-stop-all" not in html
    assert "Nội Chính &amp; Nghiên Cứu" in html
    assert "Thảo Phạt" in html
    assert "Lôi Đài" in html
    assert 'class="tab-btn hidden" data-tab="overview" type="button" hidden' in html
    assert "Nhật ký" in html

    acc = client.post("/api/accounts", json={"username": "quilia", "server_id": "S1"}).json()["account"]
    key = acc["key"]
    enc = quote(key, safe="")
    sess = app.state.manager.get_session(key)
    sess.logged_in = True

    class _FakeGateway:
        def get_state(self, city_id=None, full_sync=False):
            return {
                "city": {
                    "id": "c1",
                    "title": "Lạc Dương",
                    "level": 4,
                    "main": True,
                    "buildings": [{"type": "court", "copy": 1, "level": 4}],
                },
                "services": {
                    "technology": {"logging": 3},
                    "learned": {"logging": 3},
                    "research": [],
                    "military": {"armies": []},
                    "missions": {"camps": {}},
                },
                "resources": {},
            }

    sess.gateway = _FakeGateway()

    sb = client.post(f"/api/accounts/{enc}/sync/buildings", json={"city_id": "c1"})
    assert sb.status_code == 200
    assert sb.json()["state"]["building_levels"]["court:1"] == 4

    st = client.post(f"/api/accounts/{enc}/sync/technologies", json={})
    assert st.status_code == 200
    assert len(st.json()["profile"]["research"]["plans"]) == 21

    exp = client.get(f"/api/accounts/{enc}/profile/export")
    assert exp.status_code == 200
    assert "attachment;" in exp.headers.get("content-disposition", "")
    assert exp.json()["username"] == "quilia"

    sess._append_log("thaophat", "hello")
    clr = client.post(f"/api/accounts/{enc}/logs/clear", json={"channel": "thaophat"})
    assert clr.status_code == 200
    assert sess.get_logs(channel="thaophat") == []


def test_building_profile_drops_empty_main_placeholder_on_load():
    bp = BuildingProfile.from_dict(
        {
            "cities": {
                "main": {"enabled": False, "name": "", "plans": []},
                "c1": {"enabled": True, "name": "Châu", "plans": []},
            }
        }
    )
    assert "main" not in bp.cities
    assert "c1" in bp.cities

    bp_with_plans = BuildingProfile.from_dict(
        {
            "cities": {
                "main": {
                    "enabled": True,
                    "name": "",
                    "plans": [{"type": "homes", "copy": 1, "target_level": 15, "enabled": True}],
                }
            }
        }
    )
    assert "main" in bp_with_plans.cities
    assert bp_with_plans.cities["main"].plans[0].target_level == 15


def test_profile_battle_inherits_legacy_thao_phat_tactics():
    prof = Profile.from_dict(
        {
            "username": "quilia",
            "server_id": "S1",
            "thao_phat": {
                "formation": "cau",
                "tactic": "assault",
                "use_advisor_plan": "flood",
                "retreat_below": 25,
                "auto_counter_formation": False,
            },
        }
    )
    assert prof.battle.target_mode == "spread"
    assert prof.battle.formation == "cau"
    assert prof.battle.tactic == "assault"
    assert prof.battle.use_advisor_plan == "flood"
    assert prof.battle.retreat_below == 25
    assert prof.battle.auto_counter_formation is False


def test_cli_battle_subcommand_and_target_mode_flag():
    parser = cli.build_parser()
    args_bt = parser.parse_args(["battle", "--target-mode", "focus_strongest", "--once"])
    assert args_bt.command == "battle"
    assert args_bt.target_mode == "focus_strongest"
    assert args_bt.once is True

    args_tp = parser.parse_args(["thao-phat", "--target-mode", "spread"])
    assert args_tp.target_mode == "spread"


def test_web_api_battles_and_shared_tactics(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)

    html = client.get("/").text
    assert "Chiến Trường" in html

    cats = client.get("/api/catalogs").json()
    assert "target_modes" in cats
    assert cats["target_modes"]["spread"] == "Phân bổ đồng đều"
    assert "battle_phases" in cats
    assert cats["tasks"]["battle"] == "Chiến trường"

    acc = client.post("/api/accounts", json={"username": "quilia", "server_id": "S1"}).json()["account"]
    key = acc["key"]
    enc = quote(key, safe="")
    sess = app.state.manager.get_session(key)
    sess.logged_in = True

    run = {
        "command": "r-web-1",
        "owner": "c1",
        "camp": "grass-bandits",
        "level": 2,
        "arrived": 500,
        "battle": {
            "version": 3,
            "marching": False,
            "roundStart": 900,
            "endsAt": 5000,
            "rounds": [],
            "armies": [
                {"id": "a1", "side": "ally", "status": "ready", "units": 1000, "formation": "truy"},
                {"id": "f1", "side": "foe", "status": "ready", "units": 900, "formation": "hac-duc"},
            ],
        },
    }
    sent_orders = []

    class _FakeGW:
        def get_state(self, city_id=None, full_sync=False):
            return {
                "world": {"clock": {"now": 1000}},
                "city": {"id": "c1"},
                "services": {"missions": {"active": run, "additional": []}},
            }

        def get_campaign_battle(self, run_id, owner_city_id=None):
            return {"run": run, "at": 1000}

        def send_campaign_order(self, run_id, round_num, formation, tactic, **kwargs):
            sent_orders.append((run_id, formation, kwargs))
            return {"ok": True}

    sess.gateway = _FakeGW()

    res = client.get(f"/api/accounts/{enc}/battles")
    assert res.status_code == 200
    body = res.json()
    assert len(body["runs"]) == 1
    assert body["selected"]["allies"][0]["planned_formation"] == "cau"
    assert body["selected"]["allies"][0]["matchup_label"] == "✅ Khắc chế"

    ch = client.post(f"/api/accounts/{enc}/battles/r-web-1/formation", json={"formation": "ngu-lan"})
    assert ch.status_code == 200
    assert ch.json()["updated"] == 1
    assert sent_orders[0][1] == "ngu-lan"

    rt = client.post(f"/api/accounts/{enc}/battles/r-web-1/retreat")
    assert rt.status_code == 200
    assert rt.json()["action"] == "retreat_ordered"
    assert sent_orders[-1][2]["retreat_all"] is True


def test_sync_city_buildings_removes_and_migrates_legacy_main_placeholder(tmp_path):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    sess.logged_in = True
    sess.profile.building.cities["main"] = BuildingCityConfig(
        enabled=True,
        name="",
        plans=[BuildingPlan(type="homes", copy=1, target_level=15, enabled=True)],
    )
    received_city_ids = []

    class _FakeGateway:
        def get_state(self, city_id=None, full_sync=False):
            received_city_ids.append(city_id)
            return {
                "city": {
                    "id": "c1",
                    "title": "Châu",
                    "level": 5,
                    "main": True,
                    "buildings": [
                        {"type": "court", "copy": 1, "level": 5},
                        {"type": "homes", "copy": 1, "level": 8},
                    ],
                },
                "colonies": {
                    "main": {"id": "c1", "title": "Châu", "level": 5},
                    "cities": [{"id": "c2", "title": "Đồn", "level": 2}],
                },
                "services": {
                    "technology": {},
                    "learned": {},
                    "research": [],
                    "military": {"armies": []},
                    "missions": {"camps": {}},
                },
                "resources": {},
            }

    sess.gateway = _FakeGateway()
    res = sess.sync_city_buildings("main")

    assert received_city_ids == [None]
    assert "main" not in sess.profile.building.cities
    assert "main" not in res["profile"]["building"]["cities"]
    c1_cfg = sess.profile.building.cities["c1"]
    assert c1_cfg.enabled is True
    assert any(p.type == "homes" and p.copy == 1 and p.target_level == 15 and p.enabled for p in c1_cfg.plans)


def test_web_api_manual_train_morale_and_min_morale_profile(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)

    acc = client.post("/api/accounts", json={"username": "quilia", "server_id": "S1"}).json()["account"]
    key = acc["key"]
    enc = quote(key, safe="")
    sess = app.state.manager.get_session(key)
    sess.logged_in = True

    calls = []

    class _FakeGateway:
        def get_state(self, city_id=None, full_sync=False):
            return {
                "world": {"clock": {"now": 1000}},
                "resources": {"grain": 50000},
                "city": {
                    "id": "c1",
                    "title": "Lạc Dương",
                    "level": 5,
                    "main": True,
                    "buildings": [{"type": "barracks", "copy": 1, "level": 1}],
                },
                "services": {
                    "technology": {},
                    "learned": {},
                    "research": [],
                    "military": {
                        "jobs": [],
                        "armies": [
                            {
                                "id": "a1",
                                "officerTitle": "Quan Vũ",
                                "status": "idle",
                                "units": 100,
                                "people": 100,
                                "morale": 75,
                                "quickTraining": 0,
                                "combatReady": True,
                            }
                        ],
                    },
                    "missions": {"camps": {}},
                },
            }

        def district_action(self, action, target="", option="", **kwargs):
            calls.append((action, target, option))
            return {"ok": True}

    sess.gateway = _FakeGateway()

    # Profile round-trip for min_morale
    prof = client.get(f"/api/accounts/{enc}/profile").json()["profile"]
    prof["thao_phat"]["min_morale"] = 60
    prof["thao_phat"]["train_morale_goal"] = 100
    saved = client.put(f"/api/accounts/{enc}/profile", json=prof)
    assert saved.status_code == 200
    assert saved.json()["profile"]["thao_phat"]["min_morale"] == 60
    assert client.get(f"/api/accounts/{enc}/profile").json()["profile"]["thao_phat"]["min_morale"] == 60

    # Empty army_ids returns 400
    bad = client.post(f"/api/accounts/{enc}/thaophat/train-morale", json={"army_ids": []})
    assert bad.status_code == 400
    assert calls == []

    # Manual train sends train-army toward 100 even when morale=75 >= min_morale=60
    ok_100 = client.post(
        f"/api/accounts/{enc}/thaophat/train-morale",
        json={"army_ids": ["a1"], "train_morale_goal": 100},
    )
    assert ok_100.status_code == 200
    assert len(ok_100.json()["started"]) == 1
    assert calls[-1] == ("train-army", "a1", "1~100~1~0")
    logs = client.get(f"/api/accounts/{enc}/logs?channel=thaophat").json()["logs"]
    assert any("Quan Vũ" in l["message"] for l in logs)

    # Manual train with goal=0 sends 1-round training
    ok_one = client.post(
        f"/api/accounts/{enc}/thaophat/train-morale",
        json={"army_ids": ["a1"], "train_morale_goal": 0},
    )
    assert ok_one.status_code == 200
    assert len(ok_one.json()["started"]) == 1
    assert calls[-1] == ("train-army", "a1", "1~0~1~0")


def test_web_api_arena_lifecycle_and_profile(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)

    catalogs = client.get("/api/catalogs").json()
    assert "arena" in catalogs["tasks"]
    assert "arena" in catalogs["log_channels"]
    assert "arena_gears" in catalogs

    acc = client.post("/api/accounts", json={"username": "quilia", "server_id": "S1"}).json()["account"]
    key = acc["key"]
    enc = quote(key, safe="")
    sess = app.state.manager.get_session(key)
    sess.logged_in = True

    arena_state = {
        "phase": "open",
        "start": 1797944400000,
        "open": 1797926400000,
        "close": 1797943800000,
        "now": 1797930000000,
        "count": 3,
        "cancelled": False,
        "mine": None,
        "officers": [
            {"id": "w1", "title": "Triệu Vân", "kind": "Võ", "level": 45, "quality": 5, "hp": 1200},
            {"id": "s1", "title": "Chu Du", "kind": "Văn", "level": 42, "quality": 5, "hp": 900},
        ],
    }

    class _FakeArenaGW:
        def get_arena(self, *, history="podium", city_id=None):
            return arena_state

        def arena_action(self, action, *, start, payload=None, revision=None, city_id=None, command=None):
            nonlocal arena_state
            if action == "join":
                arena_state = {
                    **arena_state,
                    "count": arena_state["count"] + 1,
                    "mine": {
                        "id": "e1",
                        "revision": 1,
                        "commander": {"id": payload["warrior"], "title": "Triệu Vân"},
                        "advisor": {"id": payload["scholar"], "title": "Chu Du"},
                        "lineup": {
                            "formation": "truy",
                            "tactic": "balanced",
                            "defaultPlan": "",
                            "groups": [{"kind": "infantry", "count": 10000, "gear": [None, None, None]}],
                        },
                    },
                }
            elif action == "save":
                arena_state = {
                    **arena_state,
                    "mine": {**arena_state["mine"], "revision": int(revision or 0) + 1, "lineup": payload["lineup"]},
                }
            elif action == "withdraw":
                arena_state = {**arena_state, "mine": None, "count": max(0, arena_state["count"] - 1)}
            return arena_state

    sess.gateway = _FakeArenaGW()

    prof = client.get(f"/api/accounts/{enc}/profile").json()["profile"]
    prof["arena"]["warrior_id"] = "w1"
    prof["arena"]["scholar_id"] = "s1"
    prof["arena"]["formation"] = "ngu-lan"
    prof["arena"]["tactic"] = "duel"
    prof["arena"]["groups"] = [
        {"kind": "infantry", "count": 6000, "gear": ["gear:armor:5", "gear:mount:5", None]},
        {"kind": "archery", "count": 4000, "gear": ["gear:weapon:5", None, None]},
    ]
    put = client.put(f"/api/accounts/{enc}/profile", json=prof)
    assert put.status_code == 200
    assert put.json()["profile"]["arena"]["formation"] == "ngu-lan"

    g = client.get(f"/api/accounts/{enc}/arena")
    assert g.status_code == 200
    assert len(g.json()["arena"]["warriors"]) == 1
    assert len(g.json()["arena"]["scholars"]) == 1

    j = client.post(f"/api/accounts/{enc}/arena/join", json={"warrior_id": "w1", "scholar_id": "s1"})
    assert j.status_code == 200
    assert j.json()["arena"]["registered"] is True
    assert j.json()["arena"]["mine"]["lineup_synced"] is True

    s = client.post(f"/api/accounts/{enc}/arena/save", json={})
    assert s.status_code == 200
    assert s.json()["arena"]["mine"]["revision"] == 3

    w = client.post(f"/api/accounts/{enc}/arena/withdraw", json={})
    assert w.status_code == 200
    assert w.json()["arena"]["registered"] is False


def test_web_craft_sync_manual_start_cancel_and_task(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)
    mgr = app.state.manager
    sess = mgr.upsert_account("crafter", "S1")
    sess.logged_in = True
    enc = quote(sess.key, safe="")

    class _FakeCraftGW:
        def __init__(self):
            self.calls = []
            self.jobs = []

        def get_state(self, city_id=None, full_sync=False):
            return {
                "world": {"clock": {"now": 1_000_000}},
                "city": {
                    "id": "c1",
                    "title": "Hứa Xương",
                    "level": 3,
                    "main": True,
                    "buildings": [
                        {"type": "armory", "copy": 1, "level": 16},
                        {"type": "stables", "copy": 1, "level": 10},
                    ],
                    "quarter": {"plots": []},
                    "works": [],
                    "queued": [],
                },
                "colonies": {"main": {"id": "c1", "title": "Hứa Xương", "level": 3}, "cities": []},
                "resources": {"grain": 50_000, "wood": 50_000, "stone": 50_000, "iron": 50_000, "gold": 50_000},
                "services": {
                    "technology": {"armorForge": 16},
                    "military": {
                        "jobs": list(self.jobs),
                        "workshops": {
                            "armory": [{"id": "gear:armor:1", "type": "armor", "tier": 1, "count": 200}],
                            "stables": [{"id": "gear:core:1", "type": "core", "tier": 1, "count": 5}],
                        },
                    },
                },
            }

        def district_action(self, action, target="", option="", city_id=None, command=None):
            self.calls.append((action, target, option, city_id))
            if action == "craft":
                self.jobs = [
                    {
                        "workshop": target,
                        "copy": 1,
                        "item": "gear:core:1" if target == "stables" else "gear:armor:1",
                        "label": "Lõi Công thành xa" if target == "stables" else "Bì Giáp",
                        "amount": 5,
                        "due": 1_060_000,
                        "command": "craft-cmd-1",
                    }
                ]
            elif action == "cancel-military":
                self.jobs = []
            return {"ok": True}

    gw = _FakeCraftGW()
    sess.gateway = gw

    sync_res = client.post(f"/api/accounts/{enc}/sync/craft", json={"city_id": "c1"})
    assert sync_res.status_code == 200
    body = sync_res.json()
    assert body["city_id"] == "c1"
    assert len(body["profile"]["craft"]["cities"]["c1"]["plans"]) == 16
    assert body["state"]["gear_stock"]["gear:armor:1"] == 200
    assert len(body["state"]["workshops"]) == 2
    g_map = {g["id"]: g for g in body["state"]["gear_status"]}
    assert g_map["gear:armor:1"]["can_craft_now"] is True
    assert g_map["gear:armor:5"]["can_craft_now"] is False

    # Kiểm tra các cờ CLI mới
    parser = cli.build_parser()
    parsed = parser.parse_args(["craft", "--gear", "gear:core:1", "--craft-now", "5", "--no-even", "--no-keep-monitoring"])
    assert parsed.craft_now == 5
    assert parsed.no_even is True
    assert parsed.no_keep_monitoring is True
    parsed_cancel = parser.parse_args(["craft", "--cancel", "cmd-1"])
    assert parsed_cancel.cancel == "cmd-1"

    start_res = client.post(
        f"/api/accounts/{enc}/craft/start",
        json={"gear_id": "gear:core:1", "quantity": 5, "city_id": "c1"},
    )
    assert start_res.status_code == 200
    assert start_res.json()["crafted"]["quantity"] == 5
    assert gw.calls[-1] == ("craft", "stables", "core~1~5~1", "c1")
    assert len(start_res.json()["state"]["craft_jobs"]) == 1

    cancel_res = client.post(
        f"/api/accounts/{enc}/craft/cancel",
        json={"command": "craft-cmd-1", "city_id": "c1"},
    )
    assert cancel_res.status_code == 200
    assert gw.calls[-1] == ("cancel-military", "craft-cmd-1", "craft", "c1")
    assert cancel_res.json()["state"]["craft_jobs"] == []

    # Bật 1 kế hoạch và khởi chạy tác vụ nền craft
    prof = client.get(f"/api/accounts/{enc}/profile").json()["profile"]
    prof["craft"]["cities"]["c1"]["enabled"] = True
    prof["craft"]["cities"]["c1"]["plans"][0]["enabled"] = True
    prof["craft"]["cities"]["c1"]["plans"][0]["target_count"] = 250
    assert client.put(f"/api/accounts/{enc}/profile", json=prof).status_code == 200

    t_start = client.post(f"/api/accounts/{enc}/tasks/start", json={"task_id": "craft"})
    assert t_start.status_code == 200
    assert t_start.json()["started"] is True
    deadline = time.time() + 3.0
    while time.time() < deadline and not any(c[0] == "craft" and c[1] == "armory" for c in gw.calls):
        time.sleep(0.05)
    client.post(f"/api/accounts/{enc}/tasks/stop", json={"task_id": "craft"})
    assert any(c[0] == "craft" and c[1] == "armory" for c in gw.calls)






def test_thao_phat_profile_military_roundtrip_and_cli_army_parser(tmp_path):
    store = ProfileStore("inti25", "S1", base_dir=tmp_path)
    prof = Profile(username="inti25", server_id="S1")
    prof.thao_phat.auto_refill = True
    prof.thao_phat.allow_partial_refill = True
    prof.thao_phat.auto_balance = True
    prof.thao_phat.auto_recruit = True
    prof.thao_phat.recruit_reserve_pop = 250
    prof.thao_phat.recruit_reserve_gold = 10000
    prof.thao_phat.squad_targets = {
        "a1": {"infantry": 500, "archery": 300, "cavalry": 0, "siege": 2},
        "empty": {"infantry": 0, "archery": 0, "cavalry": 0, "siege": 0},
    }
    store.save(prof)
    loaded = store.load()
    assert loaded.thao_phat.auto_refill is True
    assert loaded.thao_phat.allow_partial_refill is True
    assert loaded.thao_phat.auto_balance is True
    assert loaded.thao_phat.auto_recruit is True
    assert loaded.thao_phat.recruit_reserve_pop == 250
    assert loaded.thao_phat.recruit_reserve_gold == 10000
    assert loaded.thao_phat.squad_targets == {
        "a1": {"infantry": 500, "archery": 300, "cavalry": 0, "siege": 2}
    }

    parser = cli.build_parser()
    args_army = parser.parse_args(["army", "--action", "save", "--officer", "vo1", "--infantry", "100", "--siege", "2", "--select"])
    assert args_army.command == "army"
    assert args_army.action == "save"
    assert args_army.siege == 2
    assert args_army.select is True

    args_tp = parser.parse_args([
        "thao-phat",
        "--auto-refill",
        "--allow-partial-refill",
        "--auto-balance",
        "--auto-recruit",
        "--reserve-pop", "100",
        "--reserve-gold", "5000",
        "--snapshot-targets",
    ])
    assert args_tp.auto_refill is True
    assert args_tp.auto_balance is True
    assert args_tp.reserve_pop == 100
    assert args_tp.snapshot_targets is True


def test_web_military_endpoints_and_runtime_prune(tmp_path):
    class _MockMilGateway:
        def __init__(self):
            self.calls = []
            self.state = {
                "city": {"id": "c1", "title": "Càn", "level": 2, "available": 500, "buildings": [{"type": "barracks", "copy": 1, "level": 5}]},
                "resources": {"grain": 5000, "wood": 0, "stone": 0, "iron": 0, "gold": 50000},
                "lord": {"funds": {"coin": 100}},
                "services": {
                    "technology": {"leadership": 1},
                    "military": {
                        "armyLimit": 4,
                        "jobs": [],
                        "recruits": [{"id": "infantry", "name": "Bộ binh", "count": 500}],
                        "availableUnits": [{"copy": 1, "units": [{"id": "infantry_1", "name": "Bộ binh", "type": "infantry", "population": 1, "price": {"gold": 50}}]}],
                        "workshops": {"armory": [{"id": "gear:armor:1", "type": "armor", "tier": 1, "label": "Bì Giáp", "count": 200}]},
                        "officers": [
                            {"id": "vo1", "title": "Quan Vũ", "kind": "Võ", "level": 10, "quality": 5},
                            {"id": "vo2", "title": "Trương Phi", "kind": "Võ", "level": 10, "quality": 5},
                        ],
                        "armies": [
                            {
                                "id": "a1",
                                "officer": "vo1",
                                "officerTitle": "Quan Vũ",
                                "status": "idle",
                                "stationed": True,
                                "units": 100,
                                "load": 100,
                                "capacity": 2000,
                                "morale": 80,
                                "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": [None, None, None]}],
                            },
                            {
                                "id": "a2",
                                "officer": "vo2",
                                "officerTitle": "Trương Phi",
                                "status": "idle",
                                "stationed": True,
                                "units": 40,
                                "load": 40,
                                "capacity": 2000,
                                "morale": 80,
                                "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 40, "gear": [None, None, None]}],
                            },
                        ],
                    },
                    "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
                },
            }

        def get_state(self, city_id=None, **kwargs):
            return self.state

        def district_action(self, action, target="", option="", **kwargs):
            self.calls.append((action, target, option))
            return {"ok": True}

    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    sess.logged_in = True
    gw = _MockMilGateway()
    sess.gateway = gw
    sess.profile.thao_phat.army_ids = ["a1", "a2"]

    app = create_app(base_dir=tmp_path, manager=mgr, allow_no_auth=True)
    client = TestClient(app)
    enc = quote(sess.key, safe="")

    r = client.get(f"/api/accounts/{enc}/military")
    assert r.status_code == 200
    assert r.json()["military"]["army_limit"] == 4

    r = client.post(f"/api/accounts/{enc}/thaophat/snapshot-targets", json={"army_ids": ["a1", "a2"]})
    assert r.status_code == 200
    assert sess.profile.thao_phat.squad_targets["a1"]["infantry"] == 100

    r = client.post(f"/api/accounts/{enc}/thaophat/balance", json={"army_ids": ["a1", "a2"]})
    assert r.status_code == 200
    assert len(r.json()["transfers"]) == 1
    assert gw.calls[-1][0] == "transfer-troops"

    r = client.post(f"/api/accounts/{enc}/military/equip", json={"army_id": "a1", "unit_gears": [{"unit": "infantry_1", "gear": ["gear:armor:1", None, None]}]})
    assert r.status_code == 200
    assert gw.calls[-1][0] == "equip"

    r = client.post(f"/api/accounts/{enc}/military/recruit", json={"unit_id": "infantry_1", "quantity": 10})
    assert r.status_code == 200
    assert gw.calls[-1] == ("recruit-troops", "infantry_1", "1~10")

    r = client.post(f"/api/accounts/{enc}/military/save-army", json={"army_id": "a1", "officer_id": "vo1", "units": {"infantry": 120}})
    assert r.status_code == 200
    assert sess.profile.thao_phat.squad_targets["a1"]["infantry"] == 120

    r = client.post(f"/api/accounts/{enc}/military/release-army", json={"army_id": "a1"})
    assert r.status_code == 200
    assert "a1" not in sess.profile.thao_phat.army_ids
    assert "a1" not in sess.profile.thao_phat.squad_targets

    # Verify catalogs include welfare & refill_modes, and apply-shared endpoint works
    cats = client.get("/api/catalogs").json()
    assert cats["tasks"]["welfare"] == "Phúc lợi"
    assert cats["refill_modes"] == {"per_squad": "Theo từng đội", "shared": "Biên chế chung"}

    gw.state["services"]["military"]["recruits"] = [
        {"id": "infantry", "name": "Bộ binh", "count": 500},
        {"id": "cavalry", "name": "Kỵ binh", "count": 500},
        {"id": "archery", "name": "Cung thủ", "count": 500},
    ]
    r_sh = client.post(
        f"/api/accounts/{enc}/thaophat/apply-shared",
        json={"army_ids": ["a2"], "shared_targets": {"infantry": 100, "cavalry": 50, "archery": 50}},
    )
    assert r_sh.status_code == 200
    assert len(r_sh.json()["refilled"]) == 1
    assert gw.calls[-1][0] == "save-army"
    assert gw.calls[-1][1] == "a2"

    # Mixed idle + busy squad: skipped busy squad MUST still be logged in thaophat logs
    gw.state["services"]["military"]["armies"].append(
        {
            "id": "a_busy",
            "officer": "vo3",
            "officerTitle": "Triệu Vân",
            "status": "training",
            "stationed": True,
            "units": 20,
            "load": 20,
            "capacity": 2000,
            "morale": 40,
            "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 20, "gear": [None, None, None]}],
        }
    )
    sess.clear_logs("thaophat")
    r_mix = client.post(
        f"/api/accounts/{enc}/thaophat/apply-shared",
        json={"army_ids": ["a2", "a_busy"], "shared_targets": {"infantry": 200, "cavalry": 50, "archery": 50}},
    )
    assert r_mix.status_code == 200
    assert len(r_mix.json()["refilled"]) == 1
    tp_logs = " ".join(item["message"] for item in sess.get_logs(channel="thaophat"))
    assert "Triệu Vân" in tp_logs
    assert "đang luyện sĩ khí" in tp_logs


def test_manual_apply_shared_balances_first_when_auto_balance_enabled(tmp_path):
    class _StatefulMilGateway:
        def __init__(self):
            self.calls = []
            self.state = {}
            self.reset_armies(100, 40)

        def reset_armies(self, a1_cnt: int, a2_cnt: int):
            self.calls.clear()
            self.state = {
                "city": {"id": "c1", "title": "Càn", "level": 2, "available": 500, "buildings": [{"type": "barracks", "copy": 1, "level": 5}]},
                "resources": {"grain": 5000, "wood": 0, "stone": 0, "iron": 0, "gold": 50000},
                "lord": {"funds": {"coin": 100}},
                "services": {
                    "technology": {"leadership": 1},
                    "military": {
                        "armyLimit": 4,
                        "jobs": [],
                        "recruits": [{"id": "infantry", "name": "Bộ binh", "count": 500}],
                        "availableUnits": [{"copy": 1, "units": [{"id": "infantry_1", "name": "Bộ binh", "type": "infantry", "population": 1, "price": {"gold": 50}}]}],
                        "workshops": {},
                        "officers": [
                            {"id": "vo1", "title": "Quan Vũ", "kind": "Võ", "level": 10, "quality": 5},
                            {"id": "vo2", "title": "Trương Phi", "kind": "Võ", "level": 10, "quality": 5},
                        ],
                        "armies": [
                            {
                                "id": "a1",
                                "officer": "vo1",
                                "officerTitle": "Quan Vũ",
                                "status": "idle",
                                "stationed": True,
                                "units": a1_cnt,
                                "load": a1_cnt,
                                "capacity": 2000,
                                "morale": 80,
                                "groups": [{"unit": "infantry_1", "kind": "infantry", "count": a1_cnt, "gear": [None, None, None]}],
                            },
                            {
                                "id": "a2",
                                "officer": "vo2",
                                "officerTitle": "Trương Phi",
                                "status": "idle",
                                "stationed": True,
                                "units": a2_cnt,
                                "load": a2_cnt,
                                "capacity": 2000,
                                "morale": 80,
                                "groups": [{"unit": "infantry_1", "kind": "infantry", "count": a2_cnt, "gear": [None, None, None]}],
                            },
                        ],
                    },
                    "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
                },
            }

        def get_state(self, city_id=None, **kwargs):
            return self.state

        def district_action(self, action, target="", option="", **kwargs):
            self.calls.append((action, target, option))
            if action == "transfer-troops":
                to_id, fam, qty, _rel = json.loads(option)
                armies = {a["id"]: a for a in self.state["services"]["military"]["armies"]}
                src = armies[target]
                dst = armies[to_id]
                src["units"] -= qty
                src["load"] -= qty
                src["groups"][0]["count"] -= qty
                dst["units"] += qty
                dst["load"] += qty
                dst["groups"][0]["count"] += qty
            return {"ok": True}

    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    sess.logged_in = True
    gw = _StatefulMilGateway()
    sess.gateway = gw
    sess.profile.thao_phat.army_ids = ["a1", "a2"]
    sess.profile.thao_phat.auto_balance = True

    app = create_app(base_dir=tmp_path, manager=mgr, allow_no_auth=True)
    client = TestClient(app)
    enc = quote(sess.key, safe="")

    # Case 1: auto_balance=True, target=100 -> balances 100/40 to 70/70 first, then refills +30 each
    r = client.post(
        f"/api/accounts/{enc}/thaophat/apply-shared",
        json={"army_ids": ["a1", "a2"], "shared_targets": {"infantry": 100}},
    )
    assert r.status_code == 200
    body = r.json()
    assert len(body["transfers"]) == 1
    assert gw.calls[0][0] == "transfer-troops"
    save_calls = [c for c in gw.calls if c[0] == "save-army"]
    assert [c[1] for c in save_calls] == ["a1", "a2"]
    assert body["refilled"][0]["added"] == {"infantry": 30}
    assert body["refilled"][1]["added"] == {"infantry": 30}

    # Case 2: auto_balance=True, target=70 -> balances 100/40 to 70/70, zero save-army calls
    gw.reset_armies(100, 40)
    r2 = client.post(
        f"/api/accounts/{enc}/thaophat/apply-shared",
        json={"army_ids": ["a1", "a2"], "shared_targets": {"infantry": 70}},
    )
    assert r2.status_code == 200
    body2 = r2.json()
    assert len(body2["transfers"]) == 1
    assert [c[0] for c in gw.calls] == ["transfer-troops"]
    assert body2["refilled"] == []

    # Case 3: auto_balance=False -> no transfer-troops, save-army runs directly on a2 (+60)
    sess.profile.thao_phat.auto_balance = False
    gw.reset_armies(100, 40)
    r3 = client.post(
        f"/api/accounts/{enc}/thaophat/apply-shared",
        json={"army_ids": ["a1", "a2"], "shared_targets": {"infantry": 100}},
    )
    assert r3.status_code == 200
    body3 = r3.json()
    assert body3["transfers"] == []
    assert [c[0] for c in gw.calls] == ["save-army"]
    assert gw.calls[0][1] == "a2"
    assert body3["refilled"][0]["added"] == {"infantry": 60}


def test_wounded_and_healing_status_in_state_binhman_and_web_ui(tmp_path):
    from pathlib import Path

    healing_ts = 1766642400000
    garrisons = [
        {
            "camp": "op1",
            "city": "c_sub",
            "cityTitle": "Thành phụ",
            "army": "a_sub",
            "commanderId": "off_sub",
            "commander": "Triệu Vân",
            "units": 3000,
            "morale": 80,
            "wounded": True,
            "fighting": False,
        }
    ]
    main_state = {
        "world": {"clock": {"now": 1000000}},
        "city": {"id": "c_main", "title": "Thành chính", "level": 2, "main": True, "x": 100, "y": 100, "buildings": []},
        "colonies": {
            "main": {"id": "c_main", "title": "Thành chính", "level": 2, "x": 100, "y": 100},
            "cities": [{"id": "c_sub", "title": "Thành phụ", "level": 1, "x": 120, "y": 120}],
        },
        "resources": {"grain": 1000, "wood": 1000, "stone": 1000, "iron": 1000, "gold": 1000},
        "officers": [
            {"id": "off_main", "title": "Quan Vũ", "kind": "Võ", "level": 50, "injured": 9007199254740991},
        ],
        "services": {
            "technology": {"leadership": 5},
            "missions": {"camps": {}, "manCollection": []},
            "military": {
                "armyLimit": 5,
                "jobs": [],
                "recruits": [],
                "officers": [{"id": "off_main", "title": "Quan Vũ", "kind": "Võ", "level": 50, "unavailable": False}],
                "armies": [
                    {
                        "id": "a_main",
                        "officer": "off_main",
                        "officerTitle": "Quan Vũ",
                        "status": "idle",
                        "stationed": True,
                        "units": 1000,
                        "morale": 90,
                        "wounded": False,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 1000, "gear": [None, None, None]}],
                    }
                ],
            },
        },
        "outposts": {
            "items": [
                {"id": "op1", "title": "Trại 1", "x": 200, "y": 200, "ready": True, "stock": {"grain": 50000}, "buildings": {"hall": 5}}
            ]
        },
        "garrisons": garrisons,
    }
    sub_state = {
        **main_state,
        "city": {"id": "c_sub", "title": "Thành phụ", "level": 1, "main": False, "x": 120, "y": 120, "buildings": []},
        "officers": [
            {"id": "off_sub", "title": "Triệu Vân", "kind": "Võ", "level": 48, "injured": healing_ts},
        ],
        "services": {
            **main_state["services"],
            "military": {
                "armyLimit": 5,
                "jobs": [],
                "recruits": [],
                "officers": [{"id": "off_sub", "title": "Triệu Vân", "kind": "Võ", "level": 48, "unavailable": False}],
                "armies": [
                    {
                        "id": "a_sub",
                        "officer": "off_sub",
                        "officerTitle": "Triệu Vân",
                        "status": "idle",
                        "stationed": False,
                        "units": 3000,
                        "morale": 80,
                        "wounded": False,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 3000, "gear": [None, None, None]}],
                    }
                ],
            },
        },
    }

    class _FakeGw:
        def get_state(self, city_id=None, full_sync=False):
            return sub_state if city_id == "c_sub" else main_state

        def get_festival(self):
            return {"phase": "inactive", "hunt": {"daily": 0, "cap": 0}, "counters": []}

    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    sess.gateway = _FakeGw()
    sess.logged_in = True

    st = sess.summarize_state()
    assert st["armies"][0]["wounded"] is True
    assert st["armies"][0]["healing"] is False
    assert st["armies"][0]["ready"] is False
    assert st["military"]["officers"][0]["wounded"] is True
    assert st["military"]["officers"][0]["status"] == "wounded"

    bm = sess.inspect_binh_man()
    assert bm["armies_by_city"]["c_main"][0]["wounded"] is True
    assert bm["armies_by_city"]["c_main"][0]["ready"] is False
    assert bm["armies_by_city"]["c_sub"][0]["wounded"] is True
    assert bm["armies_by_city"]["c_sub"][0]["healing"] is True
    assert bm["armies_by_city"]["c_sub"][0]["healing_until"] == healing_ts
    g0 = bm["outposts"][0]["garrisons"][0]
    assert g0["wounded"] is True
    assert g0["healing"] is True
    assert g0["healing_until"] == healing_ts

    app_js = Path("dthienha/web/static/app.js").read_text(encoding="utf-8")
    assert "function formatArmyStatus(" in app_js
    assert "formatArmyStatus(a)" in app_js
    # Overview tab must use formatArmyStatus(a) instead of raw status
    assert '<td>${esc(formatArmyStatus(a))}</td>' in app_js


def test_resolve_static_dir_prefers_pyinstaller_meipass(tmp_path, monkeypatch):
    import sys
    from dthienha.web import app as web_app

    default_static = web_app.Path(web_app.__file__).resolve().parent / "static"

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert web_app._resolve_static_dir() == default_static

    empty_meipass = tmp_path / "empty_bundle"
    empty_meipass.mkdir()
    monkeypatch.setattr(sys, "_MEIPASS", str(empty_meipass), raising=False)
    assert web_app._resolve_static_dir() == default_static

    bundled_static = tmp_path / "bundle" / "dthienha" / "web" / "static"
    bundled_static.mkdir(parents=True)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "bundle"), raising=False)
    assert web_app._resolve_static_dir() == bundled_static
