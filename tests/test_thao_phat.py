"""Tests for ThaoPhatTask and campaign helpers."""

import json

from dthienha.catalog import allowed_campaign_stages, calc_train_morale
from dthienha.tasks.thao_phat import ThaoPhatTask, build_launch_option, determine_campaign_phase


class _FakeGateway:
    def __init__(self, state, battle_detail=None):
        self.state = state
        self.battle_detail = battle_detail or {}
        self.district_calls = []
        self.orders = []

    def get_state(self, city_id=None, **kwargs):
        return self.state

    def district_action(self, action, target="", option="", **kwargs):
        self.district_calls.append((action, target, option, kwargs))
        return {"ok": True}

    def get_campaign_battle(self, run_id, owner_city_id=None):
        return self.battle_detail

    def send_campaign_order(self, run_id, round_num, formation, tactic, **kwargs):
        self.orders.append((run_id, round_num, formation, tactic, kwargs))
        return {"ok": True}


def test_allowed_stages_and_launch_option():
    assert allowed_campaign_stages(0) == [1]
    assert allowed_campaign_stages(5) == [4, 5, 6]
    assert json.loads(build_launch_option(["a1"], "truy", "assault", 3)) == [["a1"], "truy", "assault", 3]
    assert json.loads(build_launch_option(["a1"], "truy", "assault", 3, retreat_below=20)) == [
        ["a1"],
        "truy",
        "assault",
        3,
        None,
        20,
    ]


def test_calc_train_morale():
    res = calc_train_morale(barracks_level=1, people=100, current_morale=40, goal=60, quick_remaining=5)
    assert res["rounds"] == 2
    assert res["quick"] == 2
    assert res["grain"] == 100


def test_determine_campaign_phase():
    assert determine_campaign_phase({"returned": True}, 1000) == "done"
    assert determine_campaign_phase({"arrived": 5000}, 1000) == "march"
    assert determine_campaign_phase({"arrived": 500, "battle": {"recalledAt": 800}}, 1000) == "return"
    assert (
        determine_campaign_phase(
            {"arrived": 500, "battle": {"marching": False, "roundStart": 900, "endsAt": 5000}}, 1000
        )
        == "orders"
    )


def test_thao_phat_launches_campaign():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 5000},
        "city": {"id": "c1", "buildings": [{"type": "barracks", "copy": 1, "level": 3}]},
        "services": {
            "military": {
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Trương Phi",
                        "status": "idle",
                        "units": 120,
                        "morale": 80,
                        "load": 120,
                        "capacity": 200,
                        "combatReady": True,
                    }
                ]
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 2}}, "active": None, "additional": []},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        camp_id="grass-bandits",
        stage_mode="auto_next",
        army_ids=["a1"],
        formation="truy",
        tactic="assault",
        retreat_below=20,
        notify=lambda _: None,
    )
    assert task.run_step() == "launched"
    action, target, opt, _ = gw.district_calls[0]
    assert (action, target) == ("launch-campaign", "grass-bandits")
    assert json.loads(opt) == [["a1"], "truy", "assault", 3, None, 20]


def test_thao_phat_trains_morale_before_launch():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 5000},
        "city": {"id": "c1", "buildings": [{"type": "barracks", "copy": 1, "level": 1}]},
        "services": {
            "military": {
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Quan Vũ",
                        "status": "idle",
                        "units": 100,
                        "people": 100,
                        "morale": 40,
                        "quickTraining": 3,
                        "load": 100,
                        "capacity": 200,
                        "combatReady": True,
                    }
                ]
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        army_ids=["a1"],
        min_morale=60,
        auto_train_morale=True,
        train_morale_goal=60,
        notify=lambda _: None,
    )
    assert task.run_step() == "training_morale"
    assert gw.district_calls[0][:3] == ("train-army", "a1", "1~60~1~2")


def test_thao_phat_sends_battle_order_once_per_round():
    run = {
        "command": "run-1",
        "owner": "c1",
        "camp": "grass-bandits",
        "arrived": 500,
        "battle": {
            "version": 3,
            "marching": False,
            "roundStart": 900,
            "endsAt": 5000,
            "rounds": [],
            "armies": [
                {"id": "ally-1", "side": "ally", "status": "ready", "defaultFormation": "truy", "defaultTactic": "balanced"},
                {"id": "foe-1", "side": "foe", "status": "ready"},
            ],
        },
    }
    state = {
        "world": {"clock": {"now": 1000}},
        "city": {"id": "c1"},
        "services": {"military": {"armies": []}, "missions": {"active": run, "camps": {}}},
    }
    gw = _FakeGateway(state, battle_detail={"run": run, "at": 1000})
    task = ThaoPhatTask(gw, "c1", formation="cau", tactic="guard", retreat_below=10, notify=lambda _: None)

    assert task.run_step() == "orders_sent"
    assert len(gw.orders) == 1
    run_id, rnd, fmt, tac, kw = gw.orders[0]
    assert (run_id, rnd, fmt, tac) == ("run-1", 1, "cau", "guard")
    assert kw["army_id"] == "ally-1"
    assert kw["target"] == "foe-1"
    assert kw["retreat_below"] == 10

    # Calling again in the same round must NOT duplicate the order
    task.run_step()
    assert len(gw.orders) == 1


def test_thao_phat_auto_reads_battle_formation_and_tactic():
    run = {
        "command": "run-2",
        "owner": "c1",
        "camp": "grass-bandits",
        "arrived": 500,
        "battle": {
            "version": 3,
            "marching": False,
            "roundStart": 900,
            "endsAt": 5000,
            "rounds": [],
            "armies": [
                {"id": "ally-1", "side": "ally", "status": "ready", "formation": "ngu-lan", "tactic": "assault"},
                {"id": "foe-1", "side": "foe", "status": "ready"},
            ],
        },
    }
    state = {
        "world": {"clock": {"now": 1000}},
        "city": {"id": "c1"},
        "services": {"military": {"armies": []}, "missions": {"active": run, "camps": {}}},
    }
    gw = _FakeGateway(state, battle_detail={"run": run, "at": 1000})
    task = ThaoPhatTask(gw, "c1", formation="auto", tactic="auto", notify=lambda _: None)
    assert task.run_step() == "orders_sent"
    _, _, fmt, tac, _ = gw.orders[0]
    assert (fmt, tac) == ("ngu-lan", "assault")


def test_thao_phat_waits_while_training_below_min_morale():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 50000},
        "city": {"id": "c1", "buildings": [{"type": "barracks", "copy": 1, "level": 21}]},
        "services": {
            "military": {
                "jobs": [{"workshop": "barracks", "copy": 1, "army": "a1", "due": 120000}],
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Mạnh đạt",
                        "status": "training",
                        "stationed": True,
                        "units": 2000,
                        "people": 2000,
                        "morale": 55,
                        "trainingUntil": 120000,
                        "load": 2000,
                        "capacity": 8000,
                        "combatReady": True,
                    }
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 18}}},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        camp_id="grass-bandits",
        army_ids=["a1"],
        min_morale=60,
        auto_train_morale=True,
        train_morale_goal=100,
        notify=lambda _: None,
    )
    assert task.run_step() == "waiting_morale"
    assert not any(c[0] == "launch-campaign" for c in gw.district_calls)


def test_thao_phat_requires_selected_armies():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 50000},
        "city": {"id": "c1", "buildings": [{"type": "barracks", "copy": 1, "level": 10}]},
        "services": {
            "military": {
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Triệu Vân",
                        "status": "idle",
                        "units": 500,
                        "morale": 100,
                        "combatReady": True,
                    }
                ]
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 1}}},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(gw, "c1", camp_id="grass-bandits", army_ids=[], auto_train_morale=True, notify=lambda _: None)
    assert task.run_step() == "no_army_selected"
    assert gw.district_calls == []


def test_thao_phat_launches_once_min_morale_reached_even_while_training_to_100():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 50000},
        "city": {"id": "c1", "buildings": [{"type": "barracks", "copy": 1, "level": 21}]},
        "services": {
            "military": {
                "jobs": [{"workshop": "barracks", "copy": 1, "army": "a1", "due": 120000}],
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Mạnh đạt",
                        "status": "training",
                        "stationed": True,
                        "units": 2000,
                        "people": 2000,
                        "morale": 65,
                        "trainingUntil": 120000,
                        "load": 2000,
                        "capacity": 8000,
                        "combatReady": True,
                    }
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 18}}},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        camp_id="grass-bandits",
        army_ids=["a1"],
        min_morale=60,
        auto_train_morale=True,
        train_morale_goal=100,
        notify=lambda _: None,
    )
    assert task.run_step() == "launched"
    assert gw.district_calls[0][0] == "launch-campaign"
    assert json.loads(gw.district_calls[0][2])[0] == ["a1"]


def test_thao_phat_requires_all_selected_armies_to_meet_min_morale():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 50000},
        "city": {"id": "c1", "buildings": [{"type": "barracks", "copy": 1, "level": 1}]},
        "services": {
            "military": {
                "jobs": [],
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Quan Vũ",
                        "status": "idle",
                        "units": 100,
                        "people": 100,
                        "morale": 85,
                        "combatReady": True,
                    },
                    {
                        "id": "a2",
                        "officerTitle": "Trương Phi",
                        "status": "idle",
                        "units": 100,
                        "people": 100,
                        "morale": 40,
                        "quickTraining": 0,
                        "combatReady": True,
                    },
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 2}}},
        },
    }
    gw = _FakeGateway(state)
    task_no_train = ThaoPhatTask(
        gw,
        "c1",
        camp_id="grass-bandits",
        army_ids=["a1", "a2"],
        min_morale=60,
        auto_train_morale=False,
        notify=lambda _: None,
    )
    assert task_no_train.run_step() == "no_ready_army"
    assert not any(c[0] == "launch-campaign" for c in gw.district_calls)

    task_auto = ThaoPhatTask(
        gw,
        "c1",
        camp_id="grass-bandits",
        army_ids=["a1", "a2"],
        min_morale=60,
        auto_train_morale=True,
        train_morale_goal=100,
        notify=lambda _: None,
    )
    assert task_auto.run_step() == "training_morale"
    assert len(gw.district_calls) == 1
    assert gw.district_calls[0][:2] == ("train-army", "a2")


def test_thao_phat_auto_bumps_train_goal_when_below_min_morale():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 50000},
        "city": {"id": "c1", "buildings": [{"type": "barracks", "copy": 1, "level": 1}]},
        "services": {
            "military": {
                "jobs": [],
                "armies": [
                    {
                        "id": "a1",
                        "officerTitle": "Lưu Bị",
                        "status": "idle",
                        "units": 100,
                        "people": 100,
                        "morale": 65,
                        "quickTraining": 0,
                        "combatReady": True,
                    }
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 1}}},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        camp_id="grass-bandits",
        army_ids=["a1"],
        min_morale=80,
        auto_train_morale=True,
        train_morale_goal=60,
        notify=lambda _: None,
    )
    assert task.run_step() == "training_morale"
    assert gw.district_calls[0][:3] == ("train-army", "a1", "1~80~1~0")

    gw_one = _FakeGateway(state)
    task_one = ThaoPhatTask(
        gw_one,
        "c1",
        camp_id="grass-bandits",
        army_ids=["a1"],
        min_morale=80,
        auto_train_morale=True,
        train_morale_goal=0,
        notify=lambda _: None,
    )
    assert task_one.run_step() == "training_morale"
    assert gw_one.district_calls[0][:3] == ("train-army", "a1", "1~0~1~0")


def test_thao_phat_dynamic_counter_formation_and_advisor_plan():
    run = {
        "command": "run-3",
        "owner": "c1",
        "camp": "grass-bandits",
        "arrived": 500,
        "battle": {
            "version": 3,
            "marching": False,
            "roundStart": 900,
            "endsAt": 5000,
            "rounds": [],
            "armies": [
                {
                    "id": "ally-1",
                    "side": "ally",
                    "status": "ready",
                    "units": 2000,
                    "formation": "truy",
                    "tactic": "assault",
                    "advisor": {"hp": 1200},
                },
                {"id": "foe-strong", "side": "foe", "status": "ready", "lines": [{"count": 500}, {"count": 400}], "formation": "truy"},
                {"id": "foe-weak", "side": "foe", "status": "ready", "lines": [{"count": 200}], "formation": "hac-duc"},
            ],
        },
    }
    state = {
        "world": {"clock": {"now": 1000}},
        "city": {"id": "c1"},
        "services": {"military": {"armies": []}, "missions": {"active": run, "camps": {}}},
    }
    gw = _FakeGateway(state, battle_detail={"run": run, "at": 1000})
    task = ThaoPhatTask(
        gw,
        "c1",
        formation="auto",
        tactic="auto",
        auto_counter_formation=True,
        use_advisor_plan="auto",
        notify=lambda _: None,
    )
    assert task.run_step() == "orders_sent"
    _, rnd, fmt, tac, kw = gw.orders[0]
    assert rnd == 1
    assert kw["target"] == "foe-weak"  # Focus-fire weakest living enemy
    assert fmt == "cau"  # Counter hac-duc -> cau
    assert kw["plan"] == "flood"  # Advisor has HP 1200 >= 200
    assert tac == ""  # Mutual exclusivity: tactic empty when plan is set




def test_thao_phat_order_balance_then_refill_then_train_then_launch():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 10000, "gold": 10000},
        "city": {"id": "c1", "available": 500, "buildings": [{"type": "barracks", "copy": 1, "level": 10}]},
        "services": {
            "technology": {"leadership": 0},
            "military": {
                "jobs": [],
                "recruits": [{"id": "infantry", "name": "Bộ binh", "count": 100}],
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo1",
                        "officerTitle": "A",
                        "status": "idle",
                        "stationed": True,
                        "units": 200,
                        "people": 200,
                        "load": 200,
                        "capacity": 500,
                        "morale": 40,
                        "combatReady": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 200, "gear": [None, None, None]}],
                    },
                    {
                        "id": "a2",
                        "officer": "vo2",
                        "officerTitle": "B",
                        "status": "idle",
                        "stationed": True,
                        "units": 100,
                        "people": 100,
                        "load": 100,
                        "capacity": 500,
                        "morale": 40,
                        "combatReady": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": [None, None, None]}],
                    },
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        army_ids=["a1", "a2"],
        min_morale=60,
        auto_refill=True,
        auto_balance=True,
        auto_train_morale=True,
        train_morale_goal=60,
        refill_mode="shared",
        shared_targets={"infantry": 200},
        notify=lambda _: None,
    )
    # Bước 1: san đều quân trước (a1 -> a2: 50), không save-army / train-army / launch
    assert task.run_step() == "balanced"
    assert [c[0] for c in gw.district_calls] == ["transfer-troops"]
    assert gw.district_calls[0][1] == "a1"
    assert json.loads(gw.district_calls[0][2]) == ["a2", "infantry", 50, False]

    # Mô phỏng sau san đều: a1=150, a2=150
    a1 = state["services"]["military"]["armies"][0]
    a2 = state["services"]["military"]["armies"][1]
    a1["units"] = a1["people"] = a1["load"] = a1["groups"][0]["count"] = 150
    a2["units"] = a2["people"] = a2["load"] = a2["groups"][0]["count"] = 150
    gw.district_calls.clear()

    # Bước 2: bù quân lên 200 cho cả a1 và a2
    assert task.run_step() == "refilled"
    save_calls = [c for c in gw.district_calls if c[0] == "save-army"]
    assert [c[1] for c in save_calls] == ["a1", "a2"]
    assert dict(json.loads(save_calls[0][2])[2]) == {"infantry": 200}
    assert dict(json.loads(save_calls[1][2])[2]) == {"infantry": 200}

    # Mô phỏng sau bù: a1=200, a2=200, kho dự bị đã hết
    a1["units"] = a1["people"] = a1["load"] = a1["groups"][0]["count"] = 200
    a2["units"] = a2["people"] = a2["load"] = a2["groups"][0]["count"] = 200
    state["services"]["military"]["recruits"][0]["count"] = 0
    gw.district_calls.clear()

    # Bước 3: luyện sĩ khí
    assert task.run_step() == "training_morale"
    assert gw.district_calls[0][0] == "train-army"

    # Mô phỏng đạt sĩ khí -> xuất quân
    a1["morale"] = 60
    a2["morale"] = 60
    gw.district_calls.clear()
    assert task.run_step() == "launched"
    assert gw.district_calls[0][0] == "launch-campaign"


def test_thao_phat_balance_before_refill_avoids_unnecessary_refill_and_recruit():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 10000, "gold": 10000},
        "city": {"id": "c1", "available": 500, "buildings": [{"type": "barracks", "copy": 1, "level": 10}]},
        "services": {
            "technology": {"leadership": 0},
            "military": {
                "jobs": [],
                "recruits": [{"id": "infantry", "name": "Bộ binh", "count": 100}],
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo1",
                        "officerTitle": "A",
                        "status": "idle",
                        "stationed": True,
                        "units": 200,
                        "people": 200,
                        "load": 200,
                        "capacity": 500,
                        "morale": 80,
                        "combatReady": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 200, "gear": [None, None, None]}],
                    },
                    {
                        "id": "a2",
                        "officer": "vo2",
                        "officerTitle": "B",
                        "status": "idle",
                        "stationed": True,
                        "units": 100,
                        "people": 100,
                        "load": 100,
                        "capacity": 500,
                        "morale": 80,
                        "combatReady": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": [None, None, None]}],
                    },
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        army_ids=["a1", "a2"],
        auto_refill=True,
        auto_balance=True,
        auto_recruit=True,
        refill_mode="shared",
        shared_targets={"infantry": 150},
        notify=lambda _: None,
    )
    assert task.run_step() == "balanced"
    assert [c[0] for c in gw.district_calls] == ["transfer-troops"]
    assert gw.district_calls[0][1] == "a1"
    assert json.loads(gw.district_calls[0][2]) == ["a2", "infantry", 50, False]

    a1 = state["services"]["military"]["armies"][0]
    a2 = state["services"]["military"]["armies"][1]
    a1["units"] = a1["people"] = a1["load"] = a1["groups"][0]["count"] = 150
    a2["units"] = a2["people"] = a2["load"] = a2["groups"][0]["count"] = 150
    gw.district_calls.clear()

    assert task.run_step() == "launched"
    assert [c[0] for c in gw.district_calls] == ["launch-campaign"]


def test_thao_phat_refills_directly_when_auto_balance_disabled():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 10000, "gold": 10000},
        "city": {"id": "c1", "available": 500, "buildings": [{"type": "barracks", "copy": 1, "level": 10}]},
        "services": {
            "technology": {"leadership": 0},
            "military": {
                "jobs": [],
                "recruits": [{"id": "infantry", "name": "Bộ binh", "count": 100}],
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo1",
                        "officerTitle": "A",
                        "status": "idle",
                        "stationed": True,
                        "units": 200,
                        "people": 200,
                        "load": 200,
                        "capacity": 500,
                        "morale": 80,
                        "combatReady": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 200, "gear": [None, None, None]}],
                    },
                    {
                        "id": "a2",
                        "officer": "vo2",
                        "officerTitle": "B",
                        "status": "idle",
                        "stationed": True,
                        "units": 100,
                        "people": 100,
                        "load": 100,
                        "capacity": 500,
                        "morale": 80,
                        "combatReady": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": [None, None, None]}],
                    },
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        army_ids=["a1", "a2"],
        auto_refill=True,
        auto_balance=False,
        refill_mode="shared",
        shared_targets={"infantry": 200},
        notify=lambda _: None,
    )
    assert task.run_step() == "refilled"
    assert [c[0] for c in gw.district_calls] == ["save-army"]
    assert gw.district_calls[0][1] == "a2"


def test_thao_phat_waits_balance_before_refill_when_training():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 10000, "gold": 10000},
        "city": {"id": "c1", "available": 500, "buildings": [{"type": "barracks", "copy": 1, "level": 10}]},
        "services": {
            "technology": {"leadership": 0},
            "military": {
                "jobs": [{"workshop": "barracks", "copy": 1, "army": "a1", "due": 60000}],
                "recruits": [{"id": "infantry", "name": "Bộ binh", "count": 100}],
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo1",
                        "officerTitle": "A",
                        "status": "training",
                        "stationed": True,
                        "trainingUntil": 60000,
                        "units": 200,
                        "people": 200,
                        "load": 200,
                        "capacity": 500,
                        "morale": 80,
                        "combatReady": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 200, "gear": [None, None, None]}],
                    },
                    {
                        "id": "a2",
                        "officer": "vo2",
                        "officerTitle": "B",
                        "status": "idle",
                        "stationed": True,
                        "units": 100,
                        "people": 100,
                        "load": 100,
                        "capacity": 500,
                        "morale": 80,
                        "combatReady": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": [None, None, None]}],
                    },
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        army_ids=["a1", "a2"],
        auto_refill=True,
        auto_balance=True,
        refill_mode="shared",
        shared_targets={"infantry": 200},
        notify=lambda _: None,
    )
    assert task.run_step() == "waiting_balance"
    assert gw.district_calls == []


def test_thao_phat_waits_when_refill_incomplete_and_partial_disabled():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 10000, "gold": 0},
        "city": {"id": "c1", "available": 0, "buildings": [{"type": "barracks", "copy": 1, "level": 5}]},
        "services": {
            "military": {
                "jobs": [],
                "recruits": [],
                "armies": [
                    {
                        "id": "a1",
                        "officer": "vo1",
                        "officerTitle": "A",
                        "status": "idle",
                        "stationed": True,
                        "units": 100,
                        "load": 100,
                        "capacity": 500,
                        "morale": 90,
                        "combatReady": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 100, "gear": [None, None, None]}],
                    }
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        army_ids=["a1"],
        auto_refill=True,
        allow_partial_refill=False,
        squad_targets={"a1": {"infantry": 200}},
        notify=lambda _: None,
    )
    assert task.run_step() == "waiting_refill"
    assert gw.district_calls == []


def test_thao_phat_readiness_messages_for_wounded_and_missing_core():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 10000},
        "city": {"id": "c1", "buildings": []},
        "services": {
            "military": {
                "armies": [
                    {"id": "a1", "officerTitle": "W", "wounded": True, "morale": 90, "units": 100, "status": "idle"},
                    {"id": "a2", "officerTitle": "S", "missingCore": True, "morale": 90, "units": 1, "status": "idle"},
                ]
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
        },
    }
    logs = []
    task = ThaoPhatTask(_FakeGateway(state), "c1", army_ids=["a1", "a2"], notify=logs.append)
    assert task.run_step() == "no_ready_army"
    joined = " ".join(logs)
    assert "tướng trọng thương" in joined
    assert "thiếu Lõi Công thành xa" in joined


def test_thao_phat_shared_composition_mode_refills_proportionally():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 10000, "gold": 0},
        "city": {"id": "c1", "available": 0, "buildings": [{"type": "barracks", "copy": 1, "level": 5}]},
        "services": {
            "military": {
                "jobs": [],
                "recruits": [
                    {"id": "infantry", "name": "Bộ binh", "count": 5000},
                    {"id": "cavalry", "name": "Kỵ binh", "count": 5000},
                    {"id": "archery", "name": "Cung thủ", "count": 5000},
                ],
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
                        "officerTitle": "B",
                        "status": "idle",
                        "stationed": True,
                        "units": 1500,
                        "load": 1500,
                        "capacity": 4000,
                        "morale": 90,
                        "combatReady": True,
                        "groups": [{"unit": "infantry_1", "kind": "infantry", "count": 1500, "gear": [None, None, None]}],
                    },
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
        },
    }
    gw = _FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        army_ids=["a1", "a2"],
        auto_refill=True,
        refill_mode="shared",
        shared_targets={"infantry": 2000, "cavalry": 1000, "archery": 1000},
        notify=lambda _: None,
    )
    assert task.run_step() == "refilled"
    save_calls = [c for c in gw.district_calls if c[0] == "save-army"]
    assert len(save_calls) == 2
    u1 = dict(json.loads(save_calls[0][2])[2])
    u2 = dict(json.loads(save_calls[1][2])[2])
    # a1 (cap 2000) scaled to 1000/500/500
    assert u1 == {"infantry": 1000, "cavalry": 500, "archery": 500}
    # a2 (cap 4000) filled to exact shared 2000/1000/1000
    assert u2 == {"infantry": 2000, "cavalry": 1000, "archery": 1000}


def test_thao_phat_profile_dedupes_army_ids_preserving_order():
    from dthienha.profile import ThaoPhatProfile

    prof = ThaoPhatProfile(army_ids=["a3", "a1", "a3", " ", "a2", "a1"])
    assert prof.army_ids == ["a3", "a1", "a2"]


def test_thao_phat_launch_preserves_custom_army_order_and_logs_it():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"grain": 10000},
        "city": {"id": "c1", "buildings": []},
        "services": {
            "military": {
                "jobs": [],
                "armies": [
                    {"id": "a1", "officerTitle": "Lưu Bị", "morale": 90, "units": 1000, "status": "idle", "stationed": True, "combatReady": True},
                    {"id": "a2", "officerTitle": "Trương Phi", "morale": 90, "units": 1000, "status": "idle", "stationed": True, "combatReady": True},
                    {"id": "a3", "officerTitle": "Quan Vũ", "morale": 90, "units": 1000, "status": "idle", "stationed": True, "combatReady": True},
                ],
            },
            "missions": {"camps": {"grass-bandits": {"unlocked": True, "cleared": 0}}},
        },
    }
    gw = _FakeGateway(state)
    logs = []
    task = ThaoPhatTask(gw, "c1", army_ids=["a3", "a1", "a2"], notify=logs.append)
    assert task.run_step() == "launched"
    launch = [c for c in gw.district_calls if c[0] == "launch-campaign"]
    assert len(launch) == 1
    option = json.loads(launch[0][2])
    assert option[0] == ["a3", "a1", "a2"]
    assert any("thứ tự: #1 Quan Vũ → #2 Lưu Bị → #3 Trương Phi" in m for m in logs)


def test_army_order_helpers_and_launch_order_formatting():
    from dthienha.battle import format_launch_order
    from dthienha.profile import (
        dedupe_army_ids,
        filter_army_order_by_present,
        move_army_id_order,
        sort_armies_by_order,
        toggle_army_id_order,
    )

    armies = [{"id": "a1", "officerTitle": "Lưu Bị"}, {"id": "a2", "commander": {"title": "Trương Phi"}}, {"id": "a3"}]
    order = toggle_army_id_order([], "a2", True)
    order = toggle_army_id_order(order, "a1", True)
    order = toggle_army_id_order(order, "a3", True)
    assert order == ["a2", "a1", "a3"]
    order = move_army_id_order(order, "a3", -1)
    assert order == ["a2", "a3", "a1"]
    order = move_army_id_order(order, "a2", 1)
    assert order == ["a3", "a2", "a1"]
    order = toggle_army_id_order(order, "a2", False)
    assert order == ["a3", "a1"]
    assert [a["id"] for a in sort_armies_by_order(armies, order)] == ["a3", "a1", "a2"]
    assert dedupe_army_ids(["a1", " a2 ", "a1", ""]) == ["a1", "a2"]
    # Pruning keeps order when present list is empty; drops absent IDs when non-empty
    assert filter_army_order_by_present(["gone", "a1", "a2"], []) == ["gone", "a1", "a2"]
    assert filter_army_order_by_present(["gone", "a2", "a1"], ["a1", "a2"]) == ["a2", "a1"]
    assert format_launch_order(armies, [" a2 ", "", "a1"]) == "#1 Trương Phi → #2 Lưu Bị"
