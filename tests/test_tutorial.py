"""Unit & integration tests for Hành trình Tân thủ (`tutorial`)."""

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from dthienha import cli, runtime
from dthienha.accounts import AccountEntry
from dthienha.battle import OrderGuard
from dthienha.catalog import (
    BEGINNER_MILESTONES,
    LOG_CHANNEL_LABELS,
    TASK_LABELS,
    TUTORIAL_BUILDING_ROADMAP,
    TUTORIAL_CONFLICT_TASKS,
    TUTORIAL_QUIZ_ANSWERS,
    TUTORIAL_STEP_ORDER,
    TUTORIAL_STEPS,
)
from dthienha.gateway import DThienHaGateway, GatewayError
from dthienha.profile import Profile, TutorialProfile
from dthienha.tasks.tutorial import TutorialTask, summarize_tutorial_state
from dthienha.web.app import create_app
from dthienha.world_mines import (
    TERRAIN_RLE_B64,
    count_expand_3x3_room,
    decode_terrain_rle,
    find_nearby_mines,
    get_terrain_map,
    terrain_at,
)


class _FakeHttpResp:
    def __init__(self, status_code: int, body: dict[str, Any]):
        self.status_code = status_code
        self._body = body
        self.headers = {}

    def json(self) -> dict[str, Any]:
        return self._body


class _FakeHttpSession:
    def __init__(self):
        self.headers: dict[str, str] = {}
        self.requests: list[tuple[str, str, Any]] = []

    def get(self, url, headers=None, timeout=25.0):
        self.requests.append(("GET", url, None))
        return _FakeHttpResp(200, {"ok": True})

    def post(self, url, json=None, headers=None, timeout=25.0):
        self.requests.append(("POST", url, json))
        return _FakeHttpResp(200, {"ok": True})


class _FakeTutorialGateway:
    def __init__(self, state: dict[str, Any]):
        self.state = state
        self.calls: list[tuple] = []
        self.mail_messages: list[dict[str, Any]] = []
        self.mine_info: dict[int, dict[str, Any]] = {}
        self.map_overview: dict[str, Any] = {"settlements": [], "patrols": [{"id": "patrol-1"}]}
        self.battle_payload: dict[str, Any] = {}
        self.fail_answers: set[tuple[str, str]] = set()
        self.fail_district: dict[str, GatewayError] = {}

    def get_state(self, city_id=None, **kwargs):
        self.calls.append(("get_state", city_id))
        return self.state

    def tutorial_welcome(self, action="finish", *, city_id=None):
        self.calls.append(("tutorial_welcome", action, city_id))
        return {"ok": True}

    def tutorial_action(self, mission_id, action, *, answer=None, target=None, city_id=None, command=None):
        self.calls.append(("tutorial_action", mission_id, action, answer, target, city_id))
        if action == "answer" and (mission_id, answer) in self.fail_answers:
            raise GatewayError("Đáp án chưa đúng", status=400)
        return {"ok": True}

    def claim_mission(self, mission_id, *, city_id=None, command=None):
        self.calls.append(("claim_mission", mission_id, city_id))
        return {"ok": True}

    def get_mail(self, folder="inbox", *, kind="", before=None):
        self.calls.append(("get_mail", folder))
        return {"messages": list(self.mail_messages)}

    def claim_mail(self, mail_id):
        self.calls.append(("claim_mail", int(mail_id)))
        return {"ok": True}

    def claim_gift(self, kind, step, day, *, command=None):
        self.calls.append(("claim_gift", kind, step, day))
        return {"ok": True}

    def use_inventory(self, item, *, city_id=None, command=None):
        self.calls.append(("use_inventory", item, city_id))
        if str(item).startswith("hero-card-") and city_id is not None:
            raise GatewayError("Yêu cầu không hợp lệ", status=400)
        return {"ok": True}

    def get_mine_info(self, node_id, *, city_id=None):
        self.calls.append(("get_mine_info", int(node_id)))
        return self.mine_info.get(int(node_id), {"crews": 0, "capacity": 3})

    def start_harvest(self, node_id, people, *, city_id=None, command=None):
        self.calls.append(("start_harvest", int(node_id), int(people), city_id))
        return {"ok": True}

    def adjust_harvest(self, expedition, people, *, city_id=None, command=None):
        self.calls.append(("adjust_harvest", str(expedition), int(people), city_id))
        return {"ok": True}

    def get_map_overview(self, *, city_id=None):
        self.calls.append(("get_map_overview", city_id))
        return self.map_overview

    def construction(self, action, building_type, copy_num, *, city_id=None, order=None, origin=None, **kwargs):
        self.calls.append(("construction", action, building_type, int(copy_num), city_id, origin))
        return {"ok": True}

    def district_action(self, action, target="", option="", *, city_id=None, command=None):
        self.calls.append(("district_action", action, target, option, city_id))
        if action == "build-pass" and target != "week":
            raise GatewayError("Gói xây dựng không hợp lệ.", status=400)
        if action in self.fail_district:
            raise self.fail_district[action]
        return {"ok": True}

    def get_campaign_battle(self, run_id, *, owner_city_id=None):
        self.calls.append(("get_campaign_battle", run_id))
        return self.battle_payload

    def send_campaign_order(self, run_id, round_num, formation, tactic, **kwargs):
        self.calls.append(("send_campaign_order", run_id, round_num, formation, tactic, kwargs.get("army_id")))
        return {"ok": True}


def _make_state(
    current: str = "02",
    *,
    completed: int = 1,
    welcome: bool = False,
    row_overrides: dict[str, Any] | None = None,
    buildings: list[dict[str, Any]] | None = None,
    resources: dict[str, float] | None = None,
    city_overrides: dict[str, Any] | None = None,
    services_overrides: dict[str, Any] | None = None,
    officers: list[dict[str, Any]] | None = None,
    harvests: list[dict[str, Any]] | None = None,
    progress: dict[str, Any] | None = None,
    claims: dict[str, Any] | None = None,
    coin: int = 100,
    resource_flow: dict[str, float] | None = None,
) -> dict[str, Any]:
    row = {"check": [], "done": False, "canClaim": False, "canSkip": False, "locked": False, "shortage": {}}
    if row_overrides:
        row.update(row_overrides)
    rows = {"01": {"skipped": False}}
    if current:
        rows[current] = row

    default_buildings = [
        {"type": "court", "copy": 1, "level": 2, "upgrade": {"action": "upgrade", "cost": {"wood": 500, "stone": 200, "iron": 100, "grain": 100}}},
        {"type": "homes", "copy": 1, "level": 1, "upgrade": {"action": "upgrade", "cost": {"wood": 100, "stone": 50}}},
        {"type": "depot", "copy": 1, "level": 1, "upgrade": {"action": "upgrade", "cost": {"wood": 120, "stone": 60}}},
        {"type": "transport", "copy": 1, "level": 1, "upgrade": {"action": "upgrade", "cost": {"wood": 150, "stone": 80}}},
        {"type": "academy", "copy": 1, "level": 1, "upgrade": {"action": "upgrade", "cost": {"wood": 200, "stone": 100}}},
        {"type": "armory", "copy": 1, "level": 1, "upgrade": {"action": "upgrade", "cost": {"wood": 150, "stone": 80}}},
        {"type": "barracks", "copy": 1, "level": 1, "upgrade": {"action": "upgrade", "cost": {"wood": 150, "stone": 80}}},
    ]
    city: dict[str, Any] = {
        "id": "city-main",
        "title": "Thành Chính",
        "level": 1,
        "main": True,
        "x": 200,
        "y": 200,
        "people": 100,
        "available": 60,
        "stats": {"peopleCap": 2000},
        "buildings": buildings if buildings is not None else default_buildings,
        "works": [],
        "queued": [],
        "buildPassActive": False,
    }
    if city_overrides:
        city.update(city_overrides)

    missions: dict[str, Any] = {
        "progress": progress or {},
        "claims": claims or {},
        "tutorial": {
            "welcome": welcome,
            "completed": completed,
            "current": current,
            "ready": 1 if row.get("canClaim") else 0,
            "rows": rows,
            "mines": [],
        },
    }
    services: dict[str, Any] = {
        "missions": missions,
        "governance": {"tax": 10},
        "military": {"armies": [], "recruits": [], "jobs": [], "gear": {}},
        "bagStock": {},
        "technology": {},
        "learned": {},
        "research": [],
        "offers": [],
        "officerHalls": {},
    }
    if services_overrides:
        for k, v in services_overrides.items():
            if k == "missions" and isinstance(v, dict):
                services["missions"].update(v)
            else:
                services[k] = v

    return {
        "world": {"clock": {"now": 1_000_000}},
        "lord": {"funds": {"coin": coin}},
        "city": city,
        "resources": resources or {"grain": 50000, "wood": 50000, "stone": 50000, "iron": 50000, "gold": 50000},
        "resourceFlow": resource_flow or {"grain": 100},
        "services": services,
        "officers": officers or [],
        "harvests": harvests or [],
    }


def test_catalog_and_world_mines():
    assert TASK_LABELS["tutorial"] == "Tân thủ"
    assert LOG_CHANNEL_LABELS["tutorial"] == "Tân thủ"
    assert len(TUTORIAL_STEP_ORDER) == 61
    assert len(TUTORIAL_STEPS) == 61
    assert len(BEGINNER_MILESTONES) == 4
    assert TUTORIAL_CONFLICT_TASKS == ("building", "research", "craft", "thaophat")
    assert all(sid in TUTORIAL_STEPS for sid in TUTORIAL_QUIZ_ANSWERS)
    assert len(TUTORIAL_BUILDING_ROADMAP) >= 30

    terrain = decode_terrain_rle(TERRAIN_RLE_B64)
    assert len(terrain) == 512 * 512
    assert terrain == get_terrain_map()
    assert terrain_at(-1, 0) == -1
    assert 0 <= terrain_at(200, 200) <= 4

    for rk in ("grain", "wood", "stone", "iron"):
        found = find_nearby_mines(200, 200, rk, sector_radius=1)
        assert found, f"No mines found for {rk}"
        dists = [m["distance"] for m in found]
        assert dists == sorted(dists)
        assert all(m["key"] == rk for m in found)

    assert count_expand_3x3_room(100, 100) >= 0


def test_profile_and_gateway_methods():
    p = Profile.from_dict(
        {"tutorial": {"auto_build_pass": False, "auto_expand": False, "auto_economy": False, "interval_seconds": 1}}
    )
    assert p.tutorial.auto_build_pass is False
    assert p.tutorial.auto_expand is False
    assert p.tutorial.auto_economy is False
    assert p.tutorial.interval_seconds == 3.0
    assert Profile.from_dict(p.to_dict()).tutorial == p.tutorial

    http = _FakeHttpSession()
    gw = DThienHaGateway(http, "acc-1")
    gw.tutorial_welcome("finish", city_id="c1")
    gw.tutorial_action("15", "answer", answer="civil", city_id="c1")
    gw.get_mail("inbox", kind="system", before=99)
    gw.claim_mail(7)
    gw.use_inventory("hero-card-officer-5", city_id="c1")
    gw.get_mine_info(12345, city_id="c1")
    gw.start_harvest(12345, 10, city_id="c1")
    gw.adjust_harvest("exp-1", 12, city_id="c1")
    gw.construction("expand", "court", 1, city_id="c1", origin=4444)

    paths = [(m, u.split("/api/")[1], body) for m, u, body in http.requests]
    assert paths[0][1] == "missions/welcome" and paths[0][2]["action"] == "finish"
    assert paths[1][1] == "missions/tutorial" and paths[1][2]["answer"] == "civil"
    assert paths[2][0] == "GET" and paths[2][1] == "mail?folder=inbox&kind=system&before=99"
    assert paths[3][1] == "mail/claim" and paths[3][2] == {"id": 7}
    assert paths[4][1] == "inventory/use" and paths[4][2]["item"] == "hero-card-officer-5"
    assert paths[5][1] == "map/mines/12345"
    assert paths[6][1] == "harvest?view=receipt" and paths[6][2]["people"] == 10
    assert paths[7][1] == "harvest/adjust" and paths[7][2]["expedition"] == "exp-1"
    assert paths[8][1] == "city/construction" and paths[8][2]["origin"] == 4444


def test_welcome_milestones_claim_and_completed():
    state = _make_state(
        "02",
        welcome=True,
        progress={"beginner-court": 10},
        claims={},
    )
    gw = _FakeTutorialGateway(state)
    task = TutorialTask(gw, TutorialProfile())
    assert task.run_step() == "tutorial_welcome_closed"
    assert ("tutorial_welcome", "finish", "city-main") in gw.calls

    state["services"]["missions"]["tutorial"]["welcome"] = False
    assert task.run_step() == "tutorial_beginner_claimed"
    assert ("claim_mission", "beginner-court", "city-main") in gw.calls

    state["services"]["missions"]["claims"]["beginner-court"] = True
    state["services"]["missions"]["tutorial"]["current"] = ""
    summ = summarize_tutorial_state(state)
    assert summ["done"] is True
    assert task.run_step() == "tutorial_completed"


def test_step_01_mail_and_defer_and_01a_coin_guard():
    state = _make_state("01", completed=0)
    gw = _FakeTutorialGateway(state)
    gw.mail_messages = [{"id": 1, "claimable": True}, {"id": 2, "claimable": False}, {"id": 3, "claimable": True}]
    task = TutorialTask(gw, TutorialProfile())
    assert task.run_step() == "tutorial_mail_claimed"
    assert ("claim_mail", 1) in gw.calls
    assert ("claim_mail", 3) in gw.calls
    assert ("claim_mail", 2) not in gw.calls

    # canSkip -> defer
    state_skip = _make_state("01", row_overrides={"canSkip": True})
    gw_skip = _FakeTutorialGateway(state_skip)
    assert TutorialTask(gw_skip, TutorialProfile()).run_step() == "tutorial_deferred"
    assert ("tutorial_action", "01", "defer", None, None, "city-main") in gw_skip.calls

    # 01A insufficient Coin -> MUST NOT call claim_gift
    state_low_coin = _make_state("01A", coin=20)
    gw_low = _FakeTutorialGateway(state_low_coin)
    task_low = TutorialTask(gw_low, TutorialProfile(auto_build_pass=True))
    assert task_low.run_step() == "tutorial_waiting_coin"
    assert not any(c[0] == "claim_gift" for c in gw_low.calls)
    assert "30 Coin" in task_low.waiting_reason

    # 01A disabled
    task_off = TutorialTask(gw_low, TutorialProfile(auto_build_pass=False))
    assert task_off.run_step() == "tutorial_waiting_01a_disabled"

    # 01A enough Coin -> buys build-pass with target="week" and option=str(buildUntil)
    state_ok = _make_state("01A", coin=50)
    gw_ok = _FakeTutorialGateway(state_ok)
    assert TutorialTask(gw_ok, TutorialProfile(auto_build_pass=True)).run_step() == "tutorial_build_pass_bought"
    assert ("district_action", "build-pass", "week", "0", "city-main") in gw_ok.calls

    # 01A renewal sends current buildUntil as option
    state_renew = _make_state(
        "01A",
        coin=50,
        services_overrides={"governance": {"tax": 10, "slots": 3, "buildUntil": 1799000000000}},
    )
    gw_renew = _FakeTutorialGateway(state_renew)
    assert TutorialTask(gw_renew, TutorialProfile(auto_build_pass=True)).run_step() == "tutorial_build_pass_bought"
    assert ("district_action", "build-pass", "week", "1799000000000", "city-main") in gw_renew.calls


def test_gold_room_shortage_upgrades_depot_or_waits():
    state = _make_state("10", row_overrides={"done": True, "canClaim": False, "shortage": {"gold": 500}})
    gw = _FakeTutorialGateway(state)
    task = TutorialTask(gw, TutorialProfile())
    assert task.run_step() == "tutorial_building_started"
    assert ("construction", "upgrade", "depot", 1, "city-main", None) in gw.calls

    # When depot is already busy -> wait and report shortage
    state["city"]["works"] = [{"type": "depot", "copy": 1, "due": 9_999_999}]
    res = task.run_step()
    assert res == "tutorial_waiting_gold_room"
    assert "500 Vàng" in task.waiting_reason


@pytest.mark.parametrize("sid,expected", [("15", "civil"), ("32", "2"), ("35", "200"), ("41", "armor,weapon,mount"), ("48", "foe"), ("49", "independent")])
def test_quiz_shortcuts(sid, expected):
    state = _make_state(sid, completed=10)
    gw = _FakeTutorialGateway(state)
    assert TutorialTask(gw, TutorialProfile()).run_step() == "tutorial_quiz_answered"
    assert ("tutorial_action", sid, "answer", expected, None, "city-main") in gw.calls


def test_quiz_49_fallback_to_map_view():
    state = _make_state("49", completed=47)
    gw = _FakeTutorialGateway(state)
    gw.fail_answers = {("49", "independent"), ("49", "first"), ("49", "all")}
    assert TutorialTask(gw, TutorialProfile()).run_step() == "tutorial_step_done"
    assert ("tutorial_action", "49", "view", None, "patrol-1", "city-main") in gw.calls


def test_mining_steps_and_capacity_check_and_tax():
    state = _make_state("04", completed=3, city_overrides={"available": 20})
    gw = _FakeTutorialGateway(state)
    mines = find_nearby_mines(200, 200, "wood", sector_radius=1)
    gw.mine_info[int(mines[0]["id"])] = {"crews": 3, "capacity": 3}  # full
    gw.mine_info[int(mines[1]["id"])] = {"crews": 1, "capacity": 3}  # available
    assert TutorialTask(gw, TutorialProfile(auto_economy=False)).run_step() == "tutorial_mining_sent"
    sent = [c for c in gw.calls if c[0] == "start_harvest"]
    assert len(sent) == 1 and sent[0][1] == int(mines[1]["id"]) and sent[0][2] == 10

    # Step 06 adjusts arrived harvest crew
    state_06 = _make_state(
        "06",
        harvests=[{"command": "exp-1", "people": 10, "item": "wood", "delivered": False, "arrived": 500_000}],
    )
    gw_06 = _FakeTutorialGateway(state_06)
    assert TutorialTask(gw_06, TutorialProfile(auto_economy=False)).run_step() == "tutorial_harvest_adjusted"
    assert ("adjust_harvest", "exp-1", 11, "city-main") in gw_06.calls

    # Step 07 changes tax rate
    state_07 = _make_state("07", services_overrides={"governance": {"tax": 10}})
    gw_07 = _FakeTutorialGateway(state_07)
    assert TutorialTask(gw_07, TutorialProfile(auto_economy=False)).run_step() == "tutorial_tax_changed"
    assert ("district_action", "tax-rate", "20", "", "city-main") in gw_07.calls


def test_officer_steps_card_fallback_and_hall_full_guard():
    # Step 11 uses card first (without city_id)
    state_card = _make_state("11", services_overrides={"bagStock": {"hero-card-officer-5": 1}})
    gw_card = _FakeTutorialGateway(state_card)
    assert TutorialTask(gw_card, TutorialProfile()).run_step() == "tutorial_officer_card_used"
    assert ("use_inventory", "hero-card-officer-5", None) in gw_card.calls

    # Step 11 waits instead of buying ordinary officer when card fails
    state_card_err = _make_state(
        "11",
        services_overrides={
            "bagStock": {"hero-card-officer-5": 1},
            "offers": [{"id": "off-van", "kind": "Văn", "master": False, "sold": False, "price": 35}],
        },
    )
    gw_card_err = _FakeTutorialGateway(state_card_err)
    def _fail_use(item, *, city_id=None, command=None):
        gw_card_err.calls.append(("use_inventory", item, city_id))
        raise GatewayError("Lỗi mở thẻ", status=400)
    gw_card_err.use_inventory = _fail_use
    assert TutorialTask(gw_card_err, TutorialProfile(auto_economy=False)).run_step() == "tutorial_waiting"
    assert not any(c[0] == "district_action" and c[1] == "recruit" for c in gw_card_err.calls)

    # Step 13 falls back to ordinary recruit when no card
    state_rec = _make_state(
        "13",
        services_overrides={
            "bagStock": {},
            "offers": [{"id": "off-1", "kind": "Võ", "master": False, "sold": False, "price": 500}],
        },
    )
    gw_rec = _FakeTutorialGateway(state_rec)
    assert TutorialTask(gw_rec, TutorialProfile()).run_step() == "tutorial_officer_recruited"
    assert ("district_action", "recruit", "off-1", "", "city-main") in gw_rec.calls

    # Step 12 appoints idle civil officer (including live integer idle=1 & a/b/c stats)
    state_gov = _make_state(
        "12",
        officers=[
            {"id": "civ-low", "title": "Châu Vinh Thiệu", "kind": "Văn", "idle": 1, "a": 17, "b": 13, "c": 16, "quality": None},
            {"id": "civ-best", "title": "Ngô Giang Nghi", "kind": "Văn", "idle": 1, "a": 21, "b": 12, "c": 21, "quality": None},
        ],
    )
    gw_gov = _FakeTutorialGateway(state_gov)
    assert TutorialTask(gw_gov, TutorialProfile()).run_step() == "tutorial_governor_set"
    assert ("district_action", "govern", "civ-best", "", "city-main") in gw_gov.calls

    # Step 14 pauses when hall full (does not dismiss/cancel)
    state_full = _make_state(
        "14",
        services_overrides={
            "hallCount": {"count": 3, "reserved": 0, "limit": 3},
            "bagStock": {"bamboo": 5},
        },
    )
    gw_full = _FakeTutorialGateway(state_full)
    task_full = TutorialTask(gw_full, TutorialProfile())
    assert task_full.run_step() == "tutorial_waiting_hall_full"
    assert not any(c[0] == "district_action" for c in gw_full.calls)

    # Step 14 prefers free rumor before bamboo
    state_seek = _make_state(
        "14",
        services_overrides={"rumor": {"remaining": 1}, "bagStock": {"bamboo": 2}},
    )
    gw_seek = _FakeTutorialGateway(state_seek)
    assert TutorialTask(gw_seek, TutorialProfile()).run_step() == "tutorial_seek_done"
    assert ("district_action", "seek", "rumor", "", "city-main") in gw_seek.calls


def test_research_lookahead_and_chapter_5_military():
    # Step 34 chooses construction Lv.1
    state_res = _make_state("34", services_overrides={"learned": {"logging": 1}})
    gw_res = _FakeTutorialGateway(state_res)
    assert TutorialTask(gw_res, TutorialProfile(auto_economy=False)).run_step() == "tutorial_research_started"
    r_call = [c for c in gw_res.calls if c[0] == "district_action" and c[1] == "research"]
    assert r_call and r_call[0][2] == "construction"

    # Lookahead building in same chapter when current building is busy and slot is free
    state_la = _make_state(
        "02",
        row_overrides={"check": [["homes", 1, 2]]},
        city_overrides={
            "level": 2,
            "buildPassActive": True,
            "works": [{"type": "homes", "copy": 1, "target": 2, "due": 9_999_999}],
        },
    )
    gw_la = _FakeTutorialGateway(state_la)
    assert TutorialTask(gw_la, TutorialProfile(auto_economy=False)).run_step() == "tutorial_building_started"
    assert ("construction", "upgrade", "depot", 1, "city-main", None) in gw_la.calls

    # Chapter V step 47 launches grass-bandits 1 when army ready
    state_47 = _make_state(
        "47",
        services_overrides={
            "military": {
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Trương Phi",
                        "units": 150,
                        "morale": 65,
                        "status": "idle",
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 150}],
                    }
                ],
                "recruits": [],
                "jobs": [],
                "gear": {"gear:armor:1": 150},
            },
            "missions": {"camps": {"grass-bandits": {"cleared": 0, "unlocked": True}}},
        },
    )
    gw_47 = _FakeTutorialGateway(state_47)
    guard = OrderGuard()
    assert TutorialTask(gw_47, TutorialProfile(auto_economy=False), order_guard=guard).run_step() == "tutorial_campaign_launched"
    launch = [c for c in gw_47.calls if c[0] == "district_action" and c[1] == "launch-campaign"]
    assert launch and launch[0][2] == "grass-bandits"


def test_expand_guards_and_auto_economy_tax_and_reserve_pop():
    # Step 30 respects auto_expand=False
    state_30 = _make_state(
        "30",
        city_overrides={"expand": {"action": "expand", "type": "court", "copy": 1, "plots": [{"origin": 100, "x": 100, "y": 100, "direction": "Đông"}], "checks": [{"met": True, "label": "ok"}], "cost": {}}},
    )
    gw_off = _FakeTutorialGateway(state_30)
    assert TutorialTask(gw_off, TutorialProfile(auto_expand=False)).run_step() == "tutorial_waiting_expand_disabled"

    # Step 30 with no valid plots -> stops safely without moving city
    state_stuck = _make_state("30", city_overrides={"expand": {"plots": [], "checks": []}})
    gw_stuck = _FakeTutorialGateway(state_stuck)
    assert TutorialTask(gw_stuck, TutorialProfile(auto_expand=True)).run_step() == "tutorial_waiting_no_plot"
    assert not any(c[0] == "use_inventory" for c in gw_stuck.calls)

    # Step 30 with valid plots -> starts expand
    gw_exp = _FakeTutorialGateway(state_30)
    assert TutorialTask(gw_exp, TutorialProfile(auto_expand=True, auto_economy=False)).run_step() == "tutorial_expand_started"
    assert ("construction", "expand", "court", 1, "city-main", 100) in gw_exp.calls

    # Auto economy lowers tax to 0% on step 27 when people < 1250
    state_27 = _make_state(
        "27",
        row_overrides={"check": [["people", 800, 1250]]},
        city_overrides={"people": 800, "available": 40},
        services_overrides={"governance": {"tax": 10}},
    )
    gw_27 = _FakeTutorialGateway(state_27)
    assert TutorialTask(gw_27, TutorialProfile(auto_economy=True)).run_step() == "tutorial_economy_adjusted"
    assert ("district_action", "tax-rate", "0", "", "city-main") in gw_27.calls


def test_runtime_conflict_isolation_and_auto_resume_skip(tmp_path: Path):
    entry = AccountEntry(username="tester", server_id="S1")
    sess = runtime.AccountSession(entry, base_dir=tmp_path)
    state = _make_state("02")
    sess.gateway = _FakeTutorialGateway(state)
    sess.logged_in = True

    # Simulate running building & welfare tasks
    sess.engine.start("building", type("Dummy", (), {"run_step": lambda self: "ok"})(), interval=60.0)
    sess.engine.start("welfare", type("Dummy", (), {"run_step": lambda self: "ok"})(), interval=60.0)
    assert sess.engine.is_running("building")
    assert sess.engine.is_running("welfare")

    # Starting tutorial auto-stops building (conflict) while keeping welfare alive
    assert sess.start_task("tutorial") is True
    assert not sess.engine.is_running("building")
    assert sess.engine.is_running("welfare")

    # Starting conflicting task while tutorial runs raises ValueError
    with pytest.raises(ValueError, match="Hành trình Tân thủ đang chạy"):
        sess.start_task("research")
    sess.stop_task("tutorial")
    sess.stop_all()

    # Completed tutorial refuses to start (for auto_resume safety)
    state_done = _make_state("", completed=61)
    sess.gateway = _FakeTutorialGateway(state_done)
    assert sess.start_task("tutorial") is False

    # Web API exposes tutorial catalog and blocks conflicting start with 400
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    app = create_app(base_dir=tmp_path, manager=mgr, allow_no_auth=True)
    client = TestClient(app)
    resp = client.get("/api/catalogs")
    assert resp.status_code == 200
    assert resp.json()["tasks"]["tutorial"] == "Tân thủ"

    # CLI parser accepts `tutorial --once`
    args = cli.build_parser().parse_args(["tutorial", "--once", "--no-build-pass", "--no-expand", "--no-economy"])
    assert args.no_build_pass is True and args.no_expand is True and args.no_economy is True and args.once is True


def test_review_regression_fixes(tmp_path: Path):
    # 1. Step 46: calc_train_morale arg order, quick_rem, and trainingUntil/job detection
    state_46_busy = _make_state(
        "46",
        services_overrides={
            "military": {
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Trương Phi",
                        "units": 150,
                        "people": 150,
                        "morale": 20,
                        "status": "idle",
                        "trainingUntil": 9_999_999,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 150}],
                    }
                ],
                "recruits": [],
                "jobs": [],
                "gear": {},
            }
        },
    )
    gw_46_busy = _FakeTutorialGateway(state_46_busy)
    task_46_busy = TutorialTask(gw_46_busy, TutorialProfile(auto_economy=False))
    assert task_46_busy.run_step() == "tutorial_waiting"
    assert not any(c[0] == "district_action" for c in gw_46_busy.calls)

    state_46_go = _make_state(
        "46",
        resources={"grain": 1000, "wood": 50000, "stone": 50000, "iron": 50000, "gold": 50000},
        services_overrides={
            "military": {
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Trương Phi",
                        "units": 150,
                        "people": 150,
                        "morale": 20,
                        "quickTraining": 2,
                        "status": "idle",
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 150}],
                    }
                ],
                "recruits": [],
                "jobs": [],
                "gear": {},
            }
        },
    )
    gw_46_go = _FakeTutorialGateway(state_46_go)
    assert TutorialTask(gw_46_go, TutorialProfile(auto_economy=False)).run_step() == "tutorial_training"
    train_call = [c for c in gw_46_go.calls if c[0] == "district_action" and c[1] == "train-army"]
    assert train_call and train_call[0][3] == "1~60~1~2"

    # 2. Step 45: already-equipped armor does NOT craft gear:armor:1
    state_45_eq = _make_state(
        "45",
        services_overrides={
            "military": {
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Trương Phi",
                        "units": 150,
                        "morale": 20,
                        "status": "idle",
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 150, "gear": ["gear:armor:1", None, None]}],
                    }
                ],
                "recruits": [],
                "jobs": [],
                "gear": {"gear:armor:1": 0},
            }
        },
    )
    gw_45_eq = _FakeTutorialGateway(state_45_eq)
    assert TutorialTask(gw_45_eq, TutorialProfile(auto_economy=False)).run_step() == "tutorial_waiting"
    assert not any(c[0] == "district_action" and c[1] == "craft" for c in gw_45_eq.calls)

    # 3. Auto economy restores tax 20% -> 10% and preserves primary waiting_reason
    state_tax20 = _make_state(
        "09",
        city_overrides={"people": 200, "available": 60},
        services_overrides={"governance": {"tax": 20}},
    )
    gw_tax20 = _FakeTutorialGateway(state_tax20)
    assert TutorialTask(gw_tax20, TutorialProfile(auto_economy=True)).run_step() == "tutorial_economy_adjusted"
    assert ("district_action", "tax-rate", "10", "", "city-main") in gw_tax20.calls

    state_preserve = _make_state(
        "29",
        city_overrides={"people": 100, "available": 100},
        services_overrides={"governance": {"tax": 10}},
    )
    gw_preserve = _FakeTutorialGateway(state_preserve)
    mines = find_nearby_mines(200, 200, "wood", sector_radius=1)
    for m in mines[:8]:
        gw_preserve.mine_info[int(m["id"])] = {"crews": 5, "capacity": 5}
    task_preserve = TutorialTask(gw_preserve, TutorialProfile(auto_economy=True))
    assert task_preserve.run_step() == "tutorial_waiting"
    assert "Bước 29" in task_preserve.waiting_reason
    assert not any(c[0] == "start_harvest" for c in gw_preserve.calls)

    # 4. _pick_best_mine returns None when all probed mines are full
    from dthienha.tasks.tutorial import _pick_best_expand_plot

    assert task_preserve._pick_best_mine(state_preserve["city"], "wood", set(), "city-main") is None

    # 5. _pick_best_expand_plot decodes packed origin when x/y omitted
    packed_a = 100 * 65536 + 100
    packed_b = 200 * 65536 + 200
    chosen = _pick_best_expand_plot([{"origin": packed_a}, {"origin": packed_b}])
    assert chosen is not None and chosen["origin"] in (packed_a, packed_b)

    # 6. Lookahead does NOT run when current building is NOT in progress
    state_no_la = _make_state(
        "02",
        row_overrides={"check": [["homes", 1, 2]]},
        city_overrides={"level": 2, "buildPassActive": True, "works": []},
        resources={"grain": 50000, "wood": 130, "stone": 100, "iron": 50000, "gold": 50000},
        buildings=[
            {"type": "homes", "copy": 1, "level": 1, "upgrade": {"action": "upgrade", "reason": "Thiếu điều kiện", "cost": {"wood": 100, "stone": 50}}},
            {"type": "depot", "copy": 1, "level": 1, "upgrade": {"action": "upgrade", "cost": {"wood": 10, "stone": 10}}},
        ],
    )
    gw_no_la = _FakeTutorialGateway(state_no_la)
    assert TutorialTask(gw_no_la, TutorialProfile(auto_economy=False)).run_step() == "tutorial_waiting"
    assert not any(c[0] == "construction" for c in gw_no_la.calls)

    # 7. Prosperity filler does NOT run while milestones unclaimed or main building unmet
    state_26 = _make_state(
        "26",
        row_overrides={"check": [["prosperity", 800, 1600]]},
        progress={},
        claims={},
        buildings=[
            {"type": "court", "copy": 1, "level": 10, "upgrade": {"action": "upgrade", "cost": {"wood": 500}}},
            {"type": "homes", "copy": 2, "level": 1, "upgrade": {"action": "upgrade", "cost": {"wood": 50}}},
        ],
    )
    gw_26 = _FakeTutorialGateway(state_26)
    assert TutorialTask(gw_26, TutorialProfile(auto_economy=False)).run_step() == "tutorial_waiting"
    assert not any(c[0] == "construction" for c in gw_26.calls)

    # 8. Runtime ignores stale waiting_reason after stop_task("tutorial") & prioritizes tutorial on resume
    entry = AccountEntry(username="rev", server_id="S1")
    sess = runtime.AccountSession(entry, base_dir=tmp_path)
    sess.gateway = _FakeTutorialGateway(_make_state("02"))
    sess.logged_in = True
    sess._set_tutorial_waiting_reason("stale-reason")
    assert sess.to_summary()["tutorial_waiting_reason"] == ""
    sess._resume_tasks = ["building", "tutorial"]
    sess._maybe_resume_tasks()
    assert sess.engine.is_running("tutorial")
    assert not sess.engine.is_running("building")
    sess.stop_all()


def test_live_contract_regression_fixes():
    from dthienha import world_mines
    from dthienha.tasks.tutorial import _build_slots_for_city, _extract_coin

    # 1. _extract_coin prefers lord.coin (total Coin + DCoin) over funds.coin
    assert _extract_coin({"lord": {"coin": 50, "funds": {"coin": 0, "dcoin": 50}}}) == 50
    assert _extract_coin({"lord": {"funds": {"coin": 20, "dcoin": 30}}}) == 50

    # 2. _build_slots_for_city reads services.governance.slots
    assert _build_slots_for_city({"level": 1}, {"governance": {"slots": 3}}) == 3
    assert _build_slots_for_city({"level": 2}, {"governance": {"slots": 2}}) == 2
    assert _build_slots_for_city({"level": 1}, {"governance": {"slots": 1}}) == 1

    # 3. _pick_economy_resource handles dict resourceFlow.grain = {"rate": -12, ...}
    state_flow = _make_state("09", resource_flow={"grain": {"rate": -12, "hours": 100}})
    task_flow = TutorialTask(_FakeTutorialGateway(state_flow), TutorialProfile(auto_economy=True))
    assert task_flow._pick_economy_resource(state_flow, "09") == "grain"

    # 4. Step 14 reads services.freeRumor (not only services.rumor)
    state_fr = _make_state(
        "14",
        services_overrides={"freeRumor": {"remaining": 2, "cap": 3}, "bagStock": {"bamboo": 5}},
    )
    gw_fr = _FakeTutorialGateway(state_fr)
    assert TutorialTask(gw_fr, TutorialProfile()).run_step() == "tutorial_seek_done"
    assert ("district_action", "seek", "rumor", "", "city-main") in gw_fr.calls

    # 5. Cold-start world_mines.find_nearby_mines must not deadlock on _CACHE_LOCK
    world_mines._TERRAIN_CACHE = None
    world_mines._MINES_CACHE = None
    import threading
    done = threading.Event()
    result_box: list[Any] = []

    def _run():
        result_box.append(world_mines.find_nearby_mines(370, 411, "wood", sector_radius=1))
        done.set()

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    assert done.wait(timeout=5.0), "world_mines.find_nearby_mines deadlocked on cold start!"
    assert result_box and result_box[0]


def test_tutorial_realtime_ws_progress_updates(tmp_path: Path):
    events: list[tuple[str, str, dict[str, Any]]] = []
    entry = AccountEntry(username="rtuser", server_id="S1")
    sess = runtime.AccountSession(
        entry,
        base_dir=tmp_path,
        event_cb=lambda key, ev, payload: events.append((key, ev, payload)),
    )
    st_02 = _make_state("02", completed=2)
    gw = _FakeTutorialGateway(st_02)
    sess.gateway = gw
    sess.logged_in = True

    task = TutorialTask(
        gw,
        TutorialProfile(auto_economy=False),
        status_cb=sess._set_tutorial_waiting_reason,
        progress_cb=sess._set_tutorial_progress,
    )
    task.run_step()
    assert sess.to_summary()["tutorial"]["current"] == "02"
    assert sess.to_summary()["tutorial"]["completed"] == 2
    status_evs = [p for _k, ev, p in events if ev == "status_changed"]
    assert status_evs and status_evs[-1]["tutorial"]["current"] == "02"

    # Unchanged state must not spam status_changed
    prev_count = len(status_evs)
    task.run_step()
    assert len([p for _k, ev, p in events if ev == "status_changed"]) == prev_count

    # Advancing to step 03 emits status_changed with new progress
    gw.state = _make_state("03", completed=3)
    task.run_step()
    status_evs = [p for _k, ev, p in events if ev == "status_changed"]
    assert len(status_evs) == prev_count + 1
    assert status_evs[-1]["tutorial"]["current"] == "03"
    assert status_evs[-1]["tutorial"]["completed"] == 3

    # Completing tutorial emits done=True
    gw.state = _make_state("", completed=61)
    assert task.run_step() == "tutorial_completed"
    status_evs = [p for _k, ev, p in events if ev == "status_changed"]
    assert status_evs[-1]["tutorial"]["done"] is True

    # Web UI wires #tut-step-text and #tut-progress-bar live updates from acc?.tutorial
    app_js = Path("dthienha/web/static/app.js").read_text(encoding="utf-8")
    assert 'id="tut-step-text"' in app_js
    assert 'id="tut-progress-bar"' in app_js
    assert "acc?.tutorial" in app_js


def test_step_43_and_44_recruits_shape_and_auto_recruit():
    import json as _json

    # 1. Step 44 reads live recruits shape (id="infantry", without trailing underscore)
    state_44_live = _make_state(
        "44",
        officers=[{"id": "vo-1", "title": "Triệu Vân", "kind": "Võ", "idle": 1, "level": 1, "a": 20, "b": 20, "c": 20}],
        services_overrides={
            "military": {
                "armies": [],
                "recruits": [{"id": "infantry", "name": "Bộ binh", "count": 150}],
                "jobs": [],
                "gear": {},
            }
        },
    )
    gw_44 = _FakeTutorialGateway(state_44_live)
    assert TutorialTask(gw_44, TutorialProfile(auto_economy=False)).run_step() == "tutorial_army_saved"
    save_calls = [c for c in gw_44.calls if c[0] == "district_action" and c[1] == "save-army"]
    assert save_calls
    parsed = _json.loads(save_calls[0][3])
    assert parsed[0] == "vo-1"
    assert parsed[2] == [["infantry", 150]]

    # 2. Step 44 auto-recruits when reserve recruits list is empty
    state_44_empty = _make_state(
        "44",
        city_overrides={"available": 200},
        resources={"grain": 50000, "wood": 50000, "stone": 50000, "iron": 50000, "gold": 5000},
        officers=[{"id": "vo-1", "title": "Triệu Vân", "kind": "Võ", "idle": 1, "level": 1}],
        services_overrides={
            "military": {
                "armies": [],
                "recruits": [],
                "jobs": [],
                "gear": {},
                "availableUnits": [
                    {"copy": 1, "units": [{"id": "infantry_1", "population": 1, "price": {"gold": 20}}]}
                ],
            }
        },
    )
    gw_empty = _FakeTutorialGateway(state_44_empty)
    assert TutorialTask(gw_empty, TutorialProfile(auto_economy=False)).run_step() == "tutorial_recruited"
    assert ("district_action", "recruit-troops", "infantry_1", "1~150", "city-main") in gw_empty.calls

    # 3. Step 43 clamps recruit quantity by Gold via calc_recruit_max
    state_43_gold = _make_state(
        "43",
        row_overrides={"check": [["recruits", 0, 150]]},
        city_overrides={"available": 200},
        resources={"grain": 50000, "wood": 50000, "stone": 50000, "iron": 50000, "gold": 1000},
        services_overrides={
            "military": {
                "armies": [],
                "recruits": [],
                "jobs": [],
                "gear": {},
                "availableUnits": [
                    {"copy": 1, "units": [{"id": "infantry_1", "population": 1, "price": {"gold": 20}}]}
                ],
            }
        },
    )
    gw_43 = _FakeTutorialGateway(state_43_gold)
    assert TutorialTask(gw_43, TutorialProfile(auto_economy=False)).run_step() == "tutorial_recruited"
    assert ("district_action", "recruit-troops", "infantry_1", "1~50", "city-main") in gw_43.calls
