"""Tests for dthienha.gateway (including Delta v2 state reconstruction)."""

import pytest

from dthienha.gateway import DThienHaGateway, SessionExpiredError


class _FakeResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.headers = {}

    def get(self, url, headers=None, timeout=None):
        self.calls.append(("GET", url, None, headers))
        return self.responses.pop(0)

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("POST", url, json, headers))
        return self.responses.pop(0)


def _h(ch: str) -> str:
    return ch * 32


def test_delta_v2_initial_and_incremental_sync():
    part0 = {"user": {"id": "acc1"}}
    part1 = {"id": "c1", "title": "Vân Giang", "level": 1}
    part2 = {"technology": {"logging": 1}, "learned": {"logging": 1}, "research": [], "researchSlots": 1}
    part3 = {"armies": []}
    part4 = {"camps": {}}
    part5 = {}
    part6 = {}
    part7 = []
    part8 = {"funds": {"coin": 50}, "stipend": {"asOf": 1}}
    part9 = {"world": {"clock": {"now": 1000}}, "now": {"resources": {"gold": 500}}}

    initial_delta = {
        "delta": 2,
        "account": "acc1",
        "site": "c1",
        "clock": 2000,
        "asOf": 20,
        "changes": {
            "0": [_h("0"), part0],
            "1": [_h("1"), part1],
            "2": [_h("2"), part2],
            "3": [_h("3"), part3],
            "4": [_h("4"), part4],
            "5": [_h("5"), part5],
            "6": [_h("6"), part6],
            "7": [_h("7"), part7],
            "8": [_h("8"), part8],
            "9": [_h("9"), part9],
        },
    }
    second_delta = {
        "delta": 2,
        "account": "acc1",
        "site": "c1",
        "clock": 3000,
        "asOf": 30,
        "changes": {
            "8": [_h("a"), {"funds": {"coin": 75}, "stipend": {"asOf": 2}}],
        },
    }

    sess = _FakeSession([_FakeResp(200, initial_delta), _FakeResp(200, second_delta)])
    gw = DThienHaGateway(sess, "acc1")

    s1 = gw.get_state()
    assert sess.calls[0][3]["X-DTH-Sync"] == "v2:start"
    assert s1["city"]["title"] == "Vân Giang"
    assert s1["world"]["clock"]["now"] == 2000
    assert s1["lord"]["stipend"]["asOf"] == 20
    assert s1["lord"]["funds"]["coin"] == 50

    s2 = gw.get_state()
    assert sess.calls[1][3]["X-DTH-Sync"].startswith("v2:")
    assert sess.calls[1][3]["X-DTH-Coin"] == "50"
    assert s2["city"]["title"] == "Vân Giang"
    assert s2["world"]["clock"]["now"] == 3000
    assert s2["lord"]["funds"]["coin"] == 75
    assert s2["lord"]["stipend"]["asOf"] == 30


def test_delta_v2_resyncs_on_mismatch():
    broken = {"delta": 2, "account": "acc1", "site": "c1", "clock": 1, "asOf": 1, "changes": {}}
    full = {"user": {"id": "acc1"}, "city": {"id": "c1", "title": "Full"}, "lord": {"funds": {"coin": 12}}}
    sess = _FakeSession([_FakeResp(200, broken), _FakeResp(200, full)])
    gw = DThienHaGateway(sess, "acc1")

    st = gw.get_state()
    assert st["city"]["title"] == "Full"
    assert len(sess.calls) == 2


def test_construction_core_vs_quarter_payloads():
    sess = _FakeSession([_FakeResp(200, {"ok": True}), _FakeResp(200, {"ok": True})])
    gw = DThienHaGateway(sess, "acc1")

    gw.construction("upgrade", "court", 1, city_id="c1")
    core_body = sess.calls[0][2]
    assert core_body["action"] == "upgrade"
    assert core_body["type"] == "court"
    assert core_body["copy"] == 1
    assert "instance" not in core_body
    assert core_body["command"]

    gw.construction("upgrade", "homes", 101, city_id="c1", instance="inst-1", version=3)
    q_body = sess.calls[1][2]
    assert q_body["copy"] == 101
    assert q_body["cityId"] == "c1"
    assert q_body["instance"] == "inst-1"
    assert q_body["version"] == 3


def test_session_replaced_raises_session_expired():
    sess = _FakeSession([_FakeResp(401, {"code": "SESSION_REPLACED", "error": "Replaced"})])
    gw = DThienHaGateway(sess, "acc1")
    with pytest.raises(SessionExpiredError) as exc_info:
        gw.get_state()
    assert exc_info.value.code == "SESSION_REPLACED"


def test_list_cities_marks_main_and_colonies_explicitly():
    state = {
        "colonies": {
            "main": {"id": "c-main", "title": "Châu", "level": 3},
            "cities": [{"id": "c-sub", "title": "Đồn", "level": 2}],
        }
    }
    cities = DThienHaGateway.list_cities(state)
    assert len(cities) == 2
    assert cities[0]["id"] == "c-main" and cities[0]["main"] is True
    assert cities[1]["id"] == "c-sub" and cities[1]["main"] is False
    # Source dicts remain unmodified
    assert "main" not in state["colonies"]["main"]
    assert "main" not in state["colonies"]["cities"][0]


def test_get_festival_calls_festival_endpoint():
    payload = {
        "phase": "active",
        "hunt": {"daily": 2, "cap": 6, "hours": [4, 6]},
        "counters": [{"left": 4, "held": 0}, {"left": 2, "held": 1}],
    }
    sess = _FakeSession([_FakeResp(200, payload)])
    gw = DThienHaGateway(sess, "acc1")
    res = gw.get_festival()
    assert res == payload
    assert sess.calls[0][0] == "GET"
    assert sess.calls[0][1].endswith("/api/festival")

