"""Tests for Gear crafting catalog, profile persistence, CraftTask, and manual helpers."""

import math
import time

import pytest

from dthienha.catalog import (
    GEAR_CATALOG,
    GEAR_ORDER,
    WORKSHOP_CATALOG,
    calc_craft_max_affordable,
    calc_craft_quote,
    forge_tech_level_for_gear,
    format_craft_option,
    is_gear_unlocked,
    workshop_max_batch,
)
from dthienha.profile import (
    CraftCityConfig,
    CraftPlan,
    CraftProfile,
    Profile,
    ProfileStore,
    group_craft_plans_by_workshop,
    merge_city_craft_plans,
)
from dthienha.tasks.craft import (
    CraftTask,
    cancel_craft_job,
    collect_city_gear_state,
    collect_city_workshops,
    start_craft_order,
)


class FakeGateway:
    def __init__(self, states: list[dict] | dict):
        self._states = states if isinstance(states, list) else [states]
        self._idx = 0
        self.calls: list[dict] = []

    def get_state(self, city_id=None, full_sync=False):
        st = self._states[min(self._idx, len(self._states) - 1)]
        if self._idx < len(self._states) - 1:
            self._idx += 1
        return st

    def district_action(self, action, target="", option="", city_id=None, command=None):
        call = {
            "action": action,
            "target": target,
            "option": option,
            "city_id": city_id,
        }
        self.calls.append(call)
        return {"ok": True}


def _make_state(
    *,
    city_id: str = "c1",
    city_level: int = 2,
    buildings: list[dict] | None = None,
    plots: list[dict] | None = None,
    works: list[dict] | None = None,
    queued: list[dict] | None = None,
    jobs: list[dict] | None = None,
    tech: dict | None = None,
    resources: dict | None = None,
    stock: dict[str, int] | None = None,
    now_ms: int = 1_000_000,
) -> dict:
    ws_data: dict[str, list[dict]] = {}
    for gid, cnt in (stock or {}).items():
        spec = GEAR_CATALOG[gid]
        ws_data.setdefault(spec["workshop"], []).append(
            {"id": gid, "type": spec["type"], "tier": spec["tier"], "label": spec["label"], "count": cnt}
        )
    return {
        "world": {"clock": {"now": now_ms}},
        "city": {
            "id": city_id,
            "title": "Lạc Dương",
            "level": city_level,
            "main": True,
            "buildings": buildings if buildings is not None else [{"type": "armory", "copy": 1, "level": 16}],
            "quarter": {"plots": plots or []},
            "works": works or [],
            "queued": queued or [],
        },
        "resources": resources
        if resources is not None
        else {"grain": 100_000, "wood": 100_000, "stone": 100_000, "iron": 100_000, "gold": 100_000},
        "services": {
            "technology": tech if tech is not None else {"armorForge": 16, "weaponForge": 16, "mountForge": 16},
            "military": {
                "jobs": jobs or [],
                "workshops": ws_data,
            },
        },
    }


def test_gear_catalog_counts_and_exact_js_rounding():
    assert len(GEAR_ORDER) == 16
    assert len(GEAR_CATALOG) == 16
    assert set(WORKSHOP_CATALOG.keys()) == {"armory", "weapons", "stables"}
    # Tier 1 armor base
    assert GEAR_CATALOG["gear:armor:1"]["cost"] == {"wood": 7, "stone": 5, "iron": 12, "gold": 2}
    assert GEAR_CATALOG["gear:armor:1"]["batch_seconds"] == 30
    # Tier 2: 1.8x, Math.round(5 * 1.8) = 9, Math.round(7 * 1.8) = 13, Math.round(12 * 1.8) = 22, Math.round(2 * 1.8) = 4
    assert GEAR_CATALOG["gear:armor:2"]["cost"] == {"wood": 13, "stone": 9, "iron": 22, "gold": 4}
    assert GEAR_CATALOG["gear:armor:2"]["batch_seconds"] == 54
    # Tier 5 mount: Xích Thố
    assert GEAR_CATALOG["gear:mount:5"]["label"] == "Xích Thố"
    assert GEAR_CATALOG["gear:mount:5"]["required"] == 32
    assert GEAR_CATALOG["gear:mount:5"]["research_required"] == 32
    # Core gear
    core = GEAR_CATALOG["gear:core:1"]
    assert core["workshop"] == "stables"
    assert core["batch_seconds"] == 300
    assert core["cost"] == {"grain": 100, "wood": 100, "stone": 100, "iron": 100, "gold": 100}


def test_craft_quote_discount_and_core_no_discount():
    # armorForge Lv.35 => 70% discount => discount_pct = 30%
    q = calc_craft_quote("gear:armor:1", 10, workshop_level=1, forge_tech_level=35)
    assert q["unit_cost"] == {
        "wood": math.ceil(7 * 0.3),
        "stone": math.ceil(5 * 0.3),
        "iron": math.ceil(12 * 0.3),
        "gold": math.ceil(2 * 0.3),
    }
    assert q["cost"]["wood"] == q["unit_cost"]["wood"] * 10
    # core never discounted even if forge_tech_level=35
    q_core = calc_craft_quote("gear:core:1", 2, workshop_level=1, forge_tech_level=35)
    assert q_core["unit_cost"] == {"grain": 100, "wood": 100, "stone": 100, "iron": 100, "gold": 100}
    assert q_core["cost"]["gold"] == 200


def test_craft_helpers_unlock_batch_and_option_format():
    assert workshop_max_batch(1) == 1000
    assert workshop_max_batch(16) == 16000
    assert forge_tech_level_for_gear({"armorForge": 12}, "armor") == 12
    assert forge_tech_level_for_gear({"forge": 9}, "weapon") == 9
    assert forge_tech_level_for_gear({"armorForge": 20}, "core") == 0

    assert is_gear_unlocked("gear:armor:1", 1, 0) is True
    assert is_gear_unlocked("gear:armor:3", 15, 16) is False
    assert is_gear_unlocked("gear:armor:3", 16, 15) is False
    assert is_gear_unlocked("gear:armor:3", 16, 16) is True

    assert format_craft_option("armor", 2, 500, 1) == "armor~2~500~1"
    assert format_craft_option("weapon", 3, 250, 102, version=4, instance="inst-abc") == "weapon~3~250~102~4~inst-abc"
    with pytest.raises(ValueError):
        format_craft_option("weapon", 3, 250, 102)


def test_craft_max_affordable_respects_reserve():
    res = {"grain": 500, "wood": 500, "stone": 500, "iron": 500, "gold": 500}
    # core costs 100 each => without reserve: 5, with grain reserve 250 => avail 250 => 2
    assert calc_craft_max_affordable("gear:core:1", 1, 0, res) == 5
    assert calc_craft_max_affordable("gear:core:1", 1, 0, res, {"grain": 250}) == 2
    assert calc_craft_max_affordable("gear:core:1", 1, 0, res, {"grain": 600}) == 0


def test_craft_profile_roundtrip_and_merge_preserves_order(tmp_path):
    store = ProfileStore("tester", "S1", base_dir=tmp_path)
    prof = Profile(username="tester", server_id="S1")
    prof.craft = CraftProfile(
        even_craft=True,
        keep_monitoring=True,
        min_batch_size=25,
        max_batch_size=500,
        reserve_gold=1000,
        cities={
            "c1": CraftCityConfig(
                enabled=True,
                name="Lạc Dương",
                plans=[
                    CraftPlan(gear_id="gear:armor:3", target_count=5000, enabled=True),
                    CraftPlan(gear_id="gear:invalid:9", target_count=99, enabled=True),
                ],
            )
        },
    )
    store.save(prof)
    loaded = store.load()
    assert loaded.craft.even_craft is True
    assert loaded.craft.keep_monitoring is True
    assert loaded.craft.min_batch_size == 25
    assert loaded.craft.max_batch_size == 500
    assert loaded.craft.reserve_gold == 1000

    merged = merge_city_craft_plans(loaded.craft.cities["c1"].plans)
    assert len(merged) == 16
    assert merged[0].gear_id == "gear:armor:3"
    assert merged[0].target_count == 5000
    assert merged[0].enabled is True
    assert all(p.gear_id != "gear:invalid:9" for p in merged)

    groups = group_craft_plans_by_workshop(merged)
    assert [ws for ws, _ in groups] == ["armory", "weapons", "stables"]
    assert len(groups[0][1]) == 5
    assert len(groups[1][1]) == 5
    assert len(groups[2][1]) == 6

    # Backward compatibility when "craft" key is missing
    old_prof = Profile.from_dict({"username": "old", "server_id": "S1"})
    assert old_prof.craft.min_batch_size == 10
    assert old_prof.craft.max_batch_size == 0
    assert old_prof.craft.cities == {}


def test_craft_task_target_count_subtracts_stock_and_crafting():
    # Need 1000, have 400 in stock + 350 crafting on armory #1 => remaining = 250 crafted on idle armory #102
    st = _make_state(
        city_level=3,
        buildings=[
            {"type": "armory", "copy": 1, "level": 16},
            {"type": "armory", "copy": 102, "level": 16},
        ],
        plots=[{"id": 2, "type": "armory", "level": 16, "version": 2, "instance": "inst-102"}],
        stock={"gear:armor:1": 400},
        jobs=[
            {
                "workshop": "armory",
                "copy": 1,
                "item": "gear:armor:1",
                "amount": 350,
                "due": 1_060_000,
                "command": "cmd-armory-1",
            }
        ],
    )
    gw = FakeGateway(st)
    task = CraftTask(
        gw,
        "c1",
        [CraftPlan(gear_id="gear:armor:1", target_count=1000, enabled=True)],
        min_batch_size=10,
    )
    assert task.run_step() == "crafting"
    assert gw.calls == [
        {"action": "craft", "target": "armory", "option": "armor~1~250~102~2~inst-102", "city_id": "c1"}
    ]
    assert task.suggested_wait_seconds() == 3.0


def test_craft_task_workshop_first_scheduling():
    # Both armory #1 (Lv.32) and #102 (Lv.16) are idle.
    # Verify workshop-first scheduling assigns the highest-level workshop first deterministically.
    st = _make_state(
        city_level=3,
        buildings=[
            {"type": "armory", "copy": 1, "level": 32},
            {"type": "armory", "copy": 102, "level": 16},
        ],
        plots=[{"id": 2, "type": "armory", "level": 16, "version": 3, "instance": "sub-102"}],
        tech={"armorForge": 32},
    )
    gw = FakeGateway(st)
    task = CraftTask(
        gw,
        "c1",
        [
            CraftPlan(gear_id="gear:armor:5", target_count=500, enabled=True),
            CraftPlan(gear_id="gear:armor:3", target_count=200, enabled=True),
        ],
    )
    assert task.run_step() == "crafting"
    assert gw.calls[0]["option"] == "armor~5~500~1"


def test_craft_max_batch_clamped_to_min_batch_no_deadlock():
    # Profile clamps 0 < max_batch_size < min_batch_size
    cp = CraftProfile(min_batch_size=10, max_batch_size=5)
    assert cp.max_batch_size == 10

    st = _make_state(buildings=[{"type": "armory", "copy": 1, "level": 10}])
    gw = FakeGateway(st)
    task = CraftTask(
        gw,
        "c1",
        [CraftPlan(gear_id="gear:armor:1", target_count=0, enabled=True)],
        min_batch_size=10,
        max_batch_size=5,
    )
    assert task.run_step() == "crafting"
    assert gw.calls[0]["option"] == "armor~1~10~1"


def test_start_craft_order_error_branches_and_human_readable_cost():
    st = _make_state(
        city_level=3,
        buildings=[{"type": "stables", "copy": 1, "level": 10}],
        resources={"grain": 100, "wood": 100, "stone": 100, "iron": 100, "gold": 100},
    )
    gw = FakeGateway(st)
    # Not unlocked
    with pytest.raises(ValueError, match="Chưa mở khóa"):
        start_craft_order(gw, "c1", st, "gear:mount:5", 1)
    # Exceeds workshop capacity
    with pytest.raises(ValueError, match="Vượt quá sức chứa"):
        start_craft_order(gw, "c1", st, "gear:core:1", 20000)
    # Insufficient resources uses Vietnamese labels, not Python dict repr
    with pytest.raises(ValueError, match="Lương") as exc_info:
        start_craft_order(gw, "c1", st, "gear:core:1", 5)
    assert "{" not in str(exc_info.value)
    # Busy workshop
    st_busy = _make_state(
        buildings=[{"type": "stables", "copy": 1, "level": 10}],
        jobs=[{"workshop": "stables", "copy": 1, "item": "gear:core:1", "amount": 1, "due": 1_060_000, "command": "j1"}],
    )
    with pytest.raises(ValueError, match="bận"):
        start_craft_order(gw, "c1", st_busy, "gear:core:1", 1, copy_num=1)
    # Sub-plot copy >= 101
    st_sub = _make_state(
        city_level=3,
        buildings=[{"type": "stables", "copy": 103, "level": 10}],
        plots=[{"copy": 103, "type": "stables", "level": 10, "version": 5, "instance": "inst-103"}],
    )
    res = start_craft_order(gw, "c1", st_sub, "gear:core:1", 2, copy_num=103)
    assert res["copy"] == 103
    assert gw.calls[-1]["option"] == "core~1~2~103~5~inst-103"


def test_sync_city_craft_preserves_disabled_cities(tmp_path):
    from dthienha.runtime import WorkspaceManager

    mgr = WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("multi", "S1")
    sess.logged_in = True
    sess.profile.craft.cities["c1"] = CraftCityConfig(
        enabled=False,
        name="Thành Chính",
        plans=[CraftPlan(gear_id="gear:armor:2", target_count=777, enabled=True)],
    )

    class _MultiCityGW:
        def get_state(self, city_id=None, full_sync=False):
            cid = city_id or "c1"
            return {
                "world": {"clock": {"now": 1_000_000}},
                "city": {
                    "id": cid,
                    "title": "Thành Chính" if cid == "c1" else "Thành Phụ",
                    "level": 3,
                    "main": cid == "c1",
                    "buildings": [{"type": "armory", "copy": 1, "level": 16}],
                    "quarter": {"plots": []},
                    "works": [],
                    "queued": [],
                },
                "colonies": {
                    "main": {"id": "c1", "title": "Thành Chính", "level": 3},
                    "cities": [{"id": "c2", "title": "Thành Phụ", "level": 2}],
                },
                "resources": {"grain": 1000, "wood": 1000, "stone": 1000, "iron": 1000, "gold": 1000},
                "services": {"technology": {"armorForge": 16}, "military": {"jobs": [], "workshops": {}}},
            }

    sess.gateway = _MultiCityGW()
    res = sess.sync_city_craft("c2")
    assert res["city_id"] == "c2"
    assert sess.profile.craft.cities["c1"].enabled is False
    assert sess.profile.craft.cities["c1"].plans[0].target_count == 777
    assert len(sess.profile.craft.cities["c1"].plans) == 16
    assert len(sess.profile.craft.cities["c2"].plans) == 16


def test_craft_task_completes_vs_keep_monitoring():
    st_full = _make_state(stock={"gear:armor:1": 1000})
    gw1 = FakeGateway(st_full)
    t1 = CraftTask(
        gw1,
        "c1",
        [CraftPlan(gear_id="gear:armor:1", target_count=1000, enabled=True)],
        keep_monitoring=False,
    )
    assert t1.run_step() == "all_craft_completed"

    st_drop = _make_state(stock={"gear:armor:1": 900})
    gw2 = FakeGateway([st_full, st_drop])
    t2 = CraftTask(
        gw2,
        "c1",
        [CraftPlan(gear_id="gear:armor:1", target_count=1000, enabled=True)],
        keep_monitoring=True,
    )
    assert t2.run_step() == "monitoring"
    assert gw2.calls == []
    assert t2.run_step() == "crafting"
    assert gw2.calls[0]["option"] == "armor~1~100~1"


def test_craft_task_continuous_mode_and_max_batch_size():
    st = _make_state(buildings=[{"type": "armory", "copy": 1, "level": 10}], stock={"gear:armor:1": 50000})
    gw = FakeGateway(st)
    task = CraftTask(
        gw,
        "c1",
        [CraftPlan(gear_id="gear:armor:1", target_count=0, enabled=True)],
        max_batch_size=300,
    )
    assert task.run_step() == "crafting"
    assert gw.calls[0]["option"] == "armor~1~300~1"


def test_craft_task_sub_plot_workshop_and_blocked_conditions():
    # City level 3 with free sub-plot #102 (fallback metadata from quarter.plots)
    st_ok = _make_state(
        city_level=3,
        buildings=[{"type": "weapons", "copy": 102, "level": 16}],
        plots=[{"id": 2, "type": "weapons", "level": 16, "version": 7, "instance": "plot-xyz"}],
    )
    gw_ok = FakeGateway(st_ok)
    t_ok = CraftTask(gw_ok, "c1", [CraftPlan(gear_id="gear:weapon:2", target_count=50, enabled=True)])
    assert t_ok.run_step() == "crafting"
    assert gw_ok.calls[0] == {
        "action": "craft",
        "target": "weapons",
        "option": "weapon~2~50~102~7~plot-xyz",
        "city_id": "c1",
    }

    # Blocked when city level < 3
    st_lv2 = _make_state(
        city_level=2,
        buildings=[{"type": "weapons", "copy": 102, "level": 16}],
        plots=[{"id": 2, "type": "weapons", "level": 16, "version": 7, "instance": "plot-xyz"}],
    )
    ws_lv2 = collect_city_workshops(st_lv2)
    assert ws_lv2[0]["blocked_reason"] != ""
    assert ws_lv2[0]["idle"] is False

    # Blocked when plot is in city.queued / city.works
    st_busy_build = _make_state(
        city_level=3,
        buildings=[{"type": "weapons", "copy": 102, "level": 16}],
        plots=[{"id": 2, "type": "weapons", "level": 16, "version": 7, "instance": "plot-xyz"}],
        queued=[{"type": "weapons", "copy": 102}],
    )
    ws_busy = collect_city_workshops(st_busy_build)
    assert ws_busy[0]["blocked_reason"] != ""
    assert ws_busy[0]["idle"] is False


def test_craft_task_low_level_workshop_picks_unlocked_lower_tier():
    # Armory #1 Lv.32 is busy, sub-plot #102 Lv.16 is idle.
    # Plan 1: gear:armor:5 (req Lv.32, armorForge 32)
    # Plan 2: gear:armor:3 (req Lv.16, armorForge 16)
    st = _make_state(
        city_level=3,
        buildings=[
            {"type": "armory", "copy": 1, "level": 32},
            {"type": "armory", "copy": 102, "level": 16},
        ],
        plots=[{"id": 2, "type": "armory", "level": 16, "version": 3, "instance": "sub-102"}],
        tech={"armorForge": 32},
        jobs=[{"workshop": "armory", "copy": 1, "item": "gear:armor:5", "amount": 500, "due": 1_120_000, "command": "j1"}],
    )
    gw = FakeGateway(st)
    task = CraftTask(
        gw,
        "c1",
        [
            CraftPlan(gear_id="gear:armor:5", target_count=1000, enabled=True),
            CraftPlan(gear_id="gear:armor:3", target_count=200, enabled=True),
        ],
    )
    assert task.run_step() == "crafting"
    assert gw.calls[0]["option"] == "armor~3~200~102~3~sub-102"


def test_craft_task_even_craft_prioritizes_lower_stock():
    st = _make_state(
        buildings=[{"type": "armory", "copy": 1, "level": 16}],
        stock={"gear:armor:1": 500, "gear:armor:2": 100},
    )
    gw = FakeGateway(st)
    task = CraftTask(
        gw,
        "c1",
        [
            CraftPlan(gear_id="gear:armor:1", target_count=1000, enabled=True),
            CraftPlan(gear_id="gear:armor:2", target_count=1000, enabled=True),
        ],
        even_craft=True,
        max_batch_size=50,
    )
    assert task.run_step() == "crafting"
    assert gw.calls[0]["option"] == "armor~2~50~1"


def test_craft_task_min_batch_size_and_final_remainder():
    # Core gear costs 100 each; resources allow only 5.
    # Continuous (target=0) with min_batch_size=10 => wait for resources.
    st_low = _make_state(
        buildings=[{"type": "stables", "copy": 1, "level": 10}],
        resources={"grain": 500, "wood": 500, "stone": 500, "iron": 500, "gold": 500},
    )
    gw_cont = FakeGateway(st_low)
    t_cont = CraftTask(
        gw_cont,
        "c1",
        [CraftPlan(gear_id="gear:core:1", target_count=0, enabled=True)],
        min_batch_size=10,
    )
    assert t_cont.run_step() == "waiting_resources"
    assert gw_cont.calls == []

    # Final remainder: target=5, stock=0 => remaining=5 == affordable=5 (< min_batch_size 10) => still crafts!
    gw_fin = FakeGateway(st_low)
    t_fin = CraftTask(
        gw_fin,
        "c1",
        [CraftPlan(gear_id="gear:core:1", target_count=5, enabled=True)],
        min_batch_size=10,
    )
    assert t_fin.run_step() == "crafting"
    assert gw_fin.calls[0]["option"] == "core~1~5~1"


def test_craft_task_reserve_triggers_cooldown_and_ignores_barracks_jobs():
    st = _make_state(
        buildings=[{"type": "stables", "copy": 1, "level": 10}],
        resources={"grain": 500, "wood": 500, "stone": 500, "iron": 500, "gold": 500},
        jobs=[
            {"workshop": "barracks", "copy": 1, "army": "a1", "due": 1_030_000, "command": "train-1"},
        ],
    )
    info = collect_city_gear_state(st)
    assert info["jobs"] == []
    assert info["workshops"][0]["idle"] is True

    gw = FakeGateway(st)
    task = CraftTask(
        gw,
        "c1",
        [CraftPlan(gear_id="gear:core:1", target_count=10, enabled=True)],
        min_batch_size=1,
        reserve={"gold": 500},
        resource_cooldown=60.0,
    )
    assert task.run_step() == "waiting_resources"
    assert task._resource_cooldown_until > time.time()


def test_manual_start_and_cancel_craft():
    st = _make_state(buildings=[{"type": "stables", "copy": 1, "level": 10}])
    gw = FakeGateway(st)
    res = start_craft_order(gw, "c1", st, "gear:core:1", 3)
    assert res["quantity"] == 3
    assert gw.calls[-1] == {
        "action": "craft",
        "target": "stables",
        "option": "core~1~3~1",
        "city_id": "c1",
    }

    cancel_craft_job(gw, "c1", "job-99")
    assert gw.calls[-1] == {
        "action": "cancel-military",
        "target": "job-99",
        "option": "craft",
        "city_id": "c1",
    }
