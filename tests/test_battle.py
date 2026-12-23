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


def _make_man_elite_battle(
    *,
    guard_count: int = 0,
    elite_count: int = 300,
    elite_start: int = 1000,
    elite_id: str = "boss_1",
    elite_title: str = "Thống lĩnh Hung Nô",
    rounds: list | None = None,
    capture_rules: str = "man-elite-v1",
    adv1_hp: int = 300,
    adv2_hp: int = 500,
    ally1_morale: int = 80,
):
    armies = [
        {
            "id": "a1",
            "side": "ally",
            "status": "ready",
            "commander": {"title": "Quan Vũ"},
            "advisor": {"title": "Gia Cát", "hp": adv1_hp},
            "morale": ally1_morale,
            "lines": [{"count": 1000, "start": 1000}],
            "formation": "truy",
            "tactic": "balanced",
        },
        {
            "id": "a2",
            "side": "ally",
            "status": "ready",
            "commander": {"title": "Trương Phi"},
            "advisor": {"title": "Chu Du", "hp": adv2_hp},
            "morale": 90,
            "lines": [{"count": 1000, "start": 1000}],
            "formation": "cau",
            "tactic": "assault",
        },
    ]
    if guard_count > 0:
        armies.append(
            {
                "id": "f_guard",
                "side": "foe",
                "status": "ready",
                "commander": {"title": "Lính hộ vệ"},
                "elite": False,
                "lines": [{"count": guard_count, "start": 1000}],
                "formation": "co",
            }
        )
    armies.append(
        {
            "id": "f_boss",
            "side": "foe",
            "status": "ready",
            "commander": {"id": elite_id, "title": elite_title},
            "elite": True,
            "lines": [{"count": elite_count, "start": elite_start}],
            "formation": "ngu-lan",
        }
    )
    return {
        "captureRules": capture_rules,
        "rounds": list(rounds or []),
        "armies": armies,
    }


def test_capture_disabled_by_default():
    from dthienha.battle import CaptureContext, plan_round_orders

    battle = _make_man_elite_battle(guard_count=0, elite_count=200, elite_start=1000)
    orders = plan_round_orders(
        battle,
        BattleTacticsConfig(),  # auto_capture_elite=False mặc định
        capture_ctx=CaptureContext(current_coin=500, works_free_slots=2),
    )
    assert all(o.plan != "capture" for o in orders)


def test_capture_respects_coin_slots_and_owned_guards():
    from dthienha.battle import CaptureContext, plan_round_orders

    cfg = BattleTacticsConfig(auto_capture_elite=True, capture_min_coin=100, capture_max_hp_pct=35, capture_max_attempts=5)
    battle = _make_man_elite_battle(guard_count=0, elite_count=250, elite_start=1000)

    # Chốt 1: Coin <= capture_min_coin -> không gửi capture
    o_low_coin = plan_round_orders(battle, cfg, capture_ctx=CaptureContext(current_coin=100, works_free_slots=2))
    assert all(o.plan != "capture" for o in o_low_coin)

    # Chốt 2a: Võ Tướng Phủ đầy -> không gửi capture
    o_full = plan_round_orders(battle, cfg, capture_ctx=CaptureContext(current_coin=500, works_free_slots=0))
    assert all(o.plan != "capture" for o in o_full)

    # Chốt 2b: Tướng đã sở hữu -> không gửi capture
    o_owned = plan_round_orders(
        battle,
        cfg,
        capture_ctx=CaptureContext(current_coin=500, works_free_slots=2, owned_officer_ids=frozenset({"boss_1"})),
    )
    assert all(o.plan != "capture" for o in o_owned)


def test_capture_isolates_guards_waits_hp_threshold_then_single_catcher_and_others_guard():
    from dthienha.battle import CaptureContext, plan_round_orders

    cfg = BattleTacticsConfig(auto_capture_elite=True, capture_min_coin=100, capture_max_hp_pct=35, capture_max_attempts=5)
    ctx = CaptureContext(current_coin=500, works_free_slots=2)

    # 1. Còn lính hộ vệ thường -> diệt lính hộ vệ trước, không đụng Tướng Man tộc
    b_guards = _make_man_elite_battle(guard_count=400, elite_count=250, elite_start=1000)
    o_guards = plan_round_orders(b_guards, cfg, capture_ctx=ctx)
    assert all(o.target_id == "f_guard" and o.plan != "capture" for o in o_guards)

    # 2. Hết hộ vệ nhưng Tướng Man tộc còn 60% (> 35%) -> đánh cấu rỉa
    b_high_hp = _make_man_elite_battle(guard_count=0, elite_count=600, elite_start=1000)
    o_high = plan_round_orders(b_high_hp, cfg, capture_ctx=ctx)
    assert all(o.target_id == "f_boss" and o.plan != "capture" and o.tactic != "guard" for o in o_high)

    # 3. Tướng Man tộc còn 30% (<= 35%) -> đúng 1 đội có advisor HP cao nhất gửi capture, đội còn lại Cố thủ (guard)
    b_ready = _make_man_elite_battle(guard_count=0, elite_count=300, elite_start=1000, adv1_hp=300, adv2_hp=500)
    o_ready = plan_round_orders(b_ready, cfg, capture_ctx=ctx)
    by_id = {o.army_id: o for o in o_ready}
    assert by_id["a2"].plan == "capture"
    assert by_id["a2"].tactic == ""
    assert by_id["a2"].target_id == "f_boss"
    assert by_id["a1"].plan == ""
    assert by_id["a1"].tactic == "guard"


def test_capture_respects_max_attempts_per_battle():
    from dthienha.battle import CaptureContext, plan_round_orders

    cfg = BattleTacticsConfig(auto_capture_elite=True, capture_min_coin=100, capture_max_hp_pct=35, capture_max_attempts=3)
    ctx = CaptureContext(current_coin=500, works_free_slots=2)
    past_rounds = [{"actions": [{"kind": "capture-miss"}]} for _ in range(3)]
    battle = _make_man_elite_battle(guard_count=0, elite_count=200, elite_start=1000, rounds=past_rounds)
    orders = plan_round_orders(battle, cfg, capture_ctx=ctx)
    assert all(o.plan != "capture" for o in orders)


def test_capture_fail_closed_when_context_incomplete_or_coin_exhausted_in_tick():
    from dthienha.battle import CaptureContext, execute_battle_orders, plan_round_orders

    cfg = BattleTacticsConfig(auto_capture_elite=True, capture_min_coin=100, capture_max_hp_pct=35, capture_max_attempts=5)
    battle = _make_man_elite_battle(guard_count=0, elite_count=250, elite_start=1000)

    # Fail-closed: thiếu capture_ctx, current_coin hoặc works_free_slots -> không gửi capture
    assert all(o.plan != "capture" for o in plan_round_orders(battle, cfg, capture_ctx=None))
    assert all(o.plan != "capture" for o in plan_round_orders(battle, cfg, capture_ctx=CaptureContext(current_coin=None, works_free_slots=2)))
    assert all(o.plan != "capture" for o in plan_round_orders(battle, cfg, capture_ctx=CaptureContext(current_coin=500, works_free_slots=None)))

    # Trừ tạm 5 Coin mỗi lệnh capture thành công trong cùng tick
    class _StubBattleGw:
        def __init__(self):
            self.plans = []

        def get_campaign_battle(self, run_id, *, owner_city_id=None):
            return {"at": 1000, "finished": False, "run": {"command": run_id, "owner": "c1", "battle": battle}}

        def send_campaign_order(self, *args, **kwargs):
            self.plans.append(kwargs.get("plan"))
            return {"ok": True}

    gw = _StubBattleGw()
    shared_ctx = CaptureContext(current_coin=104, works_free_slots=2)  # > 100, trừ 5 còn 99 <= 100
    run1 = {"command": "r1", "owner": "c1", "battle": battle}
    run2 = {"command": "r2", "owner": "c1", "battle": battle}
    execute_battle_orders(gw, run1, 1000, cfg, capture_ctx=shared_ctx, notify=lambda _m: None)
    assert "capture" in gw.plans
    assert shared_ctx.current_coin == 99
    gw.plans.clear()
    execute_battle_orders(gw, run2, 1000, cfg, capture_ctx=shared_ctx, notify=lambda _m: None)
    assert "capture" not in gw.plans


def test_extract_capture_context_reads_coin_and_works_slots():
    from dthienha.battle import extract_capture_context

    state = {
        "lord": {"funds": {"coin": 250}},
        "city": {"buildings": [{"type": "works", "level": 3}]},  # cap = 4 + 3 = 7
        "officers": [
            {"id": "o1", "title": "Quan Vũ", "kind": "Võ"},
            {"id": "o2", "title": "Triệu Vân", "kind": "Võ"},
            {"id": "c1", "title": "Gia Cát", "kind": "Văn"},
        ],
    }
    ctx = extract_capture_context(state)
    assert ctx.current_coin == 250
    assert ctx.works_free_slots == 5  # 7 - 2 võ tướng
    assert "o1" in ctx.owned_officer_ids
    assert "quan vũ" in ctx.owned_officer_titles

    # Thành chưa xây Võ Tướng Phủ (works_lv = 0) -> fail-closed works_free_slots = 0
    ctx_no_works = extract_capture_context({"lord": {"coin": 200}, "city": {"buildings": []}, "officers": []})
    assert ctx_no_works.works_free_slots == 0
