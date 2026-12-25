"""Tests for BuildingTask."""

from dthienha.profile import BuildingPlan
from dthienha.tasks.building import BuildingTask


class _FakeGateway:
    def __init__(self, state):
        self.state = state
        self.constructions = []
        self.district_calls = []

    def get_state(self, city_id=None, **kwargs):
        return self.state

    def construction(self, action, building_type, copy_num, **kwargs):
        self.constructions.append((action, building_type, copy_num, kwargs))
        return {"ok": True}

    def district_action(self, action, target="", option="", **kwargs):
        self.district_calls.append((action, target, option, kwargs))
        return {"ok": True}


def _base_state(buildings=None, plots=None, works=None, queued=None, resources=None, anger=0, coin=0):
    return {
        "world": {"clock": {"now": 100000}},
        "lord": {"funds": {"coin": coin}},
        "resources": resources or {"grain": 10000, "wood": 10000, "stone": 10000, "iron": 10000, "gold": 10000},
        "city": {
            "id": "c1",
            "title": "Thành Chính",
            "level": 2,
            "stats": {"peopleCap": 1000},
            "survival": {"anger": anger},
            "buildings": buildings or [],
            "quarter": {"plots": plots or []},
            "works": works or [],
            "queued": queued or [],
        },
    }


def test_building_upgrades_lowest_level_when_even_enabled():
    state = _base_state(
        buildings=[
            {"type": "court", "copy": 1, "level": 5, "upgrade": {"action": "upgrade", "target": 6, "cost": {"wood": 100}}},
            {"type": "homes", "copy": 1, "level": 2, "upgrade": {"action": "upgrade", "target": 3, "cost": {"wood": 50}}},
        ]
    )
    gw = _FakeGateway(state)
    task = BuildingTask(
        gw,
        "c1",
        [BuildingPlan("court", 1, 10), BuildingPlan("homes", 1, 10)],
        even_upgrade=True,
        notify=lambda _: None,
    )
    assert task.run_step() == "upgrading"
    assert gw.constructions[0][1] == "homes"


def test_building_uses_queue_and_handles_quarter_plot():
    state = _base_state(
        plots=[
            {
                "id": 1,
                "type": "homes",
                "level": 1,
                "instance": "ins-a",
                "version": 7,
                "upgrade": {"action": "queue", "target": 2, "queueable": True, "cost": {"wood": 50}},
            }
        ],
        works=[{"type": "court", "copy": 1, "command": "w1", "due": 200000, "target": 3}],
    )
    gw = _FakeGateway(state)
    task = BuildingTask(gw, "c1", [BuildingPlan("homes", 101, 5)], use_queue=True, notify=lambda _: None)
    assert task.run_step() == "queued"
    action, btype, copy_num, kwargs = gw.constructions[0]
    assert (action, btype, copy_num) == ("queue", "homes", 101)
    assert kwargs["instance"] == "ins-a"
    assert kwargs["version"] == 7


def test_building_speedup_and_civic_aid():
    state = _base_state(
        buildings=[{"type": "homes", "copy": 1, "level": 1, "upgrade": {"action": "upgrade", "target": 2}}],
        works=[{"type": "court", "copy": 1, "command": "cmd-w", "due": 5000000, "target": 5}],
        anger=30,
        coin=50,
    )
    gw = _FakeGateway(state)
    task = BuildingTask(
        gw,
        "c1",
        [BuildingPlan("homes", 1, 5)],
        auto_civic_aid=True,
        civic_aid_id="alms",
        civic_aid_anger_threshold=20,
        auto_speedup=True,
        speedup_mode="half",
        speedup_min_seconds=3600,
        speedup_min_coin=10,
        notify=lambda _: None,
    )
    assert task.run_step() == "sped_up"
    assert ("civic-aid", "alms", "c1:1000:30") == gw.district_calls[0][:3]
    assert ("speed-build", "cmd-w", "half~5000000") == gw.district_calls[1][:3]


def test_building_all_completed():
    state = _base_state(buildings=[{"type": "court", "copy": 1, "level": 10}])
    gw = _FakeGateway(state)
    task = BuildingTask(gw, "c1", [BuildingPlan("court", 1, 10)], notify=lambda _: None)
    assert task.run_step() == "all_buildings_completed"


def test_building_prefers_city_buildings_entry_for_quarter_plot():
    state = _base_state(
        buildings=[
            {
                "type": "homes",
                "copy": 101,
                "level": 2,
                "instance": "ins-b",
                "version": 4,
                "upgrade": {"action": "upgrade", "target": 3, "queueable": False, "cost": {"wood": 100}},
            }
        ],
        plots=[
            # Live quarter.plots has no `upgrade` object
            {"id": 1, "type": "homes", "level": 2, "instance": "ins-b", "version": 4}
        ],
    )
    gw = _FakeGateway(state)
    task = BuildingTask(gw, "c1", [BuildingPlan("homes", 101, 5)], notify=lambda _: None)
    assert task.run_step() == "upgrading"
    action, btype, copy_num, kwargs = gw.constructions[0]
    assert (action, btype, copy_num) == ("upgrade", "homes", 101)
    assert kwargs["instance"] == "ins-b"
    assert kwargs["version"] == 4


def test_building_build_pass_uses_week_target_and_respects_governance_slots():
    state = _base_state(coin=100)
    state["services"] = {"governance": {"slots": 1, "buildUntil": 1799000000000}}
    gw = _FakeGateway(state)
    task = BuildingTask(gw, "c1", [], auto_build_pass=True, notify=lambda _: None)
    assert task._maybe_build_pass(state) is True
    assert gw.district_calls[0][:3] == ("build-pass", "week", "1799000000000")

    state_active = _base_state(coin=100)
    state_active["services"] = {"governance": {"slots": 3, "buildUntil": 1799000000000}}
    gw2 = _FakeGateway(state_active)
    task2 = BuildingTask(gw2, "c1", [], auto_build_pass=True, notify=lambda _: None)
    assert task2._maybe_build_pass(state_active) is False
    assert gw2.district_calls == []

