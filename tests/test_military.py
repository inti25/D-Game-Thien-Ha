"""Tests for dthienha.military and barracks/formation helpers."""

import json

from dthienha.catalog import (
    barracks_slots_for_level,
    barracks_training_slots,
    counter_formation,
    effective_train_goal,
)
from dthienha.military import provision_squads, train_army_morale


class _FakeGateway:
    def __init__(self, state):
        self.state = state
        self.calls = []

    def get_state(self, city_id=None, **kwargs):
        return self.state

    def district_action(self, action, target="", option="", **kwargs):
        self.calls.append((action, target, option, kwargs))
        return {"ok": True}


def test_counter_formation_cycle():
    assert counter_formation("co") == "truy"
    assert counter_formation("hac-duc") == "cau"
    assert counter_formation("ngu-lan") == "co"
    assert counter_formation("truy") == "hac-duc"
    assert counter_formation("cau") == "ngu-lan"
    assert counter_formation("unknown", fallback="truy") == "truy"


def test_barracks_training_slots_and_effective_goal():
    assert barracks_slots_for_level(0) == 0
    assert barracks_slots_for_level(1) == 1
    assert barracks_slots_for_level(10) == 2
    assert barracks_slots_for_level(21) == 3
    assert barracks_slots_for_level(35) == 4

    buildings = [
        {"type": "barracks", "copy": 1, "level": 21},
        {"type": "barracks", "copy": 2, "level": 1},
    ]
    jobs = [{"workshop": "barracks", "copy": 1}]
    info = barracks_training_slots(buildings, jobs)
    assert info["total"] == 4
    assert info["free"] == 3
    assert info["next"] == {"slot": 3, "school": 1, "level": 21}

    # Barracks Lv.21 gains 10 + 20//3 = 16 morale/round
    assert effective_train_goal(21, 90, 100) == 0
    assert effective_train_goal(21, 50, 100) == 100


def test_provision_squads_recruits_and_assigns_without_conflict():
    state = {
        "resources": {"grain": 200000, "gold": 1000000},
        "city": {
            "id": "c1",
            "title": "Châu",
            "available": 10000,
            "buildings": [{"type": "barracks", "copy": 1, "level": 21}],
        },
        "services": {
            "military": {
                "armyLimit": 5,
                "jobs": [],
                "recruits": [],
                "officers": [
                    {"id": "vo1", "title": "Mạnh đạt", "kind": "Võ", "quality": 5, "level": 40, "leadership": 81, "unavailable": False},
                    {"id": "vo2", "title": "Ngột đột cốt", "kind": "Võ", "quality": 4, "level": 35, "leadership": 99, "unavailable": False},
                    {"id": "vo3", "title": "Phí Thành Cung", "kind": "Võ", "quality": 0, "level": 31, "leadership": 40, "unavailable": False},
                    {"id": "van1", "title": "Trần Kiểu", "kind": "Văn", "quality": 5, "level": 128, "unavailable": False},
                    {"id": "van2", "title": "Trương tùng", "kind": "Văn", "quality": 3, "level": 124, "unavailable": False},
                    {"id": "van3", "title": "Tiểu Kiều", "kind": "Văn", "quality": 3, "level": 68, "unavailable": False},
                    {"id": "van4", "title": "Lâu khuê", "kind": "Văn", "quality": 3, "level": 143, "unavailable": True},
                ],
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo_old",
                        "advisor": "van_old",
                        "status": "idle",
                        "stationed": True,
                        "groups": [{"kind": "infantry", "count": 500}, {"kind": "archery", "count": 500}],
                    },
                    {
                        "id": "a2",
                        "officer": "vo3",
                        "advisor": "van_old2",
                        "status": "idle",
                        "stationed": True,
                        "groups": [{"kind": "infantry", "count": 200}, {"kind": "archery", "count": 300}],
                    },
                ],
            }
        },
    }
    gw = _FakeGateway(state)
    res = provision_squads(
        gw,
        "c1",
        num_armies=3,
        infantry_per_army=1000,
        archery_per_army=1000,
        notify=lambda _: None,
    )
    assert res["recruited"] == {"infantry": 2300, "archery": 2200}

    recruit_calls = [c for c in gw.calls if c[0] == "recruit-troops"]
    assert recruit_calls[0][1:3] == ("infantry_1", "1~2300")
    assert recruit_calls[1][1:3] == ("archery_1", "1~2200")

    save_calls = [c for c in gw.calls if c[0] == "save-army"]
    assert len(save_calls) == 3
    # Army 1 & 2 (reused) must be saved BEFORE creating new Army 3 so vo3 is freed cleanly
    assert save_calls[0][1] in ("a1", "a2")
    assert save_calls[1][1] in ("a1", "a2")
    assert save_calls[2][1] == ""
    parsed_new = json.loads(save_calls[2][2])
    assert parsed_new[0] == "vo3"
    assert parsed_new[1] == "van3"
    assert parsed_new[2] == [["infantry", 1000], ["archery", 1000]]


def test_train_army_morale_uses_effective_goal():
    state = {
        "resources": {"grain": 50000},
        "city": {"id": "c1", "buildings": [{"type": "barracks", "copy": 1, "level": 21}]},
        "services": {
            "military": {
                "jobs": [],
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Mạnh đạt",
                        "status": "idle",
                        "units": 2000,
                        "people": 2000,
                        "morale": 50,
                        "quickTraining": 0,
                    }
                ],
            }
        },
    }
    gw = _FakeGateway(state)
    out = train_army_morale(gw, "c1", state, "a1", target_morale=100)
    assert out["started"] is True
    assert out["goal"] == 100
    assert gw.calls[0][:3] == ("train-army", "a1", "1~100~21~0")


def test_train_army_morale_one_round_goal_zero():
    state = {
        "resources": {"grain": 50000},
        "city": {"id": "c1", "buildings": [{"type": "barracks", "copy": 1, "level": 21}]},
        "services": {
            "military": {
                "jobs": [],
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Mạnh đạt",
                        "status": "idle",
                        "units": 2000,
                        "people": 2000,
                        "morale": 75,
                        "quickTraining": 0,
                    }
                ],
            }
        },
    }
    gw = _FakeGateway(state)
    out = train_army_morale(gw, "c1", state, "a1", target_morale=0)
    assert out["started"] is True
    assert out["goal"] == 0
    assert gw.calls[0][:3] == ("train-army", "a1", "1~0~21~0")

    state["services"]["military"]["armies"][0]["morale"] = 100
    gw2 = _FakeGateway(state)
    out2 = train_army_morale(gw2, "c1", state, "a1", target_morale=0)
    assert out2["started"] is False
    assert out2["reason"] == "already_at_goal"
    assert gw2.calls == []
