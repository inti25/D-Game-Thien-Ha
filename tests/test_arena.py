"""Tests for Lôi Đài (ArenaProfile, ArenaTask, tactics planning, and session filtering)."""

from datetime import datetime, timedelta, timezone
import time

import pytest

from dthienha.arena import ArenaTask, arena_session_allowed, arena_session_kind, plan_arena_round_order
from dthienha.battle import OrderGuard
from dthienha.catalog import ADVISOR_PLANS, ARENA_CORE_GEAR_ID
from dthienha.engine import AutomationEngine, TaskStatus
from dthienha.profile import ArenaGroupConfig, ArenaProfile

_VN_TZ = timezone(timedelta(hours=7))


def _ts_vn(hour: int, minute: int = 0) -> int:
    return int(datetime(2026, 12, 22, hour, minute, tzinfo=_VN_TZ).timestamp() * 1000)


class _FakeArenaGateway:
    def __init__(self, arena_state):
        self.arena_state = arena_state
        self.actions = []

    def get_arena(self, *, history="podium", city_id=None):
        return self.arena_state

    def arena_action(self, action, *, start, payload=None, revision=None, city_id=None, command=None):
        self.actions.append((action, start, revision, payload, city_id))
        if action == "join":
            self.arena_state = {
                **self.arena_state,
                "count": int(self.arena_state.get("count") or 0) + 1,
                "mine": {
                    "id": "entry-1",
                    "revision": 1,
                    "commander": {"id": payload["warrior"], "title": "Quan Vũ"},
                    "advisor": {"id": payload["scholar"], "title": "Gia Cát Lượng"},
                    "lineup": {
                        "formation": "truy",
                        "tactic": "balanced",
                        "defaultPlan": "",
                        "groups": [{"kind": "infantry", "count": 10000, "gear": [None, None, None]}],
                    },
                },
            }
        elif action == "save" and isinstance(self.arena_state.get("mine"), dict):
            self.arena_state = {
                **self.arena_state,
                "mine": {
                    **self.arena_state["mine"],
                    "revision": int(revision or 0) + 1,
                    "lineup": payload["lineup"],
                },
            }
        elif action == "withdraw":
            self.arena_state = {**self.arena_state, "mine": None}
        return self.arena_state


def test_arena_profile_defaults_gear_validation_and_lineup():
    ap = ArenaProfile()
    assert ap.total_troops() == 10000
    assert ap.session_filter == "all"
    lineup = ap.to_server_lineup()
    assert lineup["groups"] == [{"kind": "infantry", "count": 10000, "gear": [None, None, None]}]

    # Slot 0 rejects wrong main gear type; slots 1 & 2 allow any tier-5 gear; siege forces core gear
    inf = ArenaGroupConfig(kind="infantry", count=4000, gear=["gear:weapon:5", "gear:mount:5", "gear:weapon:5"])
    assert inf.gear == [None, "gear:mount:5", "gear:weapon:5"]
    inf_ok = ArenaGroupConfig(kind="infantry", count=4000, gear=["gear:armor:5", "gear:weapon:5", "gear:mount:5"])
    assert inf_ok.gear == ["gear:armor:5", "gear:weapon:5", "gear:mount:5"]
    siege = ArenaGroupConfig(kind="siege", count=1000, gear=["gear:armor:5", "gear:mount:5", None])
    assert siege.gear == [ARENA_CORE_GEAR_ID, None, None]

    # Invalid totals raise ValueError
    ap_empty = ArenaProfile(groups=[ArenaGroupConfig(kind="infantry", count=0)])
    with pytest.raises(ValueError):
        ap_empty.to_server_lineup()

    ap_over = ArenaProfile(
        groups=[
            ArenaGroupConfig(kind="infantry", count=7000),
            ArenaGroupConfig(kind="archery", count=4000),
        ]
    )
    with pytest.raises(ValueError):
        ap_over.to_server_lineup()


def test_arena_session_kind_and_filter():
    morning = _ts_vn(11, 0)
    evening = _ts_vn(20, 0)
    assert arena_session_kind(morning) == "morning"
    assert arena_session_kind(evening) == "evening"
    assert arena_session_allowed(morning, "all") is True
    assert arena_session_allowed(morning, "morning") is True
    assert arena_session_allowed(morning, "evening") is False
    assert arena_session_allowed(evening, "evening") is True
    assert arena_session_allowed(evening, "morning") is False


def test_arena_task_auto_join_save_resync_and_strict_officers():
    start_ms = _ts_vn(20, 0)
    now_ms = _ts_vn(16, 0)
    base_state = {
        "phase": "open",
        "start": start_ms,
        "open": _ts_vn(15, 0),
        "close": _ts_vn(19, 50),
        "now": now_ms,
        "count": 5,
        "cancelled": False,
        "mine": None,
        "officers": [
            {"id": "w1", "title": "Quan Vũ", "kind": "Võ", "level": 40, "hp": 1000},
            {"id": "s1", "title": "Gia Cát Lượng", "kind": "Văn", "level": 50, "hp": 800},
        ],
    }

    # Session filter skips evening when morning-only
    gw_skip = _FakeArenaGateway(base_state)
    ap_morning = ArenaProfile(warrior_id="w1", scholar_id="s1", session_filter="morning")
    assert ArenaTask(gw_skip, ap_morning, notify=lambda _: None).run_step() == "session_skipped"
    assert gw_skip.actions == []

    # Strict officer check: busy officer blocks join
    gw_busy = _FakeArenaGateway({**base_state, "officers": [base_state["officers"][0]]})
    ap = ArenaProfile(
        warrior_id="w1",
        warrior_name="Quan Vũ",
        scholar_id="s1",
        scholar_name="Gia Cát Lượng",
        formation="cau",
        tactic="duel",
        groups=[
            ArenaGroupConfig(kind="infantry", count=6000, gear=["gear:armor:5", "gear:mount:5", None]),
            ArenaGroupConfig(kind="archery", count=4000, gear=["gear:weapon:5", None, None]),
        ],
    )
    assert ArenaTask(gw_busy, ap, notify=lambda _: None).run_step() == "officers_busy"
    assert gw_busy.actions == []

    # Happy path: join + auto-save customized lineup
    gw = _FakeArenaGateway(base_state)
    task = ArenaTask(gw, lambda: ap, notify=lambda _: None)
    assert task.run_step() == "joined_and_saved"
    assert [a[0] for a in gw.actions] == ["join", "save"]
    assert gw.actions[0][3] == {"warrior": "w1", "scholar": "s1"}
    assert gw.actions[1][3]["lineup"]["formation"] == "cau"

    # Equal lineup -> registered_waiting (no redundant save)
    gw.actions.clear()
    assert task.run_step() == "registered_waiting"
    assert gw.actions == []

    # Change local lineup -> auto-resync in open phase
    ap.formation = "hac-duc"
    assert task.run_step() == "lineup_saved"
    assert gw.actions[0][0] == "save"
    assert gw.actions[0][3]["lineup"]["formation"] == "hac-duc"


def test_arena_round_planning_and_order_guard():
    ap = ArenaProfile(
        formation="truy",
        tactic="duel",
        auto_counter_formation=True,
        use_advisor_plan="auto",
    )

    # Round 1: foe formation unknown -> default formation 'truy', auto plan -> 'flood'
    run_r1 = {
        "battle": {
            "rounds": [],
            "roundStart": 900,
            "endsAt": 10000,
            "armies": [
                {
                    "id": "ally-1",
                    "side": "ally",
                    "status": "ready",
                    "units": 10000,
                    "commander": {"title": "Quan Vũ", "hp": 1000},
                    "advisor": {"title": "Gia Cát Lượng", "hp": 600},
                },
                {
                    "id": "foe-1",
                    "side": "foe",
                    "status": "ready",
                    "units": 10000,
                    "commander": {"title": "Lữ Bố", "hp": 1000},
                },
            ],
        }
    }
    p1 = plan_arena_round_order(run_r1, ap)
    assert (p1["formation"], p1["plan"], p1["tactic"], p1["target"]) == ("truy", "flood", "", "foe-1")

    # Round 2: foe used 'hac-duc' -> counter 'cau'; ambush immune -> 'onslaught'
    run_r2 = {
        "battle": {
            "rounds": [{"used": {"foe-1": {"formation": "hac-duc"}}}],
            "roundStart": 900,
            "endsAt": 10000,
            "armies": [
                {
                    "id": "ally-1",
                    "side": "ally",
                    "status": "ready",
                    "units": 8500,
                    "commander": {"title": "Quan Vũ", "hp": 1000},
                    "advisor": {"title": "Gia Cát Lượng", "hp": 400},
                },
                {
                    "id": "foe-1",
                    "side": "foe",
                    "status": "ready",
                    "units": 8000,
                    "ambushImmuneUntil": 2,
                    "commander": {"title": "Lữ Bố", "hp": 1000},
                },
            ],
        }
    }
    p2 = plan_arena_round_order(run_r2, ap)
    assert (p2["formation"], p2["plan"], p2["tactic"]) == ("cau", "onslaught", "")
    assert p2["plan"] in ADVISOR_PLANS

    # Low advisor HP (<200) -> falls back to tactic; duelUsed=True -> falls back to 'assault'
    run_r2["battle"]["armies"][0]["advisor"]["hp"] = 100
    run_r2["battle"]["armies"][0]["duelUsed"] = True
    p2_fb = plan_arena_round_order(run_r2, ap)
    assert (p2_fb["plan"], p2_fb["tactic"]) == ("", "assault")

    # Low advisor HP with duel available -> sends 'duel'
    run_r2["battle"]["armies"][0]["duelUsed"] = False
    p2_duel = plan_arena_round_order(run_r2, ap)
    assert (p2_duel["plan"], p2_duel["tactic"]) == ("", "duel")

    # OrderGuard prevents duplicate order for same (start, wave, turn)
    start_ms = _ts_vn(20, 0)
    live_state = {
        "phase": "locked",
        "start": start_ms,
        "now": 1000,
        "live": {"status": "fight", "wave": 1, "turn": 2, "next": 10000, "run": run_r2},
    }
    gw = _FakeArenaGateway(live_state)
    guard = OrderGuard()
    task = ArenaTask(gw, ap, order_guard=guard, notify=lambda _: None)
    assert task.run_step() == "order_sent"
    assert gw.actions[0][0] == "order"
    assert gw.actions[0][3]["wave"] == 1
    assert gw.actions[0][3]["turn"] == 2
    assert task.run_step() == "order_already_sent"
    assert len(gw.actions) == 1


def test_arena_stops_engine_on_loss_and_out_but_keeps_waiting_on_bronze_and_win():
    ap = ArenaProfile(auto_register=True)
    start_ms = _ts_vn(11, 0)

    for elim_status in ("loss", "out"):
        state = {
            "phase": "locked",
            "start": start_ms,
            "now": start_ms + 600_000,
            "mine": {"id": "e1", "revision": 1},
            "live": {"status": elim_status, "wave": 1, "turn": 10, "next": start_ms + 630_000},
        }
        gw = _FakeArenaGateway(state)
        logs = []
        eng = AutomationEngine(log_cb=lambda _tid, m: logs.append(m))
        task = ArenaTask(gw, ap, notify=lambda m: logs.append(m))
        eng.start("arena", task, interval=1.0, jitter=0.0)
        deadline = time.time() + 2.0
        while eng.is_running("arena") and time.time() < deadline:
            time.sleep(0.05)
        try:
            assert not eng.is_running("arena"), f"arena runner must stop on status={elim_status}"
            assert eng.get_status("arena") == TaskStatus.COMPLETED
            assert task.run_step() == "arena_eliminated"
            assert any("dừng bước" in m for m in logs)
        finally:
            eng.stop("arena")

    for keep_status in ("bronze", "win", "bye", "watch"):
        state = {
            "phase": "locked",
            "start": start_ms,
            "now": start_ms + 600_000,
            "mine": {"id": "e1", "revision": 1},
            "live": {"status": keep_status, "wave": 1, "turn": 10, "next": start_ms + 630_000},
        }
        gw = _FakeArenaGateway(state)
        task = ArenaTask(gw, ap, notify=lambda _: None)
        assert task.run_step() == f"live_{keep_status}"
