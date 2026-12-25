"""Tests for dthienha.military and barracks/formation helpers."""

import json

from dthienha.catalog import (
    barracks_slots_for_level,
    barracks_training_slots,
    calc_officer_capacity,
    calc_recruit_max,
    calc_troop_load,
    counter_formation,
    effective_train_goal,
    normalize_gear_signature,
)
from dthienha.military import (
    balance_selected_squads,
    calc_gear_limited_troop_cap,
    equip_army_gear,
    evaluate_transfer,
    plan_balance_transfers,
    provision_squads,
    refill_selected_squads,
    release_army,
    save_army,
    summarize_military_state,
    train_army_morale,
    transfer_troops,
)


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


def test_officer_capacity_load_signature_and_recruit_max():
    # Kiểm tra công thức Us(level, leadership)
    assert calc_officer_capacity(1, 0) > 1000
    assert calc_officer_capacity(10, 10) > calc_officer_capacity(10, 0)
    assert calc_troop_load({"infantry": 100, "archery": 50, "cavalry": 0, "siege": 10}) == 200
    assert normalize_gear_signature(["gear:armor:1", "gear:weapon:2", "gear:mount:1"]) == (
        "gear:armor:1",
        "gear:mount:1",
        "gear:weapon:2",
    )
    unit_spec = {"population": 2, "price": {"gold": 100}}
    assert calc_recruit_max(unit_spec, 500, 15000, reserve_pop=100, reserve_gold=5000) == 100


def test_save_equip_release_transfer_payloads():
    gw = _FakeGateway({})
    save_army(
        gw,
        "c1",
        "vo1",
        "van1",
        {"siege": 2, "infantry": 100, "cavalry": 50},
        army_id="a1",
        default_formation="co",
        default_tactic="guard",
        retreat_below=30,
        default_plan="flood",
    )
    assert gw.calls[-1][:2] == ("save-army", "a1")
    assert json.loads(gw.calls[-1][2]) == [
        "vo1",
        "van1",
        [["infantry", 100], ["cavalry", 50], ["siege", 2]],
        "co",
        "guard",
        30,
        "flood",
    ]

    # Không có Mưu sĩ -> defaultPlan luôn rỗng
    save_army(gw, "c1", "vo1", None, {"infantry": 10}, default_plan="flood")
    assert json.loads(gw.calls[-1][2])[6] == ""

    equip_army_gear(
        gw,
        "c1",
        "a1",
        [("infantry_1", ["gear:armor:1", None, "gear:weapon:1"]), ("siege_1", ["gear:core:1", "gear:armor:1", None])],
    )
    assert gw.calls[-1][:2] == ("equip", "a1")
    assert json.loads(gw.calls[-1][2]) == [
        ["infantry_1", ["gear:armor:1", None, "gear:weapon:1"]],
        ["siege_1", ["gear:core:1", None, None]],
    ]

    release_army(gw, "c1", "a1")
    assert gw.calls[-1][:3] == ("release-army", "a1", "")

    transfer_troops(gw, "c1", "a1", "a2", "infantry", 50, release=False)
    assert gw.calls[-1][:2] == ("transfer-troops", "a1")
    assert json.loads(gw.calls[-1][2]) == ["a2", "infantry", 50, False]


def test_gear_cap_and_evaluate_transfer():
    groups = [
        {"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": ["gear:armor:1", "gear:weapon:1", None]},
        {"unit": "archery_1", "kind": "archery", "count": 50, "gear": ["gear:weapon:1", None, None]},
    ]
    cap, bottlenecks = calc_gear_limited_troop_cap(
        groups,
        {"gear:armor:1": 200, "gear:weapon:1": 30},
        "infantry",
        {"infantry": 100, "archery": 50},
    )
    # gear:weapon:1 tổng = 30 + 100 + 50 = 180; archery dùng 50 -> còn 130 cho infantry
    assert cap == 130
    assert bottlenecks == ["gear:weapon:1"]

    a1 = {
        "id": "a1",
        "officer": "vo1",
        "officerTitle": "A",
        "status": "idle",
        "stationed": True,
        "load": 200,
        "capacity": 500,
        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 200, "gear": ["gear:armor:1", "gear:weapon:1", None]}],
    }
    a2 = {
        "id": "a2",
        "officer": "vo2",
        "officerTitle": "B",
        "status": "idle",
        "stationed": True,
        "load": 450,
        "capacity": 500,
        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": ["gear:armor:1", None, "gear:weapon:1"]}],
    }
    ev = evaluate_transfer(a1, a2, "infantry")
    assert ev["error"] == ""
    assert ev["max"] == 50

    a2_diff = {**a2, "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": ["gear:armor:2", None, None]}]}
    assert evaluate_transfer(a1, a2_diff, "infantry")["max"] == 0


def test_refill_selected_squads_deficit_only_reserves_gear_and_locks():
    state = {
        "resources": {"gold": 10000, "grain": 5000},
        "city": {"id": "c1", "title": "Càn", "available": 300, "buildings": [{"type": "barracks", "copy": 1, "level": 5}]},
        "services": {
            "technology": {"leadership": 0},
            "military": {
                "armyLimit": 5,
                "jobs": [],
                "recruits": [{"id": "infantry", "name": "Bộ binh", "count": 50}],
                "availableUnits": [
                    {
                        "copy": 1,
                        "units": [
                            {"id": "infantry_1", "name": "Bộ binh", "type": "infantry", "tier": 1, "required": 1, "population": 1, "price": {"gold": 50}}
                        ],
                    }
                ],
                "workshops": {
                    "armory": [{"id": "gear:armor:1", "type": "armor", "tier": 1, "label": "Bì Giáp", "count": 120}]
                },
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo1",
                        "officerTitle": "A",
                        "status": "idle",
                        "stationed": True,
                        "units": 200,
                        "load": 200,
                        "capacity": 500,
                        "defaultFormation": "truy",
                        "defaultTactic": "assault",
                        "retreatBelow": 20,
                        "defaultPlan": "",
                        "groups": [
                            {"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": ["gear:armor:1", None, None]},
                            {"unit": "archery_1", "kind": "archery", "count": 100, "gear": [None, None, None]},
                        ],
                    },
                    {
                        "id": "a2",
                        "officer": "vo2",
                        "officerTitle": "B",
                        "status": "training",
                        "stationed": True,
                        "trainingUntil": 99999,
                        "units": 50,
                        "load": 50,
                        "capacity": 500,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 50, "gear": [None, None, None]}],
                    },
                ],
            },
        },
    }
    class _RecruitFakeGw(_FakeGateway):
        def district_action(self, action, target="", option="", **kwargs):
            super().district_action(action, target=target, option=option, **kwargs)
            if action == "recruit-troops":
                fam = target.split("_", 1)[0]
                qty = int(option.split("~")[1])
                recs = state["services"]["military"]["recruits"]
                for r in recs:
                    if r["id"] == fam:
                        r["count"] += qty
                        return {"ok": True}
                recs.append({"id": fam, "count": qty})
            return {"ok": True}

    gw = _RecruitFakeGw(state)
    res = refill_selected_squads(
        gw,
        "c1",
        state,
        ["a1", "a2"],
        {
            "a1": {"infantry": 300, "archery": 50},  # archery đã vượt -> KHÔNG được cắt giảm
            "a2": {"infantry": 200},  # đang training -> chờ
        },
        auto_recruit=True,
        reserve_pop=200,  # available=300 -> chỉ chiêu tối đa 100
        reserve_gold=4000,  # gold=10000 -> còn 6000/50 = 120 -> bị chặn bởi pop=100
        notify=lambda _: None,
    )
    # a1 cần thêm 200 infantry, kho Bì Giáp còn 120 -> chỉ được bù tối đa 120!
    # Dự bị có 50 -> cần chiêu 70 <= max_aff(100)
    assert res["recruited"] == {"infantry": 70}
    save_calls = [c for c in gw.calls if c[0] == "save-army"]
    assert len(save_calls) == 1
    assert save_calls[0][1] == "a1"
    saved_units = dict(json.loads(save_calls[0][2])[2])
    assert saved_units["infantry"] == 220
    assert saved_units["archery"] == 100  # giữ nguyên, không bị cắt xuống 50
    assert res["complete"] is False
    assert res["waiting_training_dues"] == [99999]
    assert any("Bì Giáp" in r for r in res["unmet_reasons"])
    assert any("đang luyện sĩ khí" in r for r in res["unmet_reasons"])


def test_refill_reports_wounded_and_missing_core_without_equip():
    state = {
        "resources": {"gold": 0},
        "city": {"id": "c1", "available": 0, "buildings": []},
        "services": {
            "military": {
                "jobs": [],
                "recruits": [],
                "armies": [
                    {"id": "a1", "officer": "vo1", "officerTitle": "W", "wounded": True, "stationed": True, "status": "idle", "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 10}]},
                    {"id": "a2", "officer": "vo2", "officerTitle": "S", "missingCore": True, "stationed": True, "status": "idle", "groups": [{"unit": "siege_1", "kind": "siege", "count": 1}]},
                ],
            }
        },
    }
    class _RecruitFakeGw(_FakeGateway):
        def district_action(self, action, target="", option="", **kwargs):
            super().district_action(action, target=target, option=option, **kwargs)
            if action == "recruit-troops":
                fam = target.split("_", 1)[0]
                qty = int(option.split("~")[1])
                recs = state["services"]["military"]["recruits"]
                for r in recs:
                    if r["id"] == fam:
                        r["count"] += qty
                        return {"ok": True}
                recs.append({"id": fam, "count": qty})
            return {"ok": True}

    gw = _RecruitFakeGw(state)
    res = refill_selected_squads(gw, "c1", state, ["a1", "a2"], {"a1": {"infantry": 50}, "a2": {"siege": 5}}, notify=lambda _: None)
    assert res["complete"] is False
    assert not any(c[0] == "equip" for c in gw.calls)
    assert any("trọng thương" in r for r in res["unmet_reasons"])
    assert any("Lõi Công thành xa" in r for r in res["unmet_reasons"])


def test_plan_and_execute_balance_transfers():
    armies = [
        {
            "id": "a1",
            "officer": "vo1",
            "officerTitle": "A",
            "status": "idle",
            "stationed": True,
            "units": 1000,
            "load": 1000,
            "capacity": 1200,
            "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 1000, "gear": ["gear:armor:1", None, None]}],
        },
        {
            "id": "a2",
            "officer": "vo2",
            "officerTitle": "B",
            "status": "idle",
            "stationed": True,
            "units": 0,
            "load": 0,
            "capacity": 400,
            "groups": [],
        },
        {
            "id": "a3",
            "officer": "vo3",
            "officerTitle": "C",
            "status": "idle",
            "stationed": True,
            "units": 500,
            "load": 500,
            "capacity": 1000,
            "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 500, "gear": ["gear:armor:2", None, None]}],
        },
    ]
    # a2 có 0 quân -> gia nhập nhóm tương thích có tổng lớn nhất (a1: 1000 > a3: 500)
    plan = plan_balance_transfers(armies, ["a1", "a2", "a3"])
    assert len(plan["transfers"]) == 1
    mv = plan["transfers"][0]
    assert (mv["from_army_id"], mv["to_army_id"], mv["family"], mv["quantity"]) == ("a1", "a2", "infantry", 400)

    # Spread < 2 -> không tạo lệnh chuyển
    balanced = [
        {**armies[0], "units": 500, "load": 500, "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 500, "gear": [None, None, None]}]},
        {**armies[1], "units": 501, "load": 501, "capacity": 1000, "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 501, "gear": [None, None, None]}]},
    ]
    assert plan_balance_transfers(balanced, ["a1", "a2"])["transfers"] == []

    # Donor floor: chỉ 2 quân tổng, chuyển 1 giữ 1 (release=False)
    tiny = [
        {**armies[0], "units": 2, "load": 2, "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 2, "gear": [None, None, None]}]},
        {**armies[1], "units": 0, "load": 0, "capacity": 100, "groups": []},
    ]
    state = {"city": {"id": "c1"}, "services": {"military": {"armies": tiny, "jobs": []}}}
    gw = _FakeGateway(state)
    out = balance_selected_squads(gw, "c1", state, ["a1", "a2"], notify=lambda _: None)
    assert len(out["transfers"]) == 1
    assert out["transfers"][0]["quantity"] == 1
    assert json.loads(gw.calls[0][2]) == ["a2", "infantry", 1, False]

    # Đội đang training nhưng lệch quân -> waiting_training_dues
    tr_armies = [
        {**armies[0], "status": "training", "trainingUntil": 55555},
        {**armies[1], "units": 100, "load": 100, "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": ["gear:armor:1", None, None]}]},
    ]
    tr_plan = plan_balance_transfers(tr_armies, ["a1", "a2"])
    assert tr_plan["waiting_training_dues"] == [55555]
    assert tr_plan["transfers"] == []


def test_summarize_military_state():
    state = {
        "resources": {"gold": 5000},
        "city": {"id": "c1", "title": "Càn", "available": 100, "buildings": [{"type": "barracks", "copy": 1, "level": 5}]},
        "services": {
            "technology": {"leadership": 2},
            "military": {
                "armyLimit": 3,
                "jobs": [{"army": "a1", "due": 12345}],
                "officers": [
                    {"id": "vo1", "title": "Quan Vũ", "kind": "Võ", "level": 10, "quality": 5},
                    {"id": "van1", "title": "Gia Cát", "kind": "Văn", "level": 10, "quality": 5},
                ],
                "recruits": [{"id": "infantry", "name": "Bộ binh", "count": 20}],
                "availableUnits": [{"copy": 1, "units": [{"id": "infantry_1", "name": "Bộ binh", "type": "infantry", "population": 1, "price": {"gold": 50}}]}],
                "workshops": {"armory": [{"id": "gear:armor:1", "type": "armor", "tier": 1, "label": "Bì Giáp", "count": 10}]},
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo1",
                        "officerTitle": "Quan Vũ",
                        "status": "idle",
                        "stationed": True,
                        "units": 100,
                        "morale": 80,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": ["gear:armor:1", None, None]}],
                    }
                ],
            },
        },
    }
    ms = summarize_military_state(state)
    assert ms["army_limit"] == 3
    assert ms["leadership_tech"] == 2
    assert ms["officers"][0]["capacity"] == calc_officer_capacity(10, 2)
    assert ms["armies"][0]["edit_locked"] is True  # do có trong jobs
    assert ms["armies"][0]["equip_locked"] is False
    assert ms["recruitable_units"][0]["max_affordable"] == 100


def test_refill_shared_gear_same_army_no_double_subtraction():
    state = {
        "resources": {"gold": 0, "grain": 0},
        "city": {"id": "c1", "available": 0, "buildings": []},
        "services": {
            "military": {
                "jobs": [],
                "recruits": [
                    {"id": "infantry", "name": "Bộ binh", "count": 100},
                    {"id": "archery", "name": "Cung thủ", "count": 100},
                ],
                "workshops": {
                    "armory": [{"id": "gear:armor:1", "type": "armor", "tier": 1, "label": "Bì Giáp", "count": 60}]
                },
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo1",
                        "officerTitle": "A",
                        "status": "idle",
                        "stationed": True,
                        "units": 200,
                        "load": 200,
                        "capacity": 1000,
                        "groups": [
                            {"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": ["gear:armor:1", None, None]},
                            {"unit": "archery_1", "kind": "archery", "count": 100, "gear": ["gear:armor:1", None, None]},
                        ],
                    }
                ],
            }
        },
    }
    gw = _FakeGateway(state)
    res = refill_selected_squads(
        gw,
        "c1",
        state,
        ["a1"],
        {"a1": {"infantry": 150, "archery": 150}},
        auto_recruit=False,
        notify=lambda _: None,
    )
    # 60 Bì Giáp dư: infantry lấy 50 -> archery PHẢI lấy được đúng 10 còn lại (KHÔNG phải 0)
    save_calls = [c for c in gw.calls if c[0] == "save-army"]
    assert len(save_calls) == 1
    saved_units = dict(json.loads(save_calls[0][2])[2])
    assert saved_units["infantry"] == 150
    assert saved_units["archery"] == 110
    assert res["complete"] is False


def test_equip_rejects_invalid_siege_core_and_edit_lock_checks_training_status():
    import pytest
    from dthienha.military import is_army_locked_for_edit

    gw = _FakeGateway({})
    with pytest.raises(ValueError, match="gear:core:1"):
        equip_army_gear(gw, "c1", "a1", [("siege_1", ["gear:armor:1", None, None])])

    # status == "training" khóa chỉnh sửa kể cả khi jobs rỗng
    assert is_army_locked_for_edit({"id": "a1", "status": "training", "stationed": True}, []) is True
    # Craft job không khóa chỉnh sửa đội quân
    assert is_army_locked_for_edit({"id": "a1", "status": "idle", "stationed": True}, [{"army": "a1", "workshop": "armory"}]) is False


def test_plan_balance_training_ignores_ineligible_wounded_army():
    armies = [
        {
            "id": "a1",
            "officer": "vo1",
            "officerTitle": "Train",
            "status": "training",
            "trainingUntil": 55555,
            "stationed": True,
            "units": 500,
            "load": 500,
            "capacity": 1000,
            "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 500, "gear": [None, None, None]}],
        },
        {
            "id": "a2",
            "officer": "vo2",
            "officerTitle": "Wounded",
            "status": "idle",
            "wounded": True,
            "stationed": True,
            "units": 100,
            "load": 100,
            "capacity": 1000,
            "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": [None, None, None]}],
        },
    ]
    plan = plan_balance_transfers(armies, ["a1", "a2"])
    assert plan["waiting_training_dues"] == []
    assert plan["transfers"] == []


def test_scale_counts_proportionally_and_resolve_shared_squad_plan():
    from dthienha.military import resolve_shared_squad_plan, scale_counts_proportionally

    # Exact ratio 2:1:1 scaled to 3000 -> 1500/750/750
    assert scale_counts_proportionally({"infantry": 2000, "cavalry": 1000, "archery": 1000}, 3000) == {
        "infantry": 1500,
        "cavalry": 750,
        "archery": 750,
    }
    # Weights already <= cap are left untouched (never scaled up)
    assert scale_counts_proportionally({"infantry": 1, "cavalry": 1, "archery": 1}, 10) == {
        "infantry": 1,
        "cavalry": 1,
        "archery": 1,
    }
    # Largest-remainder tie handling -> sum equals cap exactly
    scaled_odd = scale_counts_proportionally({"infantry": 10, "cavalry": 10, "archery": 10}, 10)
    assert sum(scaled_odd.values()) == 10
    assert scaled_odd == {"infantry": 4, "cavalry": 3, "archery": 3}

    # Q10 conflict: shared 2000/1000/1000, officer cap=3000, army already holds 2000 infantry (spare=1000)
    army_surplus = {
        "id": "a1",
        "capacity": 3000,
        "load": 2000,
        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 2000, "gear": [None, None, None]}],
    }
    plan = resolve_shared_squad_plan(army_surplus, {"infantry": 2000, "cavalry": 1000, "archery": 1000})
    assert plan["scaled_by_capacity"] is True
    assert plan["scaled_by_spare"] is True
    assert plan["deficit"] == {"cavalry": 500, "archery": 500}

    # Existing siege occupies 5 load/unit and must be preserved untouched
    army_siege = {
        "id": "a2",
        "capacity": 1000,
        "load": 500,
        "groups": [{"unit": "siege_1", "kind": "siege", "count": 100, "gear": ["gear:core:1", None, None]}],
    }
    plan_siege = resolve_shared_squad_plan(army_siege, {"infantry": 600, "cavalry": 200, "archery": 200})
    assert plan_siege["scaled_by_capacity"] is False
    assert plan_siege["scaled_by_spare"] is True
    assert plan_siege["deficit"] == {"infantry": 300, "cavalry": 100, "archery": 100}

    # Zero spare load -> empty deficit
    army_full = {
        "id": "a3",
        "capacity": 1000,
        "load": 1000,
        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 1000, "gear": [None, None, None]}],
    }
    plan_full = resolve_shared_squad_plan(army_full, {"infantry": 500, "cavalry": 500, "archery": 500})
    assert plan_full["deficit"] == {}


def test_refill_shared_mode_non_destructive_skips_busy_and_marks_complete_on_capacity_scale():
    state = {
        "resources": {"gold": 0, "grain": 5000},
        "city": {"id": "c1", "title": "Càn", "available": 0, "buildings": []},
        "services": {
            "technology": {"leadership": 0},
            "military": {
                "armyLimit": 5,
                "jobs": [],
                "recruits": [
                    {"id": "infantry", "name": "Bộ binh", "count": 5000},
                    {"id": "cavalry", "name": "Kỵ binh", "count": 5000},
                    {"id": "archery", "name": "Cung thủ", "count": 5000},
                ],
                "availableUnits": [],
                "workshops": {},
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo1",
                        "officerTitle": "A",
                        "status": "idle",
                        "stationed": True,
                        "units": 2100,
                        "load": 2500,  # 2000 inf + 100 siege (500 load)
                        "capacity": 3000,  # spare 500
                        "groups": [
                            {"unit": "infantry_1", "kind": "infantry", "count": 2000, "gear": [None, None, None]},
                            {"unit": "siege_1", "kind": "siege", "count": 100, "gear": ["gear:core:1", None, None]},
                        ],
                    },
                    {
                        "id": "a2",
                        "officer": "vo2",
                        "officerTitle": "B",
                        "status": "idle",
                        "stationed": True,
                        "units": 0,
                        "load": 0,
                        "capacity": 2000,
                        "groups": [],
                    },
                    {
                        "id": "a3",
                        "officer": "vo3",
                        "officerTitle": "Busy",
                        "status": "fighting",
                        "stationed": False,
                        "units": 100,
                        "load": 100,
                        "capacity": 4000,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": [None, None, None]}],
                    },
                ],
            },
        },
    }
    gw = _FakeGateway(state)
    res = refill_selected_squads(
        gw,
        "c1",
        state,
        ["a1", "a2", "a3"],
        {},
        refill_mode="shared",
        shared_targets={"infantry": 2000, "cavalry": 1000, "archery": 1000},
        notify=lambda _: None,
    )
    save_calls = [c for c in gw.calls if c[0] == "save-army"]
    assert [c[1] for c in save_calls] == ["a1", "a2"]
    u_a1 = dict(json.loads(save_calls[0][2])[2])
    assert u_a1 == {"infantry": 2000, "cavalry": 250, "archery": 250, "siege": 100}
    u_a2 = dict(json.loads(save_calls[1][2])[2])
    assert u_a2 == {"infantry": 1000, "cavalry": 500, "archery": 500}
    assert any("Busy" in r for r in res["unmet_reasons"])

    # When only capacity-scaled idle squads are selected -> complete=True (not blocked by capacity)
    gw2 = _FakeGateway(state)
    res2 = refill_selected_squads(
        gw2,
        "c1",
        state,
        ["a1", "a2"],
        {},
        refill_mode="shared",
        shared_targets={"infantry": 2000, "cavalry": 1000, "archery": 1000},
        notify=lambda _: None,
    )
    assert res2["complete"] is True
    assert res2["unmet_reasons"] == []

    # Squad without officer (capacity == 0) must report unmet reason instead of silent skip
    state["services"]["military"]["armies"].append(
        {"id": "a4", "officer": "", "officerTitle": "NoOfficer", "status": "idle", "stationed": True, "units": 0, "load": 0, "capacity": 0, "groups": []}
    )
    gw3 = _FakeGateway(state)
    res3 = refill_selected_squads(
        gw3,
        "c1",
        state,
        ["a4"],
        {},
        refill_mode="shared",
        shared_targets={"infantry": 500, "cavalry": 0, "archery": 0},
        notify=lambda _: None,
    )
    assert res3["complete"] is False
    assert any("chưa có Võ tướng" in r for r in res3["unmet_reasons"])


def test_cli_army_apply_shared_and_thao_phat_refill_mode(monkeypatch, tmp_path, capsys):
    from dthienha import cli, runtime

    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"gold": 0, "grain": 5000},
        "city": {"id": "c1", "title": "Càn", "available": 0, "buildings": []},
        "services": {
            "technology": {"leadership": 0},
            "military": {
                "armyLimit": 5,
                "jobs": [],
                "recruits": [
                    {"id": "infantry", "name": "Bộ binh", "count": 5000},
                    {"id": "cavalry", "name": "Kỵ binh", "count": 5000},
                    {"id": "archery", "name": "Cung thủ", "count": 5000},
                ],
                "availableUnits": [],
                "workshops": {},
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo1",
                        "officerTitle": "A",
                        "status": "idle",
                        "stationed": True,
                        "units": 100,
                        "load": 100,
                        "capacity": 2000,
                        "morale": 90,
                        "combatReady": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": [None, None, None]}],
                    },
                    {
                        "id": "a2",
                        "officer": "vo2",
                        "officerTitle": "BusyTrain",
                        "status": "training",
                        "stationed": True,
                        "units": 50,
                        "load": 50,
                        "capacity": 2000,
                        "morale": 40,
                        "combatReady": False,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 50, "gear": [None, None, None]}],
                    },
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
        },
    }
    gw = _FakeGateway(state)
    monkeypatch.setattr(cli, "_authenticate", lambda _args, _cfg: (gw, "quilia", "S1"))
    monkeypatch.setattr(cli, "ProfileStore", lambda u, s: runtime.ProfileStore(u, s, base_dir=tmp_path))

    args_apply = cli.build_parser().parse_args(
        ["army", "--action", "apply-shared", "--army-ids", "a1,a2", "--infantry", "600", "--cavalry", "200", "--archery", "200"]
    )
    assert args_apply.func(args_apply) == 0
    out = capsys.readouterr().out
    assert "BusyTrain" in out
    assert "đang luyện sĩ khí" in out
    save_calls = [c for c in gw.calls if c[0] == "save-army"]
    assert len(save_calls) == 1
    assert dict(json.loads(save_calls[0][2])[2]) == {"infantry": 600, "cavalry": 200, "archery": 200}

    gw.calls.clear()
    args_tp = cli.build_parser().parse_args(
        [
            "thao-phat",
            "--once",
            "--army-ids", "a1",
            "--auto-refill",
            "--refill-mode", "shared",
            "--shared-infantry", "800",
            "--shared-cavalry", "400",
            "--shared-archery", "400",
        ]
    )
    assert args_tp.func(args_tp) == 0
    save_calls_tp = [c for c in gw.calls if c[0] == "save-army"]
    assert len(save_calls_tp) == 1
    assert dict(json.loads(save_calls_tp[0][2])[2]) == {"infantry": 800, "cavalry": 400, "archery": 400}


def test_summarize_military_state_reads_wounded_and_healing_from_state_officers():
    healing_ts = 1766642400000
    state = {
        "city": {"id": "c1", "title": "Châu", "available": 1000, "buildings": [{"type": "barracks", "copy": 1, "level": 10}]},
        "resources": {"gold": 50000},
        "officers": [
            {"id": "vo1", "title": "Quan Vũ", "kind": "Võ", "level": 50, "injured": 9007199254740991, "idle": False},
            {"id": "vo2", "title": "Trương Phi", "kind": "Võ", "level": 45, "injured": healing_ts, "idle": False},
            {"id": "vo3", "title": "Triệu Vân", "kind": "Võ", "level": 48, "injured": None, "idle": True},
        ],
        "services": {
            "technology": {"leadership": 5},
            "military": {
                "armyLimit": 5,
                "jobs": [],
                "recruits": [],
                "officers": [
                    {"id": "vo1", "title": "Quan Vũ", "kind": "Võ", "quality": 5, "level": 50, "unavailable": False},
                    {"id": "vo2", "title": "Trương Phi", "kind": "Võ", "quality": 5, "level": 45, "unavailable": False},
                    {"id": "vo3", "title": "Triệu Vân", "kind": "Võ", "quality": 5, "level": 48, "unavailable": False},
                ],
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo1",
                        "officerTitle": "Quan Vũ",
                        "status": "idle",
                        "stationed": True,
                        "units": 500,
                        "load": 500,
                        "capacity": 2000,
                        "morale": 100,
                        "wounded": False,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 500, "gear": [None, None, None]}],
                    },
                    {
                        "id": "a2",
                        "officer": "vo2",
                        "officerTitle": "Trương Phi",
                        "status": "idle",
                        "stationed": True,
                        "units": 500,
                        "load": 500,
                        "capacity": 2000,
                        "morale": 100,
                        "wounded": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 500, "gear": [None, None, None]}],
                    },
                    {
                        "id": "a3",
                        "officer": "vo3",
                        "officerTitle": "Triệu Vân",
                        "status": "idle",
                        "stationed": True,
                        "units": 500,
                        "load": 500,
                        "capacity": 2000,
                        "morale": 100,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 500, "gear": [None, None, None]}],
                    },
                ],
            },
        },
    }
    mil = summarize_military_state(state)
    off_by_id = {o["id"]: o for o in mil["officers"]}
    assert off_by_id["vo1"]["unavailable"] is True
    assert off_by_id["vo1"]["wounded"] is True
    assert off_by_id["vo1"]["healing"] is False
    assert off_by_id["vo1"]["healing_until"] is None
    assert off_by_id["vo1"]["status"] == "wounded"
    assert off_by_id["vo1"]["status_label"] == "Trọng thương"

    assert off_by_id["vo2"]["unavailable"] is True
    assert off_by_id["vo2"]["wounded"] is True
    assert off_by_id["vo2"]["healing"] is True
    assert off_by_id["vo2"]["healing_until"] == healing_ts
    assert off_by_id["vo2"]["status"] == "healing"
    assert off_by_id["vo2"]["status_label"] == "Đang chữa trị"

    assert off_by_id["vo3"]["unavailable"] is False
    assert off_by_id["vo3"]["wounded"] is False
    assert off_by_id["vo3"]["healing"] is False
    assert off_by_id["vo3"]["healing_until"] is None

    army_by_id = {a["id"]: a for a in mil["armies"]}
    assert army_by_id["a1"]["wounded"] is True
    assert army_by_id["a1"]["healing"] is False
    assert army_by_id["a1"]["healing_until"] is None
    assert army_by_id["a1"]["ready"] is False
    assert army_by_id["a1"]["equip_locked"] is True
    assert army_by_id["a1"]["transfer_eligible"] is False

    assert army_by_id["a2"]["wounded"] is True
    assert army_by_id["a2"]["healing"] is True
    assert army_by_id["a2"]["healing_until"] == healing_ts
    assert army_by_id["a2"]["ready"] is False

    assert army_by_id["a3"]["wounded"] is False
    assert army_by_id["a3"]["healing"] is False
    assert army_by_id["a3"]["ready"] is True


def test_resolve_officer_status_handles_integer_idle_and_army_commander():
    from dthienha.military import resolve_officer_status

    assert resolve_officer_status({"id": "o1", "idle": 1}, {}) == ("idle", "Nhàn rỗi")
    assert resolve_officer_status({"id": "o2", "idle": 0}, {}) == ("busy", "Đang làm nhiệm vụ")
    assert resolve_officer_status(
        {"id": "o3", "idle": 1},
        {"military": {"armies": [{"id": "a1", "officer": "o3"}]}},
    ) == ("commander", "Chỉ huy đội quân")
