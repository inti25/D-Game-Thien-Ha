"""Tests for shared battle tactics core (`dthienha.battle`)."""

from dthienha.battle import (
    BattleMonitorTask,
    BattleTacticsConfig,
    OrderGuard,
    apply_manual_formation,
    assign_targets,
    choose_army_formation,
    retreat_battle,
    summarize_battle_snapshot,
)
from dthienha.catalog import FORMATION_CYCLE, formation_matchup_label, formation_score
from dthienha.tasks.thao_phat import ThaoPhatTask


class _FakeBattleGateway:
    def __init__(self, state, battle_details=None):
        self.state = state
        self.battle_details = battle_details or {}
        self.orders = []
        self.recalls = []

    def get_state(self, city_id=None, **kwargs):
        return self.state

    def get_campaign_battle(self, run_id, owner_city_id=None):
        return self.battle_details.get(run_id, {})

    def send_campaign_order(self, run_id, round_num, formation, tactic, **kwargs):
        self.orders.append((run_id, round_num, formation, tactic, kwargs))
        return {"ok": True}

    def recall_campaign(self, march_id, kind="campaign"):
        self.recalls.append((march_id, kind))
        return {"ok": True}


def test_formation_matrix_symmetry_and_matchup_labels():
    for a in FORMATION_CYCLE:
        for b in FORMATION_CYCLE:
            assert abs((formation_score(a, b) + formation_score(b, a)) - 2.0) < 1e-9

    # truy > co > ngu-lan > cau > hac-duc > truy
    assert formation_score("truy", "co") == 1.2
    assert formation_score("co", "truy") == 0.8
    assert formation_matchup_label("truy", "co") == "✅ Khắc chế"
    assert formation_matchup_label("co", "truy") == "⚠️ Bị khắc"
    assert formation_matchup_label("truy", "truy") == "➖ Hòa"
    assert formation_matchup_label("truy", "") == "—"


def test_assign_targets_spread_more_allies_than_foes():
    allies = [
        {"id": "a1", "units": 1500, "index": 0},
        {"id": "a2", "units": 1200, "index": 1},
        {"id": "a3", "units": 1000, "index": 2},
        {"id": "a4", "units": 900, "index": 3},
    ]
    foes = [
        {"id": "f1", "units": 3000, "index": 0},
        {"id": "f2", "units": 1000, "index": 1},
        {"id": "f3", "units": 1000, "index": 2},
    ]
    assigned = assign_targets(allies, foes, target_mode="spread")
    # Lượt 1: a1->f1 (load=0.5), a2->f2 (load=1.2), a3->f3 (load=1.0)
    # Đạo dư a4 (900) phải hỗ trợ f1 (tỷ lệ 0.5 thấp nhất)
    assert assigned["a1"]["id"] == "f1"
    assert assigned["a2"]["id"] == "f2"
    assert assigned["a3"]["id"] == "f3"
    assert assigned["a4"]["id"] == "f1"


def test_assign_targets_spread_fewer_allies_than_foes():
    allies = [
        {"id": "a1", "units": 1200, "index": 0},
        {"id": "a2", "units": 800, "index": 1},
    ]
    foes = [
        {"id": "f_big1", "units": 5000, "index": 0},
        {"id": "f_big2", "units": 4000, "index": 1},
        {"id": "f_sm1", "units": 900, "index": 2},
        {"id": "f_sm2", "units": 500, "index": 3},
    ]
    assigned = assign_targets(allies, foes, target_mode="spread")
    # Chọn 2 đạo địch ít quân nhất (900, 500); trong nhóm đó a1 mạnh đánh f_sm1 (900), a2 đánh f_sm2 (500)
    assert assigned["a1"]["id"] == "f_sm1"
    assert assigned["a2"]["id"] == "f_sm2"


def test_assign_targets_focus_modes():
    allies = [{"id": "a1", "units": 1000}, {"id": "a2", "units": 800}]
    foes = [{"id": "f1", "units": 2000, "index": 0}, {"id": "f2", "units": 500, "index": 1}]
    weak = assign_targets(allies, foes, target_mode="focus_weakest")
    strong = assign_targets(allies, foes, target_mode="focus_strongest")
    assert {v["id"] for v in weak.values()} == {"f2"}
    assert {v["id"] for v in strong.values()} == {"f1"}


def test_choose_army_formation_direct_counter_and_matrix_fallback():
    cfg = BattleTacticsConfig(target_mode="spread", auto_counter_formation=True, formation="auto")
    ally = {"id": "a1", "formation": "truy"}
    foe_known = {"id": "f1", "units": 1000, "formation": "hac-duc"}
    fmt, reason = choose_army_formation(ally, foe_known, [foe_known], {"rounds": []}, cfg)
    assert fmt == "cau"  # cau > hac-duc
    assert "Khắc chế" in reason

    # Mục tiêu chưa lộ trận -> fallback ma trận 5x5 theo các địch đã lộ trận
    foe_hidden = {"id": "f2", "units": 500}
    foe_heavy = {"id": "f3", "units": 3000, "formation": "ngu-lan"}
    fmt2, reason2 = choose_army_formation(ally, foe_hidden, [foe_hidden, foe_heavy], {"rounds": []}, cfg)
    assert fmt2 == "co"  # co > ngu-lan
    assert "5×5" in reason2


def test_order_guard_prevents_duplicate_orders_between_thaophat_and_battle_monitor():
    run = {
        "command": "run-shared",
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
                {"id": "a1", "side": "ally", "status": "ready", "units": 1000, "formation": "truy"},
                {"id": "a2", "side": "ally", "status": "ready", "units": 800, "formation": "truy"},
                {"id": "f1", "side": "foe", "status": "ready", "units": 1200, "formation": "co"},
                {"id": "f2", "side": "foe", "status": "ready", "units": 700, "formation": "ngu-lan"},
            ],
        },
    }
    state = {
        "world": {"clock": {"now": 1000}},
        "city": {"id": "c1"},
        "services": {"military": {"armies": []}, "missions": {"active": run, "additional": [], "camps": {}}},
    }
    gw = _FakeBattleGateway(state, battle_details={"run-shared": {"run": run, "at": 1000}})
    guard = OrderGuard()
    cfg = BattleTacticsConfig(target_mode="spread", auto_counter_formation=True)
    tp = ThaoPhatTask(gw, "c1", order_guard=guard, battle_config_getter=lambda: cfg, notify=lambda _: None)
    bm = BattleMonitorTask(gw, lambda: cfg, city_id="c1", order_guard=guard, notify=lambda _: None)

    assert tp.run_step() == "orders_sent"
    assert len(gw.orders) == 2
    # a1 đánh f1 (co -> truy), a2 đánh f2 (ngu-lan -> co)
    order_map = {o[4]["army_id"]: (o[4]["target"], o[2]) for o in gw.orders}
    assert order_map == {"a1": ("f1", "truy"), "a2": ("f2", "co")}

    # Chạy tiếp BattleMonitorTask ở cùng hiệp -> không gửi trùng lệnh
    assert bm.run_step() == "orders_sent"
    assert len(gw.orders) == 2


def test_battle_monitor_handles_multiple_battles_and_non_campaign_runs():
    def _mk_run(rid, camp):
        return {
            "command": rid,
            "owner": "c1",
            "camp": camp,
            "level": 3,
            "arrived": 500,
            "battle": {
                "version": 3,
                "marching": False,
                "roundStart": 900,
                "endsAt": 5000,
                "rounds": [],
                "armies": [
                    {"id": f"a-{rid}", "side": "ally", "status": "ready", "units": 1000, "formation": "truy"},
                    {"id": f"f-{rid}", "side": "foe", "status": "ready", "units": 800, "formation": "hac-duc"},
                ],
            },
        }

    r1 = _mk_run("r1", "grass-bandits")
    r2 = _mk_run("r2", "custom-skirmish")
    state = {
        "world": {"clock": {"now": 1000}},
        "city": {"id": "c1"},
        "services": {"missions": {"active": r1, "additional": [r2]}},
    }
    gw = _FakeBattleGateway(
        state,
        battle_details={"r1": {"run": r1, "at": 1000}, "r2": {"run": r2, "at": 1000}},
    )
    bm = BattleMonitorTask(gw, BattleTacticsConfig(target_mode="spread"), city_id="c1", notify=lambda _: None)
    assert bm.run_step() == "orders_sent"
    assert {o[0] for o in gw.orders} == {"r1", "r2"}
    assert all(o[2] == "cau" for o in gw.orders)

    snap = summarize_battle_snapshot(r2, {"run": r2, "at": 1000}, 1000, BattleTacticsConfig())
    assert snap["allies"][0]["matchup_label"] == "✅ Khắc chế"
    assert snap["foes"][0]["formation_label"] == "Hạc Dực"


def test_manual_change_formation_and_retreat():
    run_orders = {
        "command": "r-ord",
        "owner": "c1",
        "arrived": 500,
        "battle": {
            "version": 3,
            "marching": False,
            "roundStart": 900,
            "endsAt": 5000,
            "rounds": [],
            "armies": [
                {"id": "a1", "side": "ally", "status": "ready", "units": 500, "formation": "truy"},
                {"id": "f1", "side": "foe", "status": "ready", "units": 500, "formation": "co"},
            ],
        },
    }
    run_march = {"command": "r-mar", "owner": "c1", "arrived": 9000}
    gw = _FakeBattleGateway({}, battle_details={"r-ord": {"run": run_orders, "at": 1000}})

    updated = apply_manual_formation(gw, run_orders, "ngu-lan", BattleTacticsConfig())
    assert updated == 1
    assert gw.orders[0][2] == "ngu-lan"

    assert retreat_battle(gw, run_march, 1000) == "recalled"
    assert gw.recalls == [("r-mar", "campaign")]

    assert retreat_battle(gw, run_orders, 1000) == "retreat_ordered"
    assert gw.orders[-1][4]["retreat_all"] is True
