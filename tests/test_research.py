"""Tests for ResearchTask and calc_research_gold."""

from dthienha.catalog import calc_research_gold
from dthienha.profile import TechPlan
from dthienha.tasks.research import ResearchTask


class _FakeGateway:
    def __init__(self, state):
        self.state = state
        self.calls = []

    def get_state(self, city_id=None, **kwargs):
        return self.state

    def district_action(self, action, target="", option="", **kwargs):
        self.calls.append((action, target, option, kwargs))
        return {"ok": True}


def test_calc_research_gold_exact_values():
    # Non-troop-specialty: base * 3 * 20
    assert calc_research_gold("construction", 1) == 11 * 3 * 20
    assert calc_research_gold("logging", 2) == 11 * 3 * 20
    assert calc_research_gold("logging", 3) == 20 * 3 * 20
    assert calc_research_gold("encampment", 1) == 5 * 3 * 20
    # Troop specialty: base * 6 * 20
    assert calc_research_gold("infantryMovement", 1) == 6 * 6 * 20
    assert calc_research_gold("archeryExpertise", 3) == 12 * 6 * 20


def test_research_starts_immediately_with_v2_option():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"gold": 50000},
        "city": {"id": "c1", "title": "Main", "main": True, "buildings": [{"type": "academy", "copy": 1, "level": 10}]},
        "services": {
            "technology": {"logging": 1},
            "learned": {"logging": 1},
            "research": [],
            "researchSlots": 1,
        },
    }
    gw = _FakeGateway(state)
    task = ResearchTask(gw, "c1", [TechPlan("logging", 5)], notify=lambda _: None)
    assert task.run_step() == "researching"
    expected_gold = calc_research_gold("logging", 2)
    assert gw.calls[0][:3] == ("research", "logging", f"1~v2~2~{expected_gold}")


def test_research_queues_when_academy_busy():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"gold": 50000},
        "city": {"id": "c1", "title": "Main", "main": True, "buildings": [{"type": "academy", "copy": 1, "level": 10}]},
        "services": {
            "technology": {"logging": 1, "farming": 0},
            "learned": {"logging": 1, "farming": 0},
            "research": [{"subject": "logging", "academy": 1, "level": 2, "due": 99999, "queued": False}],
            "researchSlots": 1,
        },
    }
    gw = _FakeGateway(state)
    task = ResearchTask(gw, "c1", [TechPlan("logging", 5), TechPlan("farming", 5)], use_queue=True, notify=lambda _: None)
    assert task.run_step() == "queued"
    expected_gold = calc_research_gold("logging", 3)
    assert gw.calls[0][:3] == ("research", "logging", f"1~queue~99999~v2~3~{expected_gold}")


def test_research_skips_encampment_in_colony():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"gold": 50000},
        "city": {"id": "c2", "title": "Colony", "main": False, "buildings": [{"type": "academy", "copy": 1, "level": 10}]},
        "services": {
            "technology": {"encampment": 0},
            "learned": {"encampment": 0},
            "research": [],
            "researchSlots": 1,
        },
    }
    gw = _FakeGateway(state)
    task = ResearchTask(gw, "c2", [TechPlan("encampment", 5)], notify=lambda _: None)
    assert task.run_step() == "all_tech_completed"
    assert gw.calls == []


def test_research_queue_uses_max_due_when_out_of_order():
    state = {
        "world": {"clock": {"now": 1000}},
        "resources": {"gold": 50000},
        "city": {
            "id": "c1",
            "title": "Main",
            "main": True,
            "buildings": [{"type": "academy", "copy": 2, "level": 10}],
        },
        "services": {
            "technology": {"logging": 1, "farming": 0},
            "learned": {"logging": 1, "farming": 0},
            "research": [
                {"subject": "farming", "academy": 2, "level": 2, "due": 50000, "queued": True},
                {"subject": "logging", "academy": 2, "level": 2, "due": 20000, "queued": False},
            ],
            "researchSlots": 2,
        },
    }
    gw = _FakeGateway(state)
    task = ResearchTask(gw, "c1", [TechPlan("logging", 5)], use_queue=True, notify=lambda _: None)
    assert task.run_step() == "queued"
    expected_gold = calc_research_gold("logging", 3)
    assert gw.calls[0][:3] == ("research", "logging", f"2~queue~50000~v2~3~{expected_gold}")

