"""Unit & integration tests cho tính năng Bình Man đa căn cứ & Doanh trại."""

import json
import math

from fastapi.testclient import TestClient

from dthienha.battle import BattleTacticsConfig, OrderGuard
from dthienha.catalog import (
    MAN_CATALOG,
    MAN_ID_TO_LEVEL,
    MAN_LEVEL_TO_ID,
    calc_outpost_move_range,
    calc_works_capacity,
    format_man_target_label,
    is_festival_man,
    outpost_hall_slots,
)
from dthienha.cli import main as cli_main
from dthienha.profile import (
    BinhManBaseConfig,
    BinhManProfile,
    Profile,
    merge_binh_man_bases,
)
from dthienha.runtime import AccountSession, WorkspaceManager
from dthienha.accounts import AccountEntry
from dthienha.tasks.binh_man import (
    BinhManTask,
    ManMapScanner,
    ManPeer,
    TargetLockRegistry,
    build_man_launch_option,
    claim_ready_man_emblems,
)
from dthienha.tasks.thao_phat import ThaoPhatTask
from dthienha.web.app import create_app


class _FakeBinhManGateway:
    def __init__(self, states_by_city=None, overview=None, sectors=None, quotes=None, festival=None):
        self.states_by_city = dict(states_by_city or {})
        self.main_state = next(iter(self.states_by_city.values()), {})
        self.overview = overview or {"patrols": [], "settlements": []}
        self.sectors = sectors or {}
        self.quotes = quotes or {}
        self.festival = (
            festival
            if festival is not None
            else {
                "phase": "active",
                "hunt": {"daily": 2, "cap": 6, "hours": [4, 6]},
                "counters": [{"left": 4, "held": 0}, {"left": 4, "held": 0}],
            }
        )
        self.calls = []

    def get_state(self, city_id=None, *, full_sync=False):
        if city_id and city_id in self.states_by_city:
            return self.states_by_city[city_id]
        return self.main_state

    def get_map_overview(self, *, city_id=None):
        self.calls.append(("map_overview",))
        return self.overview

    def get_map_sector(self, cx, cy, *, city_id=None):
        self.calls.append(("map_sector", cx, cy))
        return self.sectors.get((cx, cy), {"settlements": []})

    def get_festival(self, *, city_id=None):
        self.calls.append(("get_festival",))
        if callable(self.festival):
            return self.festival()
        return self.festival

    def quote_outpost_move(self, camp_id, x, y, *, city_id=None):
        self.calls.append(("quote_move", camp_id, x, y))
        fn = self.quotes.get((camp_id, x, y))
        if callable(fn):
            return fn()
        if fn is not None:
            return fn
        return {"quote": {"eligible": True, "x": x, "y": y, "duration": 15000}}

    def outpost_order(self, action, camp_id, *, payload=None, city_id=None, command=None):
        self.calls.append(("outpost_order", action, camp_id, dict(payload or {}), city_id))
        return {"ok": True}

    def dispatch_outpost_army(self, city_id, army_id, destination=None, *, owner_city_id=None):
        self.calls.append(("dispatch", city_id, army_id, destination))
        return {"ok": True}

    def district_action(self, action, target="", option="", *, city_id=None, command=None):
        self.calls.append(("district", action, target, option, city_id))
        return {"ok": True}

    def heal_officer(self, officer_id, *, mode="normal", city_id=None):
        self.calls.append(("heal_officer", officer_id, mode, city_id))
        return {"ok": True}

    def claim_mission(self, mission_id, *, city_id=None, command=None):
        self.calls.append(("claim_mission", mission_id))
        return {"ok": True}

    def get_campaign_battle(self, run_id, *, owner_city_id=None):
        self.calls.append(("get_battle", run_id))
        return {"finished": True, "run": {"command": run_id, "camp": "uy-quoc", "report": {"siteRejected": True, "reason": "Đã bị đánh"}}}

    def send_campaign_order(self, *args, **kwargs):
        self.calls.append(("send_order", args, kwargs))
        return {"ok": True}


def test_man_catalog_and_formulas():
    assert len(MAN_CATALOG) == 9
    assert MAN_CATALOG["nam-man"]["title"] == "Nữ Chân"
    assert MAN_LEVEL_TO_ID[1] == "uy-quoc"
    assert MAN_LEVEL_TO_ID[7] == "hung-no"
    assert MAN_ID_TO_LEVEL["hung-no"] == 7
    assert MAN_LEVEL_TO_ID[8] == "vd27-snow"
    assert MAN_LEVEL_TO_ID[9] == "vd27-wind"
    assert MAN_CATALOG["vd27-snow"]["title"] == "Tuyết Khấu"
    assert MAN_CATALOG["vd27-snow"]["troops_min"] == 19600
    assert MAN_CATALOG["vd27-snow"]["troops_max"] == 19600
    assert MAN_CATALOG["vd27-wind"]["title"] == "Hắc Phong Kỵ"
    assert MAN_CATALOG["vd27-wind"]["troops_min"] == 94600
    assert MAN_CATALOG["vd27-wind"]["troops_max"] == 94600
    assert is_festival_man("vd27-snow") is True
    assert is_festival_man("vd27-wind") is True
    assert is_festival_man("uy-quoc") is False
    assert format_man_target_label("vd27-snow") == "Hội · Tuyết Khấu"
    assert format_man_target_label("vd27-snow", include_troops=True) == "Hội · Tuyết Khấu (19.600)"
    assert format_man_target_label("vd27-wind", include_troops=True) == "Hội · Hắc Phong Kỵ (94.600)"
    assert format_man_target_label("uy-quoc") == "Lv.1 Uy Quốc"
    assert format_man_target_label("uy-quoc", include_troops=True) == "Lv.1 Uy Quốc (3.600–4.950)"

    assert calc_outpost_move_range(0) == 5
    assert calc_outpost_move_range(5) == 6
    assert calc_outpost_move_range(25) == 10
    assert calc_outpost_move_range(35) == 10

    assert outpost_hall_slots(0) == 0
    assert outpost_hall_slots(1) == 1
    assert outpost_hall_slots(8) == 2
    assert outpost_hall_slots(16) == 3

    assert calc_works_capacity(0) == 0
    assert calc_works_capacity(1) == 5
    assert calc_works_capacity(10) == 14


def test_profile_backward_compat_and_merge_bases():
    # JSON cũ không có binh_man hoặc capture_* vẫn load sạch
    old_prof = Profile.from_dict({"username": "u", "server_id": "S1", "battle": {"target_mode": "spread"}})
    assert old_prof.battle.auto_capture_elite is False
    assert old_prof.battle.capture_min_coin == 100
    assert old_prof.battle.capture_max_hp_pct == 35
    assert old_prof.battle.capture_max_attempts == 5
    assert old_prof.binh_man.auto_claim_emblems is False
    assert old_prof.binh_man.bases == {}

    existing = {
        "c1": BinhManBaseConfig(base_id="c1", base_kind="city", name="Cũ", enabled=True, radius=45, man_types=["tien-ti"])
    }
    merged = merge_binh_man_bases(
        existing,
        live_cities=[{"id": "c1", "title": "Thành Chính"}, {"id": "c2", "title": "Thành Phụ"}],
        live_outposts=[{"id": "op1", "title": "Trại Bắc"}],
    )
    assert merged["c1"].enabled is True
    assert merged["c1"].radius == 45
    assert merged["c1"].man_types == ["tien-ti"]
    assert merged["c1"].name == "Thành Chính"
    assert merged["c2"].enabled is False
    assert merged["c2"].base_kind == "city"
    assert merged["op1"].enabled is False
    assert merged["op1"].base_kind == "outpost"


def test_scanner_two_tier_fighting_filter_and_nearest_peer_priority():
    gw = _FakeBinhManGateway(
        overview={
            "patrols": [
                [100, 100, 1],  # fighting=True -> bị bỏ qua khi allow_reinforce=False
                [105, 100, 1],  # gần c2 (104,100) hơn c1 (98,100) -> c1 nhường cho c2
                [95, 100, 1],   # gần c1 (98,100) (3 ô) hơn c2 (104,100) (9 ô) -> c1 chọn Trại Man này
                [200, 200, 7],  # Hung Nô không trong filter
            ]
        },
        sectors={
            (3, 3): {
                "settlements": [
                    {"id": "s1", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 100, "y": 100, "fighting": True},
                    {"id": "s2", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 105, "y": 100, "fighting": False},
                ]
            },
            (2, 3): {
                "settlements": [
                    {"id": "s3", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 95, "y": 100, "fighting": False},
                ]
            },
        },
    )
    scanner = ManMapScanner(gw)
    locks = TargetLockRegistry()
    peers = [
        ManPeer("c1", 98, 100, 30.0, frozenset({"uy-quoc"})),
        ManPeer("c2", 104, 100, 30.0, frozenset({"uy-quoc"})),
    ]
    site_c1 = scanner.find_nearest(98, 100, 30, ["uy-quoc"], owner_base_id="c1", peers=peers, locks=locks)
    assert site_c1 is not None
    assert site_c1.site_id == "s3"  # bỏ qua s1 (fighting) & s2 (nhường c2)
    assert [c[0] for c in gw.calls].count("map_overview") == 1
    assert [c[0] for c in gw.calls].count("map_sector") == 2  # (3,3) + (2,3)

    # Khi allow_reinforce=True thì s1 được chọn
    site_rf = scanner.find_nearest(98, 100, 30, ["uy-quoc"], owner_base_id="c1", allow_reinforce=True, locks=locks)
    assert site_rf is not None and site_rf.site_id == "s1"

    # Khi c2 khóa s2 thì c1 không lấy được s2
    assert locks.claim("s2", "c2") is True
    assert locks.is_locked_by_other("s2", "c1") is True
    assert locks.claim("s2", "c1") is False


def test_city_base_heals_wounded_free_only_and_pauses_or_skips():
    city_state = {
        "world": {"clock": {"now": 1000000}},
        "city": {"id": "c1", "title": "Thành 1", "x": 100, "y": 100, "buildings": [{"type": "works", "level": 5}]},
        "colonies": {"main": {"id": "c1", "title": "Thành 1", "x": 100, "y": 100}, "cities": []},
        "officers": [
            {"id": "off1", "title": "Quan Vũ", "kind": "Võ", "injured": None},
            {"id": "off2", "title": "Trương Phi", "kind": "Võ", "injured": None},
        ],
        "services": {
            "missions": {"active": None, "additional": [], "manCollection": []},
            "military": {
                "jobs": [],
                "armies": [
                    {"id": "a1", "officer": "off1", "officerTitle": "Quan Vũ", "units": 5000, "morale": 90, "status": "idle", "wounded": True},
                    {"id": "a2", "officer": "off2", "officerTitle": "Trương Phi", "units": 5000, "morale": 90, "status": "idle", "wounded": False},
                ],
            },
        },
        "outposts": {"items": []},
        "garrisons": [],
    }
    gw = _FakeBinhManGateway(
        states_by_city={"c1": city_state},
        overview={"patrols": [[103, 100, 1]]},
        sectors={(3, 3): {"settlements": [{"id": "s1", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 103, "y": 100, "fighting": False}]}},
    )
    prof = BinhManProfile(
        bases={
            "c1": BinhManBaseConfig(
                base_id="c1",
                base_kind="city",
                name="Thành 1",
                enabled=True,
                radius=20,
                man_types=["uy-quoc"],
                army_ids=["a1", "a2"],
                skip_wounded=False,
            )
        }
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), notify=lambda _m: None)
    assert task.run_step() == "waiting_wounded"
    heals = [c for c in gw.calls if c[0] == "heal_officer"]
    assert heals == [("heal_officer", "off1", "normal", "c1")]  # TUYỆT ĐỐI không dùng divine
    assert not any(c[0] == "district" and c[1] == "launch-campaign" for c in gw.calls)

    # Nếu bật skip_wounded thì vẫn xuất quân bằng đội a2 khỏe
    prof.bases["c1"].skip_wounded = True
    assert task.run_step() == "launched"
    launches = [c for c in gw.calls if c[0] == "district" and c[1] == "launch-campaign"]
    assert len(launches) == 1
    assert launches[0][2] == "uy-quoc"
    assert json.loads(launches[0][3]) == [["a2"], "auto", "auto", 1, "s1"]


def test_outpost_move_spiral_retreat_train_and_launch():
    # Test 1: xa hơn approach_distance -> quote lách ô bị chặn -> dời trại non-blocking
    base_state = {
        "world": {"clock": {"now": 1000000}},
        "city": {"id": "c1", "title": "Thành 1", "x": 100, "y": 100},
        "colonies": {"main": {"id": "c1", "title": "Thành 1", "x": 100, "y": 100}, "cities": []},
        "officers": [],
        "services": {
            "technology": {"encampment": 10, "leadership": 5},
            "missions": {"active": None, "additional": []},
            "military": {"armies": [], "jobs": []},
        },
        "outposts": {
            "tech": 10,  # move_range = 7
            "items": [
                {
                    "id": "op1",
                    "title": "Trại 1",
                    "x": 100,
                    "y": 100,
                    "ready": True,
                    "job": None,
                    "buildings": {"hall": 8},
                    "stock": {"grain": 50000},
                    "drills": [],
                }
            ],
        },
        "garrisons": [
            {
                "camp": "op1",
                "city": "c1",
                "army": "a1",
                "commander": "Triệu Vân",
                "commanderId": "off1",
                "units": 10000,
                "people": 10000,
                "capacity": 10000,
                "morale": 90,
                "wounded": False,
                "fighting": False,
                "solo": False,
            }
        ],
    }
    first_call = {"n": 0}

    def _quote_blocked():
        first_call["n"] += 1
        return {"quote": {"eligible": False, "reason": "Vướng sông"}}

    gw = _FakeBinhManGateway(
        states_by_city={"c1": base_state},
        overview={"patrols": [[112, 100, 1]]},  # cách 12 ô > approach_distance=2
        sectors={(3, 3): {"settlements": [{"id": "s10", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 112, "y": 100, "fighting": False}]}},
        quotes={("op1", 107, 100): _quote_blocked},
    )
    prof = BinhManProfile(
        bases={
            "op1": BinhManBaseConfig(
                base_id="op1",
                base_kind="outpost",
                name="Trại 1",
                enabled=True,
                from_city_id="c1",
                radius=25,
                man_types=["uy-quoc"],
                army_ids=["a1"],
                auto_move_camp=True,
                approach_distance=2,
                army_threshold=30,
                min_morale=80,
                auto_train_morale=True,
            )
        }
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), notify=lambda _m: None)
    assert task.run_step() == "outpost_relocating"
    assert first_call["n"] == 1
    move_cmds = [c for c in gw.calls if c[0] == "outpost_order" and c[1] == "move"]
    assert len(move_cmds) == 1
    assert (move_cmds[0][3]["x"], move_cmds[0][3]["y"]) != (107, 100)  # đã lách ô bị chặn

    # Test 2: quân dưới ngưỡng 30% -> tự hồi về Thành quản quân (destination=None)
    base_state["garrisons"][0]["units"] = 2000  # 20% < 30%
    gw.calls.clear()
    assert task.run_step() == "retreating_to_city"
    assert ("dispatch", "c1", "a1", None) in gw.calls

    # Test 3: đủ quân ở trại nhưng sĩ khí thấp -> luyện tại Tướng phủ (train-hall)
    base_state["garrisons"][0]["units"] = 10000
    base_state["garrisons"][0]["morale"] = 50
    gw.calls.clear()
    assert task.run_step() == "training_morale"
    drills = [c for c in gw.calls if c[0] == "outpost_order" and c[1] == "train-hall"]
    assert len(drills) == 1
    assert drills[0][3]["city"] == "c1"
    assert drills[0][3]["army"] == "a1"

    # Test 4: đã áp sát (cách <= 2 ô) và đủ sĩ khí -> xuất kích kèm fromCamp + fromCity
    base_state["outposts"]["items"][0]["x"] = 110
    base_state["garrisons"][0]["morale"] = 90
    gw.calls.clear()
    assert task.run_step() == "launched"
    launches = [c for c in gw.calls if c[0] == "district" and c[1] == "launch-campaign"]
    assert len(launches) == 1
    assert json.loads(launches[0][3]) == [["a1"], "auto", "auto", 1, "s10", "op1", "c1"]


def test_claim_emblems_and_site_rejected_releases_lock():
    state = {
        "world": {"clock": {"now": 1000}},
        "city": {"id": "c1", "x": 10, "y": 10},
        "services": {
            "missions": {
                "active": {"command": "run-man-1", "camp": "uy-quoc", "owner": "c1", "battle": {"targetSite": {"id": "s9"}}},
                "additional": [],
                "manCollection": [
                    {"id": "uy-quoc", "title": "Uy Quốc", "count": 12, "goal": 10},
                    {"id": "tien-ti", "title": "Tiên Ti", "count": 5, "goal": 10},
                ],
            }
        },
        "outposts": {"items": []},
        "garrisons": [],
    }
    gw = _FakeBinhManGateway(states_by_city={"c1": state})
    locks = TargetLockRegistry()
    locks.claim("s9", "c1")
    prof = BinhManProfile(auto_claim_emblems=True, bases={})
    task = BinhManTask(gw, prof, BattleTacticsConfig(), locks=locks, notify=lambda _m: None)
    task.run_step()
    assert ("claim_mission", "man-gather-uy-quoc") in gw.calls
    assert not any(c == ("claim_mission", "man-gather-tien-ti") for c in gw.calls)
    assert locks.is_locked_by_other("s9", "c2") is False  # siteRejected đã nhả khóa


def test_parallel_with_thao_phat_ignores_man_runs():
    # ThaoPhatTask không bị nhiễu bởi trận Man đang chạy
    state = {
        "world": {"clock": {"now": 1000}},
        "city": {"id": "c1", "x": 10, "y": 10},
        "services": {
            "missions": {
                "active": {"command": "run-man-1", "camp": "uy-quoc", "owner": "c1", "battle": {}},
                "additional": [],
                "camps": {"grass-bandits": {"unlocked": True, "cleared": 0}},
            },
            "military": {"armies": []},
        },
    }
    gw = _FakeBinhManGateway(states_by_city={"c1": state})
    guard = OrderGuard()
    tp = ThaoPhatTask(gw, city_id="c1", camp_id="grass-bandits", army_ids=[], order_guard=guard, notify=lambda _m: None)
    assert tp.run_step() == "no_army_selected"


def test_web_binhman_endpoints_and_catalogs(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)

    cat = client.get("/api/catalogs").json()
    assert "man_tribes" in cat
    assert cat["man_tribes"]["nam-man"]["title"] == "Nữ Chân"
    assert cat["tasks"]["binhman"] == "Bình Man"

    # Tạo tài khoản và gắn fake gateway
    client.post("/api/accounts", json={"username": "tester", "server_id": "S1"})
    key = "tester @ S1"
    sess = app.state.manager.get_session(key)
    fake_state = {
        "world": {"clock": {"now": 1000}},
        "city": {"id": "c1", "title": "Thành Chính", "x": 50, "y": 50, "buildings": []},
        "colonies": {"main": {"id": "c1", "title": "Thành Chính", "x": 50, "y": 50}, "cities": []},
        "outposts": {"items": [{"id": "op1", "title": "Trại Bắc", "x": 55, "y": 50, "ready": True, "stock": {"grain": 1000}, "buildings": {"hall": 1}}]},
        "garrisons": [],
        "services": {
            "military": {"armies": [{"id": "a1", "officerTitle": "Vũ", "units": 3000, "morale": 100, "status": "idle"}]},
            "missions": {"manCollection": [{"id": "uy-quoc", "title": "Uy Quốc", "count": 10, "goal": 10}]},
        },
    }
    sess.logged_in = True
    sess.profile.welfare.auto_stipend = False
    sess.profile.welfare.auto_online_gift = False
    sess.gateway = _FakeBinhManGateway(
        states_by_city={"c1": fake_state},
        overview={"patrols": [[52, 50, 1]]},
        sectors={(1, 1): {"settlements": [{"id": "sm1", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 52, "y": 50, "fighting": False}]}},
    )

    r_sync = client.post(f"/api/accounts/{key}/sync/binhman")
    assert r_sync.status_code == 200
    body = r_sync.json()
    assert set(body["binh_man"]["bases"].keys()) == {"c1", "op1"}

    r_get = client.get(f"/api/accounts/{key}/binhman")
    assert r_get.status_code == 200
    assert len(r_get.json()["outposts"]) == 1

    r_scan = client.post(f"/api/accounts/{key}/binhman/scan", json={"base_id": "c1"})
    assert r_scan.status_code == 200
    assert r_scan.json()["sites"][0]["site_id"] == "sm1"

    r_claim = client.post(f"/api/accounts/{key}/binhman/claim-emblems")
    assert r_claim.status_code == 200
    assert len(r_claim.json()["claimed"]) == 1

    # Chưa bật căn cứ -> start task phải trả 400
    r_start = client.post(f"/api/accounts/{key}/tasks/start", json={"task_id": "binhman"})
    assert r_start.status_code == 400


def test_build_man_launch_option_formats():
    assert json.loads(build_man_launch_option(["a1"], "truy", "assault", 3, "site-1")) == [
        ["a1"], "truy", "assault", 3, "site-1"
    ]
    assert json.loads(
        build_man_launch_option(["a1"], "truy", "assault", 3, "site-1", retreat_below=30)
    ) == [["a1"], "truy", "assault", 3, "site-1", 30]
    assert json.loads(
        build_man_launch_option(["a1", "a2"], "co", "balanced", 2, "site-2", from_camp="op1", from_city="c1", retreat_below=30)
    ) == [["a1", "a2"], "co", "balanced", 2, "site-2", "op1", "c1", 30]


def test_outpost_ownership_isolation_hall_zero_and_other_camp():
    # Outpost op1 đang có trận (owner=c1, fromCamp=op1) -> KHÔNG chặn thành c1 và nhả khóa đúng owner=op1
    state = {
        "world": {"clock": {"now": 1000}},
        "city": {"id": "c1", "title": "Thành 1", "x": 100, "y": 100, "buildings": [{"type": "works", "level": 5}]},
        "colonies": {"main": {"id": "c1", "title": "Thành 1", "x": 100, "y": 100}, "cities": []},
        "officers": [],
        "services": {
            "missions": {
                "active": {
                    "command": "run-op1",
                    "camp": "uy-quoc",
                    "owner": "c1",
                    "arrived": 50000,
                    "battle": {"fromCamp": "op1", "targetSite": {"id": "s_op1"}},
                },
                "additional": [],
            },
            "military": {
                "jobs": [],
                "armies": [
                    {"id": "a_city", "officerTitle": "Vũ", "units": 5000, "morale": 90, "status": "idle", "wounded": False},
                ],
            },
        },
        "outposts": {
            "items": [
                {"id": "op1", "title": "Trại 1", "x": 100, "y": 100, "ready": True, "job": None, "buildings": {"hall": 0}, "stock": {"grain": 10000}, "drills": []},
                {"id": "op2", "title": "Trại 2", "x": 110, "y": 100, "ready": True, "job": None, "buildings": {"hall": 0}, "stock": {"grain": 10000}, "drills": []},
            ]
        },
        "garrisons": [
            {"camp": "op2", "city": "c1", "army": "a_other", "commander": "Triệu Vân", "units": 5000, "morale": 50, "wounded": False, "fighting": False, "solo": False},
        ],
    }
    gw = _FakeBinhManGateway(
        states_by_city={"c1": state},
        overview={"patrols": [[102, 100, 1]]},
        sectors={(3, 3): {"settlements": [{"id": "s_city", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 102, "y": 100, "fighting": False}]}},
    )
    locks = TargetLockRegistry()
    locks.claim("s_op1", "op1")
    prof = BinhManProfile(
        bases={
            "c1": BinhManBaseConfig(base_id="c1", base_kind="city", name="Thành 1", enabled=True, radius=20, man_types=["uy-quoc"], army_ids=["a_city"]),
            "op2": BinhManBaseConfig(base_id="op2", base_kind="outpost", name="Trại 2", enabled=True, from_city_id="c1", radius=20, man_types=["uy-quoc"], army_ids=["a_other"], auto_train_morale=True, min_morale=80),
        }
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), locks=locks, notify=lambda _m: None)
    task.run_step()

    # Thành c1 không bị chặn bởi trận của op1 -> vẫn xuất quân đánh s_city
    assert any(c[0] == "district" and c[1] == "launch-campaign" and json.loads(c[3])[4] == "s_city" for c in gw.calls)
    # op2 có hall=0 -> không gửi train-hall
    assert not any(c[0] == "outpost_order" and c[1] == "train-hall" for c in gw.calls)

    # Khi op1 biến mất khỏi active -> khóa s_op1 được nhả và runs_completed["op1"] tăng
    state["services"]["missions"]["active"] = None
    task.run_step()
    assert locks.is_locked_by_other("s_op1", "c2") is False
    assert task.runs_completed.get("op1") == 1
    assert task.runs_completed.get("c1", 0) == 0

    # Đội đang đóng ở trại khác -> trả squad_at_other_camp
    prof.bases = {
        "op1": BinhManBaseConfig(base_id="op1", base_kind="outpost", name="Trại 1", enabled=True, from_city_id="c1", radius=20, man_types=["uy-quoc"], army_ids=["a_other"]),
    }
    assert task.run_step() == "squad_at_other_camp"


def test_inspect_battles_shows_man_catalog_title(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)
    client.post("/api/accounts", json={"username": "bat_u", "server_id": "S1"})
    key = "bat_u @ S1"
    sess = app.state.manager.get_session(key)
    sess.logged_in = True
    sess.profile.welfare.auto_stipend = False
    sess.profile.welfare.auto_online_gift = False
    sess.gateway = _FakeBinhManGateway(
        states_by_city={
            "c1": {
                "world": {"clock": {"now": 1000}},
                "city": {"id": "c1", "buildings": [{"type": "works", "level": 5}]},
                "lord": {"funds": {"coin": 500}},
                "officers": [],
                "services": {
                    "missions": {
                        "active": {"command": "m1", "camp": "nam-man", "level": 6, "owner": "c1", "battle": {}},
                        "additional": [],
                    }
                },
            }
        }
    )
    res = sess.inspect_battles()
    assert res["runs"][0]["camp_title"] == "Nữ Chân"


def _make_city_state(city_id="c1", x=100, y=100, army_id="a1", extra_cities=None, outposts=None, garrisons=None):
    return {
        "world": {"clock": {"now": 1000}},
        "city": {"id": city_id, "title": f"Thành {city_id}", "x": x, "y": y, "buildings": [{"type": "works", "level": 5}]},
        "colonies": {
            "main": {"id": "c1", "title": "Thành c1", "x": 100, "y": 100},
            "cities": extra_cities or [],
        },
        "officers": [],
        "services": {
            "missions": {"active": None, "additional": [], "manCollection": []},
            "military": {
                "jobs": [],
                "armies": [
                    {"id": army_id, "officerTitle": f"Tướng {army_id}", "units": 20000, "morale": 90, "status": "idle", "wounded": False},
                ],
            },
        },
        "outposts": {"items": outposts or [], "tech": 0},
        "garrisons": garrisons or [],
    }


def test_festival_priority_and_nearest_among_festival_targets():
    # Uy Quốc rất gần (cách 2 ô), Hắc Phong Kỵ cách 10 ô, Tuyết Khấu cách 6 ô
    gw = _FakeBinhManGateway(
        overview={"patrols": [[102, 100, 1], [110, 100, 9], [106, 100, 8]]},
        sectors={
            (3, 3): {
                "settlements": [
                    {"id": "s_uy", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 102, "y": 100, "fighting": False},
                    {"id": "s_wind", "kind": "man", "camp": "vd27-wind", "level": 9, "x": 110, "y": 100, "fighting": False},
                    {"id": "s_snow", "kind": "man", "camp": "vd27-snow", "level": 8, "x": 106, "y": 100, "fighting": False},
                ]
            }
        },
    )
    scanner = ManMapScanner(gw)
    # Ưu tiên Quân hội hơn Trại Man thường, giữa Tuyết Khấu (6) & Hắc Phong Kỵ (10) chọn Tuyết Khấu
    site = scanner.find_nearest(100, 100, 20, ["uy-quoc", "vd27-snow", "vd27-wind"])
    assert site is not None
    assert site.site_id == "s_snow"
    assert site.camp == "vd27-snow"
    assert site.to_dict()["kind"] == "festival"

    # Khi chỉ còn uy-quoc và vd27-wind -> chọn Hắc Phong Kỵ (10) trước Uy Quốc (2)
    site2 = scanner.find_nearest(100, 100, 20, ["uy-quoc", "vd27-wind"])
    assert site2 is not None
    assert site2.site_id == "s_wind"
    assert site2.camp == "vd27-wind"


def test_festival_quota_exhausted_fallback_and_log_once():
    c1_state = _make_city_state("c1", 100, 100, "a1")
    quota_state = {"left_snow": 0, "left_wind": 0, "phase": "active"}

    gw = _FakeBinhManGateway(
        states_by_city={"c1": c1_state},
        overview={"patrols": [[102, 100, 1], [104, 100, 8]]},
        sectors={
            (3, 3): {
                "settlements": [
                    {"id": "s_uy", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 102, "y": 100, "fighting": False},
                    {"id": "s_snow", "kind": "man", "camp": "vd27-snow", "level": 8, "x": 104, "y": 100, "fighting": False},
                ]
            }
        },
        festival=lambda: {
            "phase": quota_state["phase"],
            "hunt": {"daily": 2, "cap": 6, "hours": [4, 6]},
            "counters": [{"left": quota_state["left_snow"], "held": 0}, {"left": quota_state["left_wind"], "held": 0}],
        },
    )

    # 1) Có chọn cả Quân hội + Uy Quốc, Quân hội hết lượt -> rơi về Uy Quốc
    logs = []
    prof_mix = BinhManProfile(
        bases={
            "c1": BinhManBaseConfig(
                base_id="c1",
                base_kind="city",
                name="Thành 1",
                enabled=True,
                radius=20,
                man_types=["vd27-snow", "uy-quoc"],
                army_ids=["a1"],
            )
        }
    )
    task_mix = BinhManTask(gw, prof_mix, BattleTacticsConfig(), notify=logs.append)
    assert task_mix.run_step() == "launched"
    launch = next(c for c in gw.calls if c[0] == "district" and c[1] == "launch-campaign")
    assert launch[2] == "uy-quoc"

    # 2) Chỉ chọn Quân hội, hết lượt -> chờ 60s, chỉ log 1 lần qua nhiều run_step
    gw.calls.clear()
    logs.clear()
    prof_only = BinhManProfile(
        bases={
            "c1": BinhManBaseConfig(
                base_id="c1",
                base_kind="city",
                name="Thành 1",
                enabled=True,
                radius=20,
                man_types=["vd27-snow"],
                army_ids=["a1"],
            )
        }
    )
    task_only = BinhManTask(gw, prof_only, BattleTacticsConfig(), notify=logs.append)
    assert task_only.run_step() == "festival_quota_exhausted"
    assert task_only.suggested_wait_seconds() == 60.0
    assert task_only.run_step() == "festival_quota_exhausted"
    assert len([m for m in logs if "hết lượt" in m]) == 1
    assert not any(c[0] == "district" for c in gw.calls)

    # 3) Khi hồi lượt (và cache invalidate) -> tự xuất quân lại
    quota_state["left_snow"] = 2
    task_only.festival_tracker.invalidate()
    assert task_only.run_step() == "launched"
    launch2 = next(c for c in gw.calls if c[0] == "district" and c[1] == "launch-campaign")
    assert launch2[2] == "vd27-snow"
    assert json.loads(launch2[3])[3] == 8


def test_festival_multi_base_shares_last_quota_in_same_cycle():
    c1_state = _make_city_state(
        "c1",
        100,
        100,
        "a1",
        extra_cities=[{"id": "c2", "title": "Thành c2", "x": 100, "y": 100}],
    )
    c2_state = _make_city_state("c2", 100, 100, "a2")
    gw = _FakeBinhManGateway(
        states_by_city={"c1": c1_state, "c2": c2_state},
        overview={"patrols": [[105, 100, 8], [102, 100, 1]]},
        sectors={
            (3, 3): {
                "settlements": [
                    {"id": "s_snow", "kind": "man", "camp": "vd27-snow", "level": 8, "x": 105, "y": 100, "fighting": False},
                    {"id": "s_uy", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 102, "y": 100, "fighting": False},
                ]
            }
        },
        festival={
            "phase": "active",
            "hunt": {"daily": 2, "cap": 6, "hours": [4, 6]},
            "counters": [{"left": 1, "held": 0}, {"left": 0, "held": 0}],
        },
    )
    prof = BinhManProfile(
        bases={
            "c1": BinhManBaseConfig(
                base_id="c1",
                base_kind="city",
                name="Thành 1",
                enabled=True,
                radius=20,
                man_types=["vd27-snow", "uy-quoc"],
                army_ids=["a1"],
            ),
            "c2": BinhManBaseConfig(
                base_id="c2",
                base_kind="city",
                name="Thành 2",
                enabled=True,
                radius=20,
                man_types=["vd27-snow", "uy-quoc"],
                army_ids=["a2"],
            ),
        }
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), notify=lambda _m: None)
    assert task.run_step() == "launched"
    launches = [c for c in gw.calls if c[0] == "district" and c[1] == "launch-campaign"]
    assert len(launches) == 2
    targets_by_city = {c[4]: c[2] for c in launches}
    assert targets_by_city["c1"] == "vd27-snow"
    assert targets_by_city["c2"] == "uy-quoc"


def test_festival_inactive_keeps_profile_and_skips_festival_target():
    c1_state = _make_city_state("c1", 100, 100, "a1")
    prof = BinhManProfile.from_dict(
        {
            "bases": {
                "c1": {
                    "base_id": "c1",
                    "base_kind": "city",
                    "name": "Thành 1",
                    "enabled": True,
                    "radius": 20,
                    "man_types": ["vd27-snow", "uy-quoc"],
                    "army_ids": ["a1"],
                }
            }
        }
    )
    assert prof.bases["c1"].man_types == ["vd27-snow", "uy-quoc"]

    gw = _FakeBinhManGateway(
        states_by_city={"c1": c1_state},
        overview={"patrols": [[105, 100, 8], [102, 100, 1]]},
        sectors={
            (3, 3): {
                "settlements": [
                    {"id": "s_snow", "kind": "man", "camp": "vd27-snow", "level": 8, "x": 105, "y": 100, "fighting": False},
                    {"id": "s_uy", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 102, "y": 100, "fighting": False},
                ]
            }
        },
        festival={
            "phase": "shop",
            "hunt": {"daily": 2, "cap": 6, "hours": [4, 6]},
            "counters": [{"left": 0, "held": 0}, {"left": 0, "held": 0}],
        },
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), notify=lambda _m: None)
    assert task.run_step() == "launched"
    launch = next(c for c in gw.calls if c[0] == "district" and c[1] == "launch-campaign")
    assert launch[2] == "uy-quoc"
    assert prof.bases["c1"].man_types == ["vd27-snow", "uy-quoc"]


def test_festival_api_not_called_when_only_regular_tribes_selected():
    c1_state = _make_city_state("c1", 100, 100, "a1")
    gw = _FakeBinhManGateway(
        states_by_city={"c1": c1_state},
        overview={"patrols": [[102, 100, 1]]},
        sectors={
            (3, 3): {
                "settlements": [
                    {"id": "s_uy", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 102, "y": 100, "fighting": False},
                ]
            }
        },
    )
    prof = BinhManProfile(
        bases={
            "c1": BinhManBaseConfig(
                base_id="c1",
                base_kind="city",
                name="Thành 1",
                enabled=True,
                radius=20,
                man_types=["uy-quoc"],
                army_ids=["a1"],
            )
        }
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), notify=lambda _m: None)
    assert task.run_step() == "launched"
    assert not any(c[0] == "get_festival" for c in gw.calls)


def test_inspect_binhman_api_includes_festival(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    client = TestClient(app)
    client.post("/api/accounts", json={"username": "fest_u", "server_id": "S1"})
    key = "fest_u @ S1"
    sess = app.state.manager.get_session(key)
    sess.logged_in = True
    sess.gateway = _FakeBinhManGateway(
        states_by_city={"c1": _make_city_state("c1", 100, 100, "a1")},
        festival={
            "phase": "active",
            "hunt": {"daily": 2, "cap": 6, "hours": [4, 6]},
            "counters": [{"left": 5, "held": 1}, {"left": 3, "held": 0}],
        },
    )
    resp = client.get(f"/api/accounts/{key}/binhman")
    assert resp.status_code == 200
    body = resp.json()
    assert body["festival"]["active"] is True
    assert body["festival"]["cap"] == 6
    assert body["festival"]["counters"]["vd27-snow"]["left"] == 5
    assert body["festival"]["counters"]["vd27-snow"]["held"] == 1
    assert body["festival"]["counters"]["vd27-wind"]["left"] == 3


def test_parse_festival_payload_held_and_explicit_available():
    from dthienha.tasks.binh_man import parse_festival_payload

    parsed = parse_festival_payload(
        {
            "phase": "active",
            "hunt": {"daily": 2, "cap": 6, "hours": [4, 6]},
            "counters": [{"left": 1, "held": 1}, {"left": 4, "held": 1, "available": 3}],
        }
    )
    assert parsed["active"] is True
    assert parsed["daily"] == 2
    assert parsed["cap"] == 6
    assert parsed["counters"]["vd27-snow"]["left"] == 1
    assert parsed["counters"]["vd27-snow"]["held"] == 1
    assert parsed["counters"]["vd27-snow"]["available"] == 1
    assert parsed["counters"]["vd27-wind"]["available"] == 3


def test_festival_api_error_fallback_and_summary():
    from dthienha.gateway import GatewayError
    from dthienha.tasks.binh_man import summarize_festival_status

    c1_state = _make_city_state("c1", 100, 100, "a1")

    def _boom():
        raise GatewayError("festival unavailable", status=503)

    gw = _FakeBinhManGateway(
        states_by_city={"c1": c1_state},
        overview={"patrols": [[102, 100, 1], [104, 100, 8]]},
        sectors={
            (3, 3): {
                "settlements": [
                    {"id": "s_uy", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 102, "y": 100, "fighting": False},
                    {"id": "s_snow", "kind": "man", "camp": "vd27-snow", "level": 8, "x": 104, "y": 100, "fighting": False},
                ]
            }
        },
        festival=_boom,
    )

    summary = summarize_festival_status(gw)
    assert summary["active"] is False
    assert summary["phase"] == ""
    assert "festival unavailable" in summary["error"]

    # Mixed base still falls back to regular uy-quoc
    prof_mix = BinhManProfile(
        bases={
            "c1": BinhManBaseConfig(
                base_id="c1", base_kind="city", name="Thành 1", enabled=True, radius=20, man_types=["vd27-snow", "uy-quoc"], army_ids=["a1"]
            )
        }
    )
    task_mix = BinhManTask(gw, prof_mix, BattleTacticsConfig(), notify=lambda _m: None)
    assert task_mix.run_step() == "launched"
    assert next(c for c in gw.calls if c[0] == "district" and c[1] == "launch-campaign")[2] == "uy-quoc"

    # Festival-only base returns festival_unavailable with 60s wait and logs once
    logs = []
    prof_only = BinhManProfile(
        bases={
            "c1": BinhManBaseConfig(
                base_id="c1", base_kind="city", name="Thành 1", enabled=True, radius=20, man_types=["vd27-snow"], army_ids=["a1"]
            )
        }
    )
    task_only = BinhManTask(gw, prof_only, BattleTacticsConfig(), notify=logs.append)
    assert task_only.run_step() == "festival_unavailable"
    assert task_only.suggested_wait_seconds() == 60.0
    assert task_only.run_step() == "festival_unavailable"
    assert len(logs) == 1


def test_festival_launch_error_invalidates_without_false_exhausted():
    from dthienha.gateway import GatewayError

    c1_state = _make_city_state("c1", 100, 100, "a1")

    class _FlakyLaunchGw(_FakeBinhManGateway):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.fail_once = True

        def district_action(self, action, target="", option="", *, city_id=None, command=None):
            self.calls.append(("district", action, target, option, city_id))
            if self.fail_once and action == "launch-campaign":
                self.fail_once = False
                raise GatewayError("Mục tiêu vừa bị đánh mất", status=409)
            return {"ok": True}

    gw = _FlakyLaunchGw(
        states_by_city={"c1": c1_state},
        overview={"patrols": [[104, 100, 8]]},
        sectors={(3, 3): {"settlements": [{"id": "s_snow", "kind": "man", "camp": "vd27-snow", "level": 8, "x": 104, "y": 100, "fighting": False}]}},
        festival={"phase": "active", "hunt": {"daily": 2, "cap": 6, "hours": [4, 6]}, "counters": [{"left": 2, "held": 0}, {"left": 0, "held": 0}]},
    )
    logs = []
    prof = BinhManProfile(
        bases={"c1": BinhManBaseConfig(base_id="c1", base_kind="city", name="Thành 1", enabled=True, radius=20, man_types=["vd27-snow"], army_ids=["a1"])}
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), notify=logs.append)
    assert task.run_step() == "launch_failed"
    assert not any("hết lượt" in m for m in logs)
    assert task.run_step() == "launched"
    assert len([c for c in gw.calls if c[0] == "get_festival"]) == 2


def test_festival_battle_entering_return_invalidates_quota_cache():
    c1_state = _make_city_state("c1", 100, 100, "a1")
    quota = {"left": 0}
    c1_state["services"]["missions"]["active"] = {
        "command": "run-snow-1",
        "camp": "vd27-snow",
        "owner": "c1",
        "arrived": 50000,
        "due": 90000,
        "battle": {"fromCamp": "op1", "targetSite": {"id": "s_snow"}},
    }
    gw = _FakeBinhManGateway(
        states_by_city={"c1": c1_state},
        overview={"patrols": [[104, 100, 8]]},
        sectors={(3, 3): {"settlements": [{"id": "s_snow2", "kind": "man", "camp": "vd27-snow", "level": 8, "x": 104, "y": 100, "fighting": False}]}},
        festival=lambda: {"phase": "active", "hunt": {"daily": 2, "cap": 6, "hours": [4, 6]}, "counters": [{"left": quota["left"], "held": 0}, {"left": 0, "held": 0}]},
    )
    prof = BinhManProfile(
        bases={"c1": BinhManBaseConfig(base_id="c1", base_kind="city", name="Thành 1", enabled=True, radius=20, man_types=["vd27-snow"], army_ids=["a1"])}
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), notify=lambda _m: None)
    # Step 1: trận đang hành quân, cache đã lưu left=0
    assert task.run_step() == "festival_quota_exhausted"
    # Giữa 2 chu kỳ, trận kết thúc/bị rút sang phase="return" và hoàn lượt
    quota["left"] = 1
    c1_state["services"]["missions"]["active"]["arrived"] = 500
    c1_state["services"]["missions"]["active"]["report"] = {"endedAt": 100, "won": False}
    c1_state["services"]["missions"]["active"]["battle"]["recalledAt"] = 100
    # Step 2: chuyển sang return phải invalidate cache ngay để nhận lượt hoàn mà không chờ TTL 25s
    assert task.run_step() == "launched"
    assert len([c for c in gw.calls if c[0] == "get_festival"]) == 2


def test_outpost_before_city_reserves_last_turn_and_skips_when_exhausted():
    outpost = {"id": "op1", "title": "Trại 1", "x": 100, "y": 100, "ready": True, "job": None, "buildings": {"hall": 1}, "stock": {"grain": 10000}, "drills": []}
    garrisons = [{"camp": "op1", "city": "c1", "army": "a_op", "commander": "Triệu Vân", "units": 20000, "morale": 90, "wounded": False, "fighting": False, "solo": False}]
    c1_state = _make_city_state("c1", 100, 100, "a_city", outposts=[outpost], garrisons=garrisons)
    quota = {"left": 1}

    gw = _FakeBinhManGateway(
        states_by_city={"c1": c1_state},
        overview={"patrols": [[112, 100, 8], [102, 100, 1]]},
        sectors={
            (3, 3): {
                "settlements": [
                    {"id": "s_snow", "kind": "man", "camp": "vd27-snow", "level": 8, "x": 112, "y": 100, "fighting": False},
                    {"id": "s_uy", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 102, "y": 100, "fighting": False},
                ]
            }
        },
        festival=lambda: {"phase": "active", "hunt": {"daily": 2, "cap": 6, "hours": [4, 6]}, "counters": [{"left": quota["left"], "held": 0}, {"left": 0, "held": 0}]},
    )
    prof = BinhManProfile(
        bases={
            "op1": BinhManBaseConfig(
                base_id="op1", base_kind="outpost", name="Trại 1", enabled=True, from_city_id="c1", radius=20, man_types=["vd27-snow"], army_ids=["a_op"], auto_move_camp=True, approach_distance=2
            ),
            "c1": BinhManBaseConfig(
                base_id="c1", base_kind="city", name="Thành 1", enabled=True, radius=20, man_types=["vd27-snow", "uy-quoc"], army_ids=["a_city"]
            ),
        }
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), notify=lambda _m: None)
    task.run_step()
    # Outpost relocated toward vd27-snow and reserved the last turn -> City fell back to uy-quoc
    assert any(c[0] == "outpost_order" and c[1] == "move" for c in gw.calls)
    launches = [c for c in gw.calls if c[0] == "district" and c[1] == "launch-campaign"]
    assert len(launches) == 1
    assert launches[0][2] == "uy-quoc"

    # When quota is 0, Outpost does not relocate and does not block City in peers
    gw.calls.clear()
    quota["left"] = 0
    task.festival_tracker.invalidate()
    task.run_step()
    assert not any(c[0] == "outpost_order" and c[1] == "move" for c in gw.calls)
    assert any(c[0] == "district" and c[1] == "launch-campaign" and c[2] == "uy-quoc" for c in gw.calls)


def test_festival_before_phase_returns_inactive():
    c1_state = _make_city_state("c1", 100, 100, "a1")
    gw = _FakeBinhManGateway(
        states_by_city={"c1": c1_state},
        overview={"patrols": [[104, 100, 8]]},
        sectors={(3, 3): {"settlements": [{"id": "s_snow", "kind": "man", "camp": "vd27-snow", "level": 8, "x": 104, "y": 100, "fighting": False}]}},
        festival={"phase": "before", "hunt": {"daily": 2, "cap": 6, "hours": [4, 6]}, "counters": [{"left": 0, "held": 0}, {"left": 0, "held": 0}]},
    )
    prof = BinhManProfile(
        bases={"c1": BinhManBaseConfig(base_id="c1", base_kind="city", name="Thành 1", enabled=True, radius=20, man_types=["vd27-snow"], army_ids=["a1"])}
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), notify=lambda _m: None)
    assert task.run_step() == "festival_inactive"
    assert task.suggested_wait_seconds() == 60.0


def test_outpost_colony_wounded_officer_reads_from_city_state_not_main_state():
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
        "city": {"id": "c_main", "title": "Thành chính", "x": 100, "y": 100},
        "colonies": {
            "main": {"id": "c_main", "title": "Thành chính", "x": 100, "y": 100},
            "cities": [{"id": "c_sub", "title": "Thành phụ", "x": 120, "y": 120}],
        },
        "officers": [],
        "services": {
            "technology": {"encampment": 10, "leadership": 5},
            "missions": {"active": None, "additional": [], "manCollection": []},
            "military": {"armies": [], "jobs": []},
        },
        "outposts": {
            "items": [
                {"id": "op1", "title": "Trại 1", "x": 200, "y": 200, "ready": True, "stock": {"grain": 50000}, "buildings": {"hall": 5}}
            ]
        },
        "garrisons": garrisons,
    }
    sub_state = {
        "world": {"clock": {"now": 1000000}},
        "city": {"id": "c_sub", "title": "Thành phụ", "x": 120, "y": 120},
        "colonies": main_state["colonies"],
        "officers": [{"id": "off_sub", "title": "Triệu Vân", "kind": "Võ", "injured": healing_ts}],
        "services": {
            "technology": {"encampment": 10, "leadership": 5},
            "missions": {"active": None, "additional": [], "manCollection": []},
            "military": {"armies": [], "jobs": []},
        },
        "outposts": main_state["outposts"],
        "garrisons": garrisons,
    }
    gw = _FakeBinhManGateway(
        states_by_city={"c_main": main_state, "c_sub": sub_state},
        overview={"patrols": [[202, 200, 1]]},
        sectors={(6, 6): {"settlements": [{"id": "s1", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 202, "y": 200, "fighting": False}]}},
    )
    prof = BinhManProfile(
        bases={
            "op1": BinhManBaseConfig(
                base_id="op1",
                base_kind="outpost",
                name="Trại 1",
                enabled=True,
                from_city_id="c_sub",
                radius=20,
                man_types=["uy-quoc"],
                army_ids=["a_sub"],
                skip_wounded=False,
            )
        }
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), notify=lambda _m: None)
    assert task.run_step() == "waiting_wounded"
    assert [c for c in gw.calls if c[0] == "heal_officer"] == []


def test_city_base_detects_wounded_officer_from_state_officers_when_army_flag_missing():
    city_state = {
        "world": {"clock": {"now": 1000000}},
        "city": {"id": "c1", "title": "Thành 1", "x": 100, "y": 100, "buildings": [{"type": "works", "level": 5}]},
        "colonies": {"main": {"id": "c1", "title": "Thành 1", "x": 100, "y": 100}, "cities": []},
        "officers": [
            {"id": "off1", "title": "Quan Vũ", "kind": "Võ", "injured": 9007199254740991},
        ],
        "services": {
            "missions": {"active": None, "additional": [], "manCollection": []},
            "military": {
                "jobs": [],
                "armies": [
                    {"id": "a1", "officer": "off1", "officerTitle": "Quan Vũ", "units": 5000, "morale": 90, "status": "idle", "wounded": False},
                ],
            },
        },
        "outposts": {"items": []},
        "garrisons": [],
    }
    gw = _FakeBinhManGateway(
        states_by_city={"c1": city_state},
        overview={"patrols": [[103, 100, 1]]},
        sectors={(3, 3): {"settlements": [{"id": "s1", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 103, "y": 100, "fighting": False}]}},
    )
    prof = BinhManProfile(
        bases={
            "c1": BinhManBaseConfig(
                base_id="c1",
                base_kind="city",
                name="Thành 1",
                enabled=True,
                radius=20,
                man_types=["uy-quoc"],
                army_ids=["a1"],
                skip_wounded=False,
            )
        }
    )
    task = BinhManTask(gw, prof, BattleTacticsConfig(), notify=lambda _m: None)
    assert task.run_step() == "waiting_wounded"
    heals = [c for c in gw.calls if c[0] == "heal_officer"]
    assert heals == [("heal_officer", "off1", "normal", "c1")]
