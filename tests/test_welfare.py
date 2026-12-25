"""Tests for Welfare (Bổng lộc & Quà Online) gateway methods, profile, task, runtime sync, and CLI."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from dthienha import cli, runtime
from dthienha.catalog import LOG_CHANNEL_LABELS, ONLINE_GIFT_STEPS, TASK_LABELS
from dthienha.gateway import DThienHaGateway, GatewayError, SessionExpiredError
from dthienha.profile import Profile, WelfareProfile
from dthienha.tasks.welfare import WelfareTask, parse_festival_journey

_VN_TZ = timezone(timedelta(hours=7))


def _ms(year: int, month: int, day: int, hour: int = 10, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=_VN_TZ).timestamp() * 1000)


class _FakeHttpResp:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body
        self.headers = {}

    def json(self):
        return self._body


class _FakeHttpSession:
    def __init__(self):
        self.headers = {}
        self.posts: list[tuple[str, dict]] = []

    def post(self, url, json=None, headers=None, timeout=25.0):
        self.posts.append((url, json))
        return _FakeHttpResp(200, {"ok": True})


class _FakeWelfareGateway:
    def __init__(self, *, state=None, pulse_resp=None):
        self.state = state if state is not None else {"lord": {"stipend": {"available": False, "day": 1}}}
        self.pulse_resp = pulse_resp if pulse_resp is not None else {"gifts": {"day": 1, "total": 0, "onlineClaimed": []}}
        self.calls: list[tuple] = []
        self.fail_pulse_exc: Exception | None = None
        self.fail_state_exc: Exception | None = None
        self.fail_claim_gift_exc: Exception | None = None

    def get_state(self, city_id=None, **kwargs):
        self.calls.append(("get_state",))
        if self.fail_state_exc is not None:
            raise self.fail_state_exc
        return self.state

    def claim_stipend(self, day: int, *, command=None):
        self.calls.append(("claim_stipend", int(day)))
        return {"ok": True}

    def pulse_gifts(self, visit_id: str, *, closing: bool = False):
        self.calls.append(("pulse_gifts", str(visit_id), bool(closing)))
        if self.fail_pulse_exc is not None:
            raise self.fail_pulse_exc
        return self.pulse_resp

    def claim_gift(self, kind: str, step: int, day: int, *, command=None):
        self.calls.append(("claim_gift", kind, int(step), int(day)))
        if self.fail_claim_gift_exc is not None:
            raise self.fail_claim_gift_exc
        return {"ok": True}


def test_gateway_welfare_endpoints():
    http = _FakeHttpSession()
    gw = DThienHaGateway(http, "acc1")

    gw.claim_stipend(42, command="cmd-1")
    gw.pulse_gifts("visit-1")
    gw.pulse_gifts("visit-1", closing=True)
    gw.claim_gift("online", 10, 42, command="cmd-2")

    assert http.posts[0][0].endswith("/api/lord/stipend")
    assert http.posts[0][1] == {"command": "cmd-1", "day": 42}

    assert http.posts[1][0].endswith("/api/gifts/pulse")
    assert http.posts[1][1] == {"visit": "visit-1"}

    assert http.posts[2][0].endswith("/api/gifts/pulse")
    assert http.posts[2][1] == {"visit": "visit-1", "closing": True}

    assert http.posts[3][0].endswith("/api/gifts/claim")
    assert http.posts[3][1] == {"command": "cmd-2", "kind": "online", "step": 10, "day": 42}


def test_welfare_profile_defaults_roundtrip_and_catalogs():
    assert TASK_LABELS["welfare"] == "Phúc lợi"
    assert LOG_CHANNEL_LABELS["welfare"] == "Phúc lợi"
    assert ONLINE_GIFT_STEPS == (1, 5, 10, 20, 30, 45, 60)

    # Legacy profile JSON without welfare defaults all three checkboxes to True
    p_old = Profile.from_dict({"username": "u", "server_id": "S1"})
    assert p_old.welfare.auto_stipend is True
    assert p_old.welfare.auto_online_gift is True
    assert p_old.welfare.auto_festival_dice is True
    assert p_old.welfare.enabled is True

    # Roundtrip with disabled flags
    p_old.welfare = WelfareProfile(
        auto_stipend=False,
        auto_online_gift=True,
        auto_festival_dice=False,
        interval_seconds=20.0,
    )
    raw = json.loads(json.dumps(p_old.to_dict()))
    p_loaded = Profile.from_dict(raw)
    assert p_loaded.welfare.auto_stipend is False
    assert p_loaded.welfare.auto_online_gift is True
    assert p_loaded.welfare.auto_festival_dice is False
    assert p_loaded.welfare.interval_seconds == 20.0
    assert p_loaded.welfare.enabled is True

    p_off = WelfareProfile(auto_stipend=False, auto_online_gift=False, auto_festival_dice=False)
    assert p_off.enabled is False


def test_welfare_task_claims_stipend_and_only_online_gifts_then_standby_and_rollover():
    now_holder = [_ms(2026, 12, 23, 10, 0)]
    reset_at = _ms(2026, 12, 24, 0, 0)
    state = {
        "lord": {
            "stipend": {
                "available": True,
                "day": 7,
                "asOf": now_holder[0],
                "needsGoldRoom": 0,
                "reward": {"gold": 50000},
            }
        }
    }
    gw = _FakeWelfareGateway(
        state=state,
        pulse_resp={
            "gifts": {
                "day": 7,
                "total": 600,  # 10 min -> steps 1, 5, 10 ready
                "onlineClaimed": [1],
                "loginReady": 1,  # MUST be ignored
                "opening": {"ready": 2, "days": 3, "claimed": []},  # MUST be ignored
                "resetAt": reset_at,
            }
        },
    )
    logs: list[str] = []
    task = WelfareTask(gw, WelfareProfile(), notify=logs.append, clock_ms_fn=lambda: now_holder[0])

    assert task.run_step() == "welfare_updated"
    assert ("claim_stipend", 7) in gw.calls
    claimed = [c for c in gw.calls if c[0] == "claim_gift"]
    assert claimed == [
        ("claim_gift", "online", 5, 7),
        ("claim_gift", "online", 10, 7),
    ]
    # Pulse used a persistent visit id
    pulses = [c for c in gw.calls if c[0] == "pulse_gifts"]
    assert len(pulses) == 1
    assert pulses[0][2] is False
    visit_id = pulses[0][1]

    # Finish all 7 milestones -> closes visit & switches to zero-HTTP standby
    gw.calls.clear()
    gw.pulse_resp = {
        "gifts": {
            "day": 7,
            "total": 3600,
            "onlineClaimed": [1, 5, 10],
            "resetAt": reset_at,
        }
    }
    assert task.run_step() == "welfare_updated"
    assert [c for c in gw.calls if c[0] == "claim_gift"] == [
        ("claim_gift", "online", 20, 7),
        ("claim_gift", "online", 30, 7),
        ("claim_gift", "online", 45, 7),
        ("claim_gift", "online", 60, 7),
    ]
    assert ("pulse_gifts", visit_id, True) in gw.calls

    # Next step same day -> zero HTTP calls standby
    gw.calls.clear()
    assert task.run_step() == "welfare_standby"
    assert gw.calls == []
    assert task.suggested_wait_seconds() == 60.0

    # Cross midnight VN -> resumes automatically for day 8
    now_holder[0] = _ms(2026, 12, 24, 0, 1)
    state["lord"]["stipend"] = {
        "available": True,
        "day": 8,
        "asOf": now_holder[0],
        "needsGoldRoom": 0,
        "reward": {"gold": 55000},
    }
    gw.pulse_resp = {
        "gifts": {
            "day": 8,
            "total": 60,
            "onlineClaimed": [],
            "resetAt": _ms(2026, 12, 25, 0, 0),
        }
    }
    gw.calls.clear()
    assert task.run_step() == "welfare_updated"
    assert ("claim_stipend", 8) in gw.calls
    assert ("claim_gift", "online", 1, 8) in gw.calls
    # New visit id after previous closing
    new_pulses = [c for c in gw.calls if c[0] == "pulse_gifts" and not c[2]]
    assert len(new_pulses) == 1
    assert new_pulses[0][1] != visit_id


def test_welfare_stipend_gold_room_dedup_and_recheck_throttle():
    now_holder = [_ms(2026, 12, 23, 12, 0)]
    state = {
        "lord": {
            "stipend": {
                "available": True,
                "day": 7,
                "asOf": now_holder[0],
                "needsGoldRoom": 12000,
                "reward": {"gold": 50000},
            }
        }
    }
    gw = _FakeWelfareGateway(state=state)
    logs: list[str] = []
    cfg = WelfareProfile(auto_stipend=True, auto_online_gift=False)
    task = WelfareTask(gw, cfg, notify=logs.append, clock_ms_fn=lambda: now_holder[0])

    assert task.run_step() == "welfare_ok"
    assert len(logs) == 1
    assert "12,000" in logs[0]
    assert not any(c[0] == "claim_stipend" for c in gw.calls)

    # Within 60s -> throttled, no duplicate log, no extra get_state
    now_holder[0] += 15_000
    gw.calls.clear()
    assert task.run_step() == "welfare_ok"
    assert gw.calls == []
    assert len(logs) == 1

    # After 60s and gold room cleared -> claims stipend
    now_holder[0] += 60_000
    state["lord"]["stipend"]["needsGoldRoom"] = 0
    gw.calls.clear()
    assert task.run_step() == "welfare_updated"
    assert ("claim_stipend", 7) in gw.calls


def test_welfare_on_stop_closing_safety():
    gw = _FakeWelfareGateway()
    task = WelfareTask(gw, WelfareProfile(auto_stipend=False, auto_online_gift=True), notify=lambda _: None)

    # Before any confirmed pulse -> on_stop sends nothing
    task.on_stop()
    assert gw.calls == []

    # After confirmed pulse -> on_stop sends closing=True once
    task.run_step()
    visit_id = [c[1] for c in gw.calls if c[0] == "pulse_gifts"][0]
    gw.calls.clear()
    task.on_stop()
    assert gw.calls == [("pulse_gifts", visit_id, True)]
    gw.calls.clear()
    task.on_stop()
    assert gw.calls == []

    # On SessionExpiredError -> on_stop must NOT send closing=True
    task.run_step()
    gw.fail_pulse_exc = SessionExpiredError("Expired", status=401)
    with pytest.raises(SessionExpiredError):
        task.run_step()
    gw.calls.clear()
    gw.fail_pulse_exc = None
    task.on_stop()
    assert gw.calls == []


def test_runtime_sync_welfare_task_on_save_profile(tmp_path):
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    sess.logged_in = True
    sess.gateway = _FakeWelfareGateway()

    try:
        # Initially off
        prof = sess.profile
        prof.welfare.auto_stipend = False
        prof.welfare.auto_online_gift = False
        prof.welfare.auto_festival_dice = False
        sess.save_profile(prof)
        assert not sess.engine.is_running("welfare")

        # Turn online gift on -> starts automatically
        prof.welfare.auto_online_gift = True
        sess.save_profile(prof)
        assert sess.engine.is_running("welfare")

        # Uncheck all three -> stops automatically
        prof.welfare.auto_stipend = False
        prof.welfare.auto_online_gift = False
        prof.welfare.auto_festival_dice = False
        sess.save_profile(prof)
        assert not sess.engine.is_running("welfare")

        # Turn only festival dice on -> starts automatically
        prof.welfare.auto_festival_dice = True
        sess.save_profile(prof)
        assert sess.engine.is_running("welfare")

        # Uncheck all three -> stops automatically
        prof.welfare.auto_festival_dice = False
        sess.save_profile(prof)
        assert not sess.engine.is_running("welfare")
    finally:
        mgr.stop_all()


def test_cli_welfare_once(monkeypatch, tmp_path):
    gw = _FakeWelfareGateway(
        state={"lord": {"stipend": {"available": True, "day": 3, "needsGoldRoom": 0, "reward": {"gold": 100}}}},
        pulse_resp={"gifts": {"day": 3, "total": 60, "onlineClaimed": []}},
    )
    monkeypatch.setattr(cli, "_authenticate", lambda _args, _cfg: (gw, "quilia", "S1"))
    monkeypatch.setattr(cli, "ProfileStore", lambda u, s: runtime.ProfileStore(u, s, base_dir=tmp_path))
    args = cli.build_parser().parse_args(["welfare", "--once"])
    assert args.func(args) == 0
    assert ("claim_stipend", 3) in gw.calls
    assert ("claim_gift", "online", 1, 3) in gw.calls
    assert any(c[0] == "pulse_gifts" and c[2] is True for c in gw.calls)


def test_welfare_return_status_accuracy_and_clock_skew_and_reset_at():
    # Local clock 2 minutes ahead of server right across midnight VN
    local_now = [_ms(2026, 12, 24, 0, 1)]
    server_as_of = _ms(2026, 12, 23, 23, 59)
    server_reset_at = _ms(2026, 12, 24, 0, 0)
    gw = _FakeWelfareGateway(
        state={
            "lord": {
                "stipend": {
                    "available": False,
                    "day": 7,
                    "asOf": server_as_of,
                    "needsGoldRoom": 0,
                }
            }
        },
        pulse_resp={
            "gifts": {
                "day": 7,
                "total": 60,
                "onlineClaimed": [],
                "resetAt": server_reset_at,
            }
        },
    )
    logs: list[str] = []
    # 1) Already-claimed stipend returns welfare_ok (NOT welfare_updated)
    task_s = WelfareTask(
        gw,
        WelfareProfile(auto_stipend=True, auto_online_gift=False),
        notify=logs.append,
        clock_ms_fn=lambda: local_now[0],
    )
    assert task_s.run_step() == "welfare_ok"
    assert task_s.run_step() == "welfare_standby"

    # 2) Claiming 1 online milestone returns welfare_updated (NOT welfare_ok)
    gw.calls.clear()
    task_o = WelfareTask(
        gw,
        WelfareProfile(auto_stipend=False, auto_online_gift=True),
        notify=logs.append,
        clock_ms_fn=lambda: local_now[0],
    )
    assert task_o.run_step() == "welfare_updated"

    # 3) resetAt takes precedence over local midnight rollover
    future_reset = local_now[0] + 300_000  # 5 min ahead of local clock
    gw.pulse_resp = {
        "gifts": {
            "day": 7,
            "total": 3600,
            "onlineClaimed": list(ONLINE_GIFT_STEPS),
            "resetAt": future_reset,
        }
    }
    task_o.run_step()
    assert task_o._online_done_day is not None
    # Advance local clock across midnight (but still < future_reset) -> must STAY in standby
    local_now[0] += 60_000
    gw.calls.clear()
    assert task_o.run_step() == "welfare_standby"
    assert gw.calls == []
    # Once now >= future_reset -> rolls over
    local_now[0] = future_reset
    gw.pulse_resp = {"gifts": {"day": 8, "total": 0, "onlineClaimed": []}}
    assert task_o.run_step() == "welfare_ok"
    assert any(c[0] == "pulse_gifts" and not c[2] for c in gw.calls)


def test_welfare_gold_room_throttle_survives_negative_jitter():
    now_holder = [_ms(2026, 12, 23, 12, 0)]
    gw = _FakeWelfareGateway(
        state={
            "lord": {
                "stipend": {
                    "available": True,
                    "day": 7,
                    "asOf": now_holder[0],
                    "needsGoldRoom": 5000,
                    "reward": {"gold": 20000},
                }
            }
        }
    )
    task = WelfareTask(
        gw,
        WelfareProfile(auto_stipend=True, auto_online_gift=False),
        notify=lambda _: None,
        clock_ms_fn=lambda: now_holder[0],
    )
    assert task.run_step() == "welfare_ok"
    assert len([c for c in gw.calls if c[0] == "get_state"]) == 1

    # Simulate wait_cycle(60.0) with max negative jitter (-2.0s -> 58s elapsed)
    now_holder[0] += 58_000
    gw.calls.clear()
    assert task.run_step() == "welfare_ok"
    assert len([c for c in gw.calls if c[0] == "get_state"]) == 1


def test_session_expiry_stops_welfare_even_when_only_task_and_no_log_flood(tmp_path):
    import time
    from dthienha.auth import SessionInfo

    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    sess.logged_in = True
    sess.session_info = SessionInfo(user_id="u1", login="quilia", play=True)
    sess.gateway = _FakeWelfareGateway()

    try:
        sess.sync_welfare_task(initial_delay=60.0)
        assert sess.engine.is_running("welfare")
        # Welfare RUNNING/WAITING transitions must NOT pollute system logs
        sys_logs = sess.get_logs(channel="system")
        assert not any("Trạng thái welfare" in item["message"] for item in sys_logs)

        # When welfare is the ONLY running task, _mark_session_expired MUST still stop it
        sess._mark_session_expired("Expired", replaced=False)
        deadline = time.time() + 3.0
        while sess.engine.is_running("welfare") and time.time() < deadline:
            time.sleep(0.05)
        assert not sess.engine.is_running("welfare")
        assert "welfare" not in sess._resume_tasks
    finally:
        mgr.stop_all()


class _FakeFestivalGateway(_FakeWelfareGateway):
    def __init__(self, *, festival_data=None, roll_queue=None, state=None, pulse_resp=None):
        super().__init__(state=state, pulse_resp=pulse_resp)
        self.festival_data = festival_data if festival_data is not None else {}
        self.roll_queue = list(roll_queue or [])
        self.roll_commands: list[str] = []
        self.get_festival_exc: Exception | None = None
        self.roll_excs: list[Exception | None] = []

    def get_festival(self, *, city_id=None):
        self.calls.append(("get_festival",))
        if self.get_festival_exc is not None:
            raise self.get_festival_exc
        return dict(self.festival_data)

    def festival_action(
        self,
        action: str,
        *,
        revision: int,
        day: int,
        item_id: str = "",
        confirm: bool = False,
        city_id=None,
        command=None,
    ):
        self.calls.append(("festival_action", action, int(revision), int(day), str(command or "")))
        self.roll_commands.append(str(command or ""))
        if self.roll_excs:
            exc = self.roll_excs.pop(0)
            if exc is not None:
                raise exc
        if self.roll_queue:
            resp = self.roll_queue.pop(0)
            self.festival_data = dict(resp)
            return dict(resp)
        return dict(self.festival_data)


def test_gateway_festival_action():
    http = _FakeHttpSession()
    captured_headers: list[dict] = []
    orig_post = http.post

    def _post(url, json=None, headers=None, timeout=25.0):
        captured_headers.append(dict(headers or {}))
        return orig_post(url, json=json, headers=headers, timeout=timeout)

    http.post = _post
    gw = DThienHaGateway(http, "acc1")
    gw._default_city_id = "city-main"

    gw.festival_action("roll", revision=12, day=20261226, command="cmd-roll-1")
    assert http.posts[0][0].endswith("/api/festival")
    assert http.posts[0][1] == {
        "action": "roll",
        "id": "",
        "confirm": False,
        "command": "cmd-roll-1",
        "revision": 12,
        "day": 20261226,
    }
    assert captured_headers[0]["X-DTH-City"] == "city-main"


def test_parse_festival_journey_lap_and_tile():
    def _snap(steps: int, rolls: int = 3):
        return parse_festival_journey(
            {
                "phase": "active",
                "revision": 5,
                "day": 20261226,
                "seals": 120,
                "nextRoll": 123456,
                "now": 100000,
                "journey": {"steps": steps, "rolls": rolls},
            }
        )

    s0 = _snap(0)
    assert (s0["available"], s0["active"], s0["lap"], s0["tile"], s0["rolls"], s0["max_rolls"]) == (
        True,
        True,
        1,
        0,
        3,
        10,
    )
    s1 = _snap(1)
    assert (s1["lap"], s1["tile"]) == (1, 1)
    s36 = _snap(36)
    assert (s36["lap"], s36["tile"]) == (2, 36)
    s37 = _snap(37)
    assert (s37["lap"], s37["tile"]) == (2, 1)

    empty = parse_festival_journey({})
    assert empty["available"] is False
    assert empty["active"] is False


def test_welfare_festival_dice_drain_logs_and_next_roll_standby():
    now_holder = [_ms(2026, 12, 26, 10, 0)]
    next_roll = now_holder[0] + 3_600_000
    initial = {
        "phase": "active",
        "revision": 1,
        "day": 20261226,
        "seals": 10,
        "now": now_holder[0],
        "nextRoll": next_roll,
        "journey": {"steps": 1, "rolls": 4},
    }
    roll_queue = [
        {
            "phase": "active",
            "revision": 2,
            "day": 20261226,
            "seals": 12,
            "now": now_holder[0],
            "nextRoll": next_roll,
            "journey": {"steps": 4, "rolls": 3},
            "receipt": {"n": 3, "target": 4, "k": 0, "award": 2, "hit": False},
        },
        {
            "phase": "active",
            "revision": 3,
            "day": 20261226,
            "seals": 18,
            "now": now_holder[0],
            "nextRoll": next_roll,
            "journey": {"steps": 12, "rolls": 2},
            "receipt": {"n": 8, "target": 12, "k": 1, "award": 6, "hit": False},
        },
        {
            "phase": "active",
            "revision": 4,
            "day": 20261226,
            "seals": 20,
            "now": now_holder[0],
            "nextRoll": next_roll,
            "journey": {"steps": 15, "rolls": 1},
            "receipt": {"n": 3, "target": 15, "k": 2, "award": 2, "gift": "res", "hit": False},
        },
        {
            "phase": "active",
            "revision": 5,
            "day": 20261226,
            "seals": 47,
            "now": now_holder[0],
            "nextRoll": next_roll,
            "journey": {"steps": 180, "rolls": 0},
            "receipt": {"n": 5, "target": 36, "k": 4, "award": 27, "hit": True, "dc": True},
        },
    ]
    gw = _FakeFestivalGateway(festival_data=initial, roll_queue=roll_queue)
    logs: list[str] = []
    updates: list[dict] = []
    sleeps: list[float] = []
    task = WelfareTask(
        gw,
        WelfareProfile(auto_stipend=False, auto_online_gift=False, auto_festival_dice=True),
        notify=logs.append,
        clock_ms_fn=lambda: now_holder[0],
        sleep_fn=sleeps.append,
        roll_spacing_s=1.25,
        on_festival_update=updates.append,
    )

    assert task.run_step() == "welfare_updated"
    assert len(sleeps) == 3
    assert all(s == 1.25 for s in sleeps)
    assert len(logs) == 4
    assert "Đường tuyết" in logs[0] and "+2 Ấn" in logs[0] and "3/10 lượt" in logs[0]
    assert "Chuông bạc" in logs[1] and "+6 Ấn" in logs[1] and "2/10 lượt" in logs[1]
    assert "Quà thông" in logs[2] and "+Rương tài nguyên" in logs[2] and "1/10 lượt" in logs[2]
    assert "Qua Đỉnh sao!" in logs[3] and "+27 Ấn" in logs[3]
    assert "+Rương tài nguyên" in logs[3] and "+Rương DCoin" in logs[3] and "0/10 lượt" in logs[3]
    assert updates[-1]["seals"] == 47
    assert updates[-1]["rolls"] == 0

    # Before nextRoll + 2s -> zero HTTP standby
    gw.calls.clear()
    now_holder[0] = next_roll + 1_000
    assert task.run_step() == "welfare_standby"
    assert gw.calls == []

    # After nextRoll + 2s -> checks again and rolls the regenerated turn
    now_holder[0] = next_roll + 2_500
    gw.festival_data = {
        "phase": "active",
        "revision": 6,
        "day": 20261226,
        "seals": 47,
        "now": now_holder[0],
        "nextRoll": now_holder[0] + 3_600_000,
        "journey": {"steps": 180, "rolls": 1},
    }
    gw.roll_queue = [
        {
            "phase": "active",
            "revision": 7,
            "day": 20261226,
            "seals": 49,
            "now": now_holder[0],
            "nextRoll": now_holder[0] + 3_600_000,
            "journey": {"steps": 182, "rolls": 0},
            "receipt": {"n": 2, "target": 2, "k": 0, "award": 2, "hit": False},
        }
    ]
    assert task.run_step() == "welfare_updated"
    assert any(c[0] == "festival_action" for c in gw.calls)


def test_welfare_festival_dice_before_shop_closed_and_day_rollover():
    now_holder = [_ms(2026, 12, 23, 22, 0)]
    start_ms = now_holder[0] + 7_200_000
    gw = _FakeFestivalGateway(
        festival_data={
            "phase": "before",
            "revision": 1,
            "day": 20261223,
            "seals": 0,
            "now": now_holder[0],
            "start": start_ms,
            "journey": {"steps": 0, "rolls": 0},
        }
    )
    logs: list[str] = []
    task = WelfareTask(
        gw,
        WelfareProfile(auto_stipend=False, auto_online_gift=False, auto_festival_dice=True),
        notify=logs.append,
        clock_ms_fn=lambda: now_holder[0],
        roll_spacing_s=0.0,
    )

    assert task.run_step() == "welfare_ok"
    assert len(logs) == 1 and "chưa mở" in logs[0]

    # Before start -> standby, no HTTP
    gw.calls.clear()
    now_holder[0] += 3_600_000
    assert task.run_step() == "welfare_standby"
    assert gw.calls == []

    # Cross start -> checks again, switch to shop
    now_holder[0] = start_ms + 1_000
    gw.festival_data = {
        "phase": "shop",
        "revision": 2,
        "day": 20261224,
        "seals": 15,
        "now": now_holder[0],
        "journey": {"steps": 10, "rolls": 0},
    }
    assert task.run_step() == "welfare_ok"
    assert len(logs) == 2 and "đổi quà" in logs[1]

    # Within 6h same day -> standby
    gw.calls.clear()
    now_holder[0] += 1_800_000
    assert task.run_step() == "welfare_standby"
    assert gw.calls == []

    # Cross VN midnight -> rechecks once
    now_holder[0] = _ms(2026, 12, 25, 0, 5)
    gw.festival_data = {
        "phase": "closed",
        "revision": 3,
        "day": 20261225,
        "seals": 0,
        "now": now_holder[0],
        "journey": {"steps": 0, "rolls": 0},
    }
    assert task.run_step() == "welfare_ok"
    assert len(logs) == 3 and "không mở" in logs[2]


def test_welfare_festival_dice_retry_network_and_revision_mismatch():
    now_holder = [_ms(2026, 12, 26, 11, 0)]
    base_data = {
        "phase": "active",
        "revision": 10,
        "day": 20261226,
        "seals": 0,
        "now": now_holder[0],
        "nextRoll": now_holder[0] + 3_600_000,
        "journey": {"steps": 0, "rolls": 1},
    }
    # 1) Network timeout (status == 0) retries once with the SAME command UUID
    gw = _FakeFestivalGateway(
        festival_data=base_data,
        roll_queue=[
            {
                **base_data,
                "revision": 11,
                "seals": 2,
                "journey": {"steps": 2, "rolls": 0},
                "receipt": {"n": 2, "target": 2, "k": 0, "award": 2, "hit": False},
            }
        ],
    )
    gw.roll_excs = [GatewayError("timeout", status=0)]
    task = WelfareTask(
        gw,
        WelfareProfile(auto_stipend=False, auto_online_gift=False, auto_festival_dice=True),
        notify=lambda _: None,
        clock_ms_fn=lambda: now_holder[0],
        roll_spacing_s=0.0,
    )
    assert task.run_step() == "welfare_updated"
    assert len(gw.roll_commands) == 2
    assert gw.roll_commands[0] == gw.roll_commands[1]

    # 2) Revision mismatch (status 409) refreshes GET /api/festival and retries with new revision & command
    gw2 = _FakeFestivalGateway(
        festival_data={**base_data, "revision": 10, "journey": {"steps": 0, "rolls": 1}},
        roll_queue=[
            {
                **base_data,
                "revision": 13,
                "seals": 4,
                "journey": {"steps": 5, "rolls": 0},
                "receipt": {"n": 5, "target": 5, "k": 0, "award": 4, "hit": False},
            }
        ],
    )

    def _get_fest_bump(city_id=None):
        gw2.calls.append(("get_festival",))
        if any(c[0] == "festival_action" for c in gw2.calls):
            gw2.festival_data = {**base_data, "revision": 12, "journey": {"steps": 0, "rolls": 1}}
        return dict(gw2.festival_data)

    gw2.get_festival = _get_fest_bump
    gw2.roll_excs = [GatewayError("conflict", status=409)]
    task2 = WelfareTask(
        gw2,
        WelfareProfile(auto_stipend=False, auto_online_gift=False, auto_festival_dice=True),
        notify=lambda _: None,
        clock_ms_fn=lambda: now_holder[0],
        roll_spacing_s=0.0,
    )
    assert task2.run_step() == "welfare_updated"
    action_calls = [c for c in gw2.calls if c[0] == "festival_action"]
    assert len(action_calls) == 2
    assert action_calls[0][2] == 10
    assert action_calls[1][2] == 12
    assert action_calls[0][4] != action_calls[1][4]

    # 3) SessionExpiredError propagates
    gw3 = _FakeFestivalGateway(festival_data=base_data)
    gw3.roll_excs = [SessionExpiredError("expired", status=401)]
    task3 = WelfareTask(
        gw3,
        WelfareProfile(auto_stipend=False, auto_online_gift=False, auto_festival_dice=True),
        notify=lambda _: None,
        clock_ms_fn=lambda: now_holder[0],
        roll_spacing_s=0.0,
    )
    with pytest.raises(SessionExpiredError):
        task3.run_step()


def test_runtime_festival_journey_in_summary_and_state(tmp_path):
    events: list[tuple[str, str, dict]] = []
    mgr = runtime.WorkspaceManager(base_dir=tmp_path)
    sess = mgr.upsert_account("quilia", "S1")
    sess._event_cb = lambda k, et, pl: events.append((k, et, pl))
    sess.logged_in = True
    gw = _FakeFestivalGateway(
        state={
            "city": {"id": "c1", "title": "Thành Chính", "level": 1, "main": True, "buildings": []},
            "cities": [{"id": "c1", "title": "Thành Chính", "level": 1, "main": True}],
            "resources": {},
            "services": {"military": {}, "missions": {}},
        },
        festival_data={
            "phase": "active",
            "revision": 4,
            "day": 20261226,
            "seals": 88,
            "journey": {"steps": 10, "rolls": 7},
        },
    )
    sess.gateway = gw

    try:
        st = sess.summarize_state()
        assert st["festival_journey"]["phase"] == "active"
        assert st["festival_journey"]["seals"] == 88
        assert st["festival_journey"]["rolls"] == 7
        assert sess.to_summary()["festival_journey"]["tile"] == 10

        events.clear()
        updated = {**st["festival_journey"], "seals": 94, "rolls": 6}
        sess._set_festival_journey(updated, emit=True)
        assert sess.to_summary()["festival_journey"]["seals"] == 94
        assert any(et == "status_changed" and pl["festival_journey"]["seals"] == 94 for _, et, pl in events)
    finally:
        mgr.stop_all()


def test_cli_welfare_no_festival_dice_and_all_disabled(monkeypatch, tmp_path):
    gw = _FakeFestivalGateway(
        festival_data={
            "phase": "active",
            "revision": 1,
            "day": 20261226,
            "seals": 0,
            "journey": {"steps": 0, "rolls": 2},
        },
        state={"lord": {"stipend": {"available": True, "day": 3, "needsGoldRoom": 0, "reward": {"gold": 100}}}},
        pulse_resp={"gifts": {"day": 3, "total": 0, "onlineClaimed": []}},
    )
    monkeypatch.setattr(cli, "_authenticate", lambda _args, _cfg: (gw, "quilia", "S1"))
    monkeypatch.setattr(cli, "ProfileStore", lambda u, s: runtime.ProfileStore(u, s, base_dir=tmp_path))

    args = cli.build_parser().parse_args(["welfare", "--no-festival-dice", "--once"])
    assert args.func(args) == 0
    assert not any(c[0] == "festival_action" for c in gw.calls)
    assert ("claim_stipend", 3) in gw.calls

    args_off = cli.build_parser().parse_args(
        ["welfare", "--no-stipend", "--no-online-gift", "--no-festival-dice", "--once"]
    )
    with pytest.raises(ValueError, match="Hành trình Đèn Sao"):
        args_off.func(args_off)
