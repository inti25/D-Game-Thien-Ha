"""Tests for Welfare (Bổng lộc & Quà Online) gateway methods, profile, task, runtime sync, and CLI."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from dthienha import cli, runtime
from dthienha.catalog import LOG_CHANNEL_LABELS, ONLINE_GIFT_STEPS, TASK_LABELS
from dthienha.gateway import DThienHaGateway, GatewayError, SessionExpiredError
from dthienha.profile import Profile, WelfareProfile
from dthienha.tasks.welfare import WelfareTask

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

    # Legacy profile JSON without welfare defaults both checkboxes to True
    p_old = Profile.from_dict({"username": "u", "server_id": "S1"})
    assert p_old.welfare.auto_stipend is True
    assert p_old.welfare.auto_online_gift is True
    assert p_old.welfare.enabled is True

    # Roundtrip with disabled flags
    p_old.welfare = WelfareProfile(auto_stipend=False, auto_online_gift=True, interval_seconds=20.0)
    raw = json.loads(json.dumps(p_old.to_dict()))
    p_loaded = Profile.from_dict(raw)
    assert p_loaded.welfare.auto_stipend is False
    assert p_loaded.welfare.auto_online_gift is True
    assert p_loaded.welfare.interval_seconds == 20.0
    assert p_loaded.welfare.enabled is True

    p_off = WelfareProfile(auto_stipend=False, auto_online_gift=False)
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
        sess.save_profile(prof)
        assert not sess.engine.is_running("welfare")

        # Turn one on -> starts automatically
        prof.welfare.auto_online_gift = True
        sess.save_profile(prof)
        assert sess.engine.is_running("welfare")

        # Uncheck both -> stops automatically
        prof.welfare.auto_stipend = False
        prof.welfare.auto_online_gift = False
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
