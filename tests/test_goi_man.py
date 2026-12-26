"""Unit tests cho Gọi Man (GoiManTask, DestTileRotator, API, Profile, Tài khoản Gọi hộ)
và chốt thứ tự chuẩn bị quân: San đều quân > Bù lính > Luyện sĩ khí.
"""

from typing import Any, Optional
import random
from unittest.mock import patch

import pytest

from dthienha.battle import BattleTacticsConfig
from dthienha.catalog import (
    DEFAULT_GOI_MAN_NEAR_RADIUS,
    MAN_TOKENS,
    MAX_GOI_MAN_NEAR_RADIUS,
    MAX_GOI_MAN_QUOTE_CANDIDATES,
    MIN_GOI_MAN_NEAR_RADIUS,
    man_token_for_camp,
    read_man_token_stock,
)
from dthienha.gateway import DThienHaGateway, GatewayError, SessionExpiredError
from dthienha.profile import (
    BinhManBaseConfig,
    BinhManProfile,
    GoiManBaseConfig,
    GoiManProfile,
    Profile,
    merge_goi_man_bases,
)
from dthienha.tasks.binh_man import BinhManTask, ManMapScanner, ManPeer, PullableSiteStats, TargetLockRegistry
from dthienha.tasks.goi_man import DestTileRotator, GoiManTask, scan_goi_man_sites_for_base
from dthienha.tasks.thao_phat import ThaoPhatTask


def _make_state(
    *,
    city_id: str = "c1",
    x: int = 100,
    y: int = 100,
    armies: Optional[list[dict[str, Any]]] = None,
    bag_stock: Optional[dict[str, int]] = None,
    outposts: Optional[list[dict[str, Any]]] = None,
    garrisons: Optional[list[dict[str, Any]]] = None,
    officers: Optional[list[dict[str, Any]]] = None,
    jobs: Optional[list[dict[str, Any]]] = None,
    runs: Optional[list[dict[str, Any]]] = None,
    now_ms: int = 1_000_000,
) -> dict[str, Any]:
    return {
        "world": {"clock": {"now": now_ms}},
        "city": {
            "id": city_id,
            "title": "Thành Chính",
            "x": x,
            "y": y,
            "buildings": [{"type": "barracks", "copy": 1, "level": 10}],
        },
        "colonies": {
            "main": {"id": city_id, "title": "Thành Chính", "x": x, "y": y},
            "cities": [],
        },
        "resources": {"grain": 100_000, "gold": 100_000},
        "officers": officers or [],
        "outposts": {"items": outposts or [], "tech": 5},
        "garrisons": garrisons or [],
        "services": {
            "bagStock": bag_stock if bag_stock is not None else {},
            "military": {
                "armies": armies if armies is not None else [],
                "jobs": jobs or [],
                "recruits": [],
            },
            "missions": {
                "campaigns": {"grass-bandits": {"cleared": 5}},
                "runs": runs or [],
                "manCollection": [],
            },
            "technology": {"leadership": 0, "encampment": 5},
        },
    }


def _make_army(
    aid: str = "a1",
    *,
    morale: int = 80,
    units: int = 1000,
    status: str = "idle",
    wounded: bool = False,
    officer: str = "o1",
    title: str = "Quan Vũ",
) -> dict[str, Any]:
    return {
        "id": aid,
        "officer": officer,
        "officerTitle": title,
        "morale": morale,
        "units": units,
        "people": units,
        "capacity": 2000,
        "status": status,
        "stationed": True,
        "wounded": wounded,
        "groups": [{"family": "infantry", "count": units, "speed": 60}],
    }


class FakeGateway:
    def __init__(
        self,
        state: dict[str, Any],
        *,
        overview: Optional[dict[str, Any]] = None,
        sectors: Optional[dict[tuple[int, int], dict[str, Any]]] = None,
        quote_fn=None,
        move_fn=None,
        festival: Optional[dict[str, Any]] = None,
    ):
        self.state = state
        self.overview = overview or {"patrols": [], "settlements": []}
        self.sectors = sectors or {}
        self.quote_fn = quote_fn
        self.move_fn = move_fn
        self.festival = festival or {"phase": "active", "hunt": {"cap": 5}, "counters": [{"left": 5}, {"left": 5}]}
        self.calls: list[tuple[str, Any]] = []
        self.district_calls: list[tuple[str, str, str, Optional[str]]] = []
        self.quote_calls: list[tuple[str, int, int]] = []
        self.move_calls: list[tuple[str, int, int]] = []
        self.dispatch_calls: list[tuple[str, str, Optional[str]]] = []
        self.outpost_calls: list[tuple[str, str, dict[str, Any]]] = []

    def get_state(self, city_id: Optional[str] = None, **_kw: Any) -> dict[str, Any]:
        return self.state

    def get_map_overview(self, *, city_id: Optional[str] = None) -> dict[str, Any]:
        return self.overview

    def get_map_sector(self, cx: int, cy: int, *, city_id: Optional[str] = None) -> dict[str, Any]:
        return self.sectors.get((cx, cy), {"settlements": []})

    def get_festival(self, *, city_id: Optional[str] = None) -> dict[str, Any]:
        return self.festival

    def quote_man_camp_move(self, site_id: str, x: int, y: int, *, city_id: Optional[str] = None) -> dict[str, Any]:
        self.quote_calls.append((site_id, x, y))
        self.calls.append(("quote", (site_id, x, y)))
        if self.quote_fn is not None:
            return self.quote_fn(site_id, x, y)
        return {"quote": {"allowed": True, "available": 3, "x": x, "y": y}}

    def move_man_camp(
        self,
        site_id: str,
        x: int,
        y: int,
        *,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        self.move_calls.append((site_id, x, y))
        self.calls.append(("move", (site_id, x, y)))
        if self.move_fn is not None:
            return self.move_fn(site_id, x, y)
        return {"site": {"id": f"moved-{site_id}", "x": x, "y": y, "camp": "uy-quoc", "level": 1, "title": "Uy Quốc"}}

    def district_action(
        self,
        action: str,
        target: str = "",
        option: str = "",
        *,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        self.district_calls.append((action, target, option, city_id))
        self.calls.append((f"district:{action}", (target, option)))
        return {"ok": True, "command": f"cmd-{len(self.district_calls)}"}

    def dispatch_outpost_army(self, city_id: str, army_id: str, destination: Optional[str] = None, **_kw: Any) -> dict[str, Any]:
        self.dispatch_calls.append((city_id, army_id, destination))
        return {"ok": True}

    def outpost_order(self, action: str, camp_id: str, *, payload: Optional[dict[str, Any]] = None, **_kw: Any) -> dict[str, Any]:
        self.outpost_calls.append((action, camp_id, payload or {}))
        return {"ok": True}

    def heal_officer(self, officer_id: str, *, mode: str = "normal", city_id: Optional[str] = None) -> dict[str, Any]:
        return self.district_action("officer-heal", target=officer_id, option=mode, city_id=city_id)


# ---------------------------------------------------------------------------
# Catalog & Profile & Gateway
# ---------------------------------------------------------------------------
def test_man_token_catalog_and_stock() -> None:
    assert man_token_for_camp("uy-quoc") == MAN_TOKENS["basic"]
    assert man_token_for_camp("o-hoan") == MAN_TOKENS["basic"]
    assert man_token_for_camp("son-viet") == MAN_TOKENS["medium"]
    assert man_token_for_camp("khuong-de") == MAN_TOKENS["medium"]
    assert man_token_for_camp("nam-man") == MAN_TOKENS["advanced"]
    assert man_token_for_camp("hung-no") == MAN_TOKENS["advanced"]
    assert man_token_for_camp("unknown") is None

    st = _make_state(bag_stock={"man-token:basic": 4, "man-token:medium": 0, "man-token:advanced": 2})
    assert read_man_token_stock(st) == {"basic": 4, "medium": 0, "advanced": 2}
    assert read_man_token_stock({}) == {"basic": 0, "medium": 0, "advanced": 0}


def test_gateway_man_camp_move_endpoints() -> None:
    gw = DThienHaGateway(session=object(), account_id="u1")
    recorded: list[tuple[str, Any, Optional[str]]] = []

    def fake_req(path: str, payload: Optional[dict[str, Any]] = None, *, city_id: Optional[str] = None, **_kw: Any):
        recorded.append((path, payload, city_id))
        return {"ok": True}

    gw._request = fake_req  # type: ignore[method-assign]
    gw.quote_man_camp_move("man:1", 101, 102, city_id="c1")
    gw.move_man_camp("man:1", 101, 102, city_id="c1", command="cmd-123")
    assert recorded[0] == ("map/man-camps/move?site=man%3A1&x=101&y=102", None, "c1")
    assert recorded[1] == ("map/man-camps/move", {"site": "man:1", "x": 101, "y": 102, "command": "cmd-123"}, "c1")


def test_goi_man_profile_roundtrip_and_merge() -> None:
    cfg = GoiManBaseConfig(base_id="c1", near_radius=99, man_types=["uy-quoc", "bad", "uy-quoc"])
    assert cfg.near_radius == MAX_GOI_MAN_NEAR_RADIUS
    assert cfg.man_types == ["uy-quoc"]
    cfg_low = GoiManBaseConfig(base_id="c1", near_radius=0)
    assert cfg_low.near_radius == MIN_GOI_MAN_NEAR_RADIUS

    prof = Profile(
        username="u1",
        server_id="S1",
        goi_man=GoiManProfile(
            auto_claim_emblems=False,
            caller_enabled=True,
            caller_account_key="helper @ S1",
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, near_radius=DEFAULT_GOI_MAN_NEAR_RADIUS)},
        ),
    )
    loaded = Profile.from_dict(prof.to_dict())
    assert loaded.goi_man.caller_enabled is True
    assert loaded.goi_man.caller_account_key == "helper @ S1"
    assert loaded.goi_man.auto_claim_emblems is False
    assert loaded.goi_man.bases["c1"].enabled is True
    assert loaded.goi_man.bases["c1"].near_radius == DEFAULT_GOI_MAN_NEAR_RADIUS

    merged = merge_goi_man_bases(
        loaded.goi_man.bases,
        [{"id": "c1", "title": "Thành Chính"}],
        [{"id": "op1", "title": "Trại 1"}],
    )
    assert merged["c1"].enabled is True
    assert merged["op1"].base_kind == "outpost"
    assert merged["op1"].enabled is False


# ---------------------------------------------------------------------------
# DestTileRotator & ManMapScanner.find_pullable_site
# ---------------------------------------------------------------------------
def test_dest_tile_rotator_ring1_no_repeat_then_cycle() -> None:
    rot = DestTileRotator(rng=random.Random(42))
    origin = (100, 100)
    tiles = DestTileRotator.build_near_candidates(origin, 2, occupied_coords={(101, 100)})
    assert (101, 100) not in tiles
    assert (100, 100) not in tiles

    seen_first_cycle: list[tuple[int, int]] = []
    for _ in range(7):  # ring 1 có 8 ô trừ 1 ô bị chiếm = 7 ô
        ordered, primary = rot.order_candidates("c1", origin, tiles)
        assert len(primary) == 7
        pick = ordered[0]
        assert pick not in seen_first_cycle
        seen_first_cycle.append(pick)
        rot.mark_used("c1", origin, pick, cycle_pool=primary)

    # Sau khi hết 7 ô vòng 1, chu kỳ mới không lặp ngay ô cuối cùng
    ordered_next, _ = rot.order_candidates("c1", origin, tiles)
    assert ordered_next[0] != seen_first_cycle[-1]


def test_find_pullable_site_prefers_outside_binh_man_peers_and_skips_fighting() -> None:
    overview = {
        "patrols": [
            [105, 100, 1],  # inside peer radius, closer
            [150, 100, 1],  # outside peer radius, fighting
            [200, 100, 1],  # outside peer radius, idle
        ]
    }
    sectors = {
        (105 // 32, 100 // 32): {"settlements": [{"id": "s_in", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 105, "y": 100, "fighting": False}]},
        (150 // 32, 100 // 32): {"settlements": [{"id": "s_fight", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 150, "y": 100, "fighting": True}]},
        (200 // 32, 100 // 32): {"settlements": [{"id": "s_out", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 200, "y": 100, "fighting": False}]},
    }
    gw = FakeGateway(_make_state(), overview=overview, sectors=sectors)
    scanner = ManMapScanner(gw)
    peers = [ManPeer(base_id="c1", x=100, y=100, radius=20.0, man_types=frozenset({"uy-quoc"}))]
    site = scanner.find_pullable_site(100, 100, "uy-quoc", owner_base_id="goiman:c1", exclude_peers=peers)
    assert site is not None
    assert site.site_id == "s_out"


# ---------------------------------------------------------------------------
# Strict army prep order: San đều quân -> Bù lính -> Luyện sĩ khí
# ---------------------------------------------------------------------------
def test_thao_phat_army_prep_order_balance_refill_train() -> None:
    order: list[str] = []
    state = _make_state(armies=[_make_army("a1", morale=40, units=500), _make_army("a2", morale=40, units=900)])
    gw = FakeGateway(state)
    task = ThaoPhatTask(
        gw,
        "c1",
        army_ids=["a1", "a2"],
        auto_balance=True,
        auto_refill=True,
        auto_train_morale=True,
        min_morale=80,
        notify=lambda _m: None,
    )
    with (
        patch("dthienha.tasks.thao_phat.balance_selected_squads", side_effect=lambda *_a, **_kw: order.append("balance") or {"transfers": [], "waiting_training_dues": []}),
        patch("dthienha.tasks.thao_phat.refill_selected_squads", side_effect=lambda *_a, **_kw: order.append("refill") or {"refilled": False, "recruited": False, "complete": True, "unmet_reasons": [], "waiting_training_dues": []}),
        patch.object(task, "_check_and_train_morale", side_effect=lambda *_a, **_kw: order.append("train") or "waiting_morale"),
    ):
        res = task.run_step()
    assert res == "waiting_morale"
    assert order == ["balance", "refill", "train"]


def test_binh_man_city_and_outpost_prep_order_balance_refill_train() -> None:
    order_city: list[str] = []
    state_city = _make_state(armies=[_make_army("a1", morale=40, units=500), _make_army("a2", morale=40, units=900)])
    gw_city = FakeGateway(state_city)
    bm_city = BinhManTask(
        gw_city,
        BinhManProfile(
            bases={
                "c1": BinhManBaseConfig(
                    base_id="c1",
                    base_kind="city",
                    enabled=True,
                    army_ids=["a1", "a2"],
                    auto_balance=True,
                    auto_refill=True,
                    auto_train_morale=True,
                    min_morale=80,
                )
            }
        ),
        BattleTacticsConfig(),
        notify=lambda _m: None,
    )
    with (
        patch("dthienha.tasks.binh_man.balance_selected_squads", side_effect=lambda *_a, **_kw: order_city.append("balance") or {"transfers": [], "waiting_training_dues": []}),
        patch("dthienha.tasks.binh_man.refill_selected_squads", side_effect=lambda *_a, **_kw: order_city.append("refill") or {"refilled": False, "recruited": False, "complete": True, "unmet_reasons": [], "waiting_training_dues": []}),
        patch.object(bm_city, "_train_morale_in_city", side_effect=lambda *_a, **_kw: order_city.append("train") or False),
    ):
        bm_city.run_step()
    assert order_city == ["balance", "refill", "train"]

    # Outpost: đội ở Thành quản quân phải san đều -> bù lính trước khi điều ra trại
    order_op: list[str] = []
    state_op = _make_state(
        armies=[_make_army("a1", morale=80, units=500), _make_army("a2", morale=80, units=900)],
        outposts=[{"id": "op1", "title": "Trại 1", "x": 120, "y": 120, "ready": True}],
        garrisons=[],
    )
    gw_op = FakeGateway(state_op)
    bm_op = BinhManTask(
        gw_op,
        BinhManProfile(
            bases={
                "op1": BinhManBaseConfig(
                    base_id="op1",
                    base_kind="outpost",
                    from_city_id="c1",
                    enabled=True,
                    army_ids=["a1", "a2"],
                    auto_balance=True,
                    auto_refill=True,
                    auto_train_morale=True,
                    min_morale=80,
                )
            }
        ),
        BattleTacticsConfig(),
        notify=lambda _m: None,
    )
    with (
        patch("dthienha.tasks.binh_man.balance_selected_squads", side_effect=lambda *_a, **_kw: order_op.append("balance") or {"transfers": [], "waiting_training_dues": []}),
        patch("dthienha.tasks.binh_man.refill_selected_squads", side_effect=lambda *_a, **_kw: order_op.append("refill") or {"refilled": False, "recruited": False, "complete": True, "unmet_reasons": [], "waiting_training_dues": []}),
    ):
        bm_op.run_step()
    assert order_op == ["balance", "refill"]


def test_goi_man_city_and_outpost_prep_order_balance_refill_train() -> None:
    order_city: list[str] = []
    state_city = _make_state(
        armies=[_make_army("a1", morale=40, units=500), _make_army("a2", morale=40, units=900)],
        bag_stock={"man-token:basic": 5},
    )
    gw_city = FakeGateway(state_city)
    gm_city = GoiManTask(
        gw_city,
        GoiManProfile(
            bases={
                "c1": GoiManBaseConfig(
                    base_id="c1",
                    base_kind="city",
                    enabled=True,
                    army_ids=["a1", "a2"],
                    auto_balance=True,
                    auto_refill=True,
                    auto_train_morale=True,
                    min_morale=80,
                )
            }
        ),
        BattleTacticsConfig(),
        notify=lambda _m: None,
    )
    with (
        patch("dthienha.tasks.binh_man.balance_selected_squads", side_effect=lambda *_a, **_kw: order_city.append("balance") or {"transfers": [], "waiting_training_dues": []}),
        patch("dthienha.tasks.binh_man.refill_selected_squads", side_effect=lambda *_a, **_kw: order_city.append("refill") or {"refilled": False, "recruited": False, "complete": True, "unmet_reasons": [], "waiting_training_dues": []}),
        patch.object(gm_city, "_train_morale_in_city", side_effect=lambda *_a, **_kw: order_city.append("train") or False),
    ):
        res = gm_city.run_step()
    assert res == "waiting_morale"
    assert order_city == ["balance", "refill", "train"]
    assert gw_city.move_calls == []  # chưa sẵn sàng -> tuyệt đối không tốn lệnh!

    # Outpost: đội ở Thành quản quân phải san đều -> bù lính trước khi điều ra trại
    order_op: list[str] = []
    state_op = _make_state(
        armies=[_make_army("a1", morale=80, units=500), _make_army("a2", morale=80, units=900)],
        outposts=[{"id": "op1", "title": "Trại 1", "x": 120, "y": 120, "ready": True}],
        garrisons=[],
    )
    gw_op = FakeGateway(state_op)
    gm_op = GoiManTask(
        gw_op,
        GoiManProfile(
            bases={
                "op1": GoiManBaseConfig(
                    base_id="op1",
                    base_kind="outpost",
                    from_city_id="c1",
                    enabled=True,
                    army_ids=["a1", "a2"],
                    auto_balance=True,
                    auto_refill=True,
                    auto_train_morale=True,
                    min_morale=80,
                )
            }
        ),
        BattleTacticsConfig(),
        notify=lambda _m: None,
    )
    with (
        patch("dthienha.tasks.binh_man.balance_selected_squads", side_effect=lambda *_a, **_kw: order_op.append("balance") or {"transfers": [], "waiting_training_dues": []}),
        patch("dthienha.tasks.binh_man.refill_selected_squads", side_effect=lambda *_a, **_kw: order_op.append("refill") or {"refilled": False, "recruited": False, "complete": True, "unmet_reasons": [], "waiting_training_dues": []}),
    ):
        gm_op.run_step()
    assert order_op == ["balance", "refill"]


# ---------------------------------------------------------------------------
# GoiManTask behaviors
# ---------------------------------------------------------------------------
def test_goi_man_attacks_existing_near_site_without_consuming_token() -> None:
    state = _make_state(armies=[_make_army("a1", morale=90)], bag_stock={"man-token:basic": 3})
    overview = {"patrols": [[103, 100, 1]]}
    sectors = {
        (103 // 32, 100 // 32): {"settlements": [{"id": "s_near", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 103, "y": 100, "fighting": False}]}
    }
    gw = FakeGateway(state, overview=overview, sectors=sectors)
    task = GoiManTask(
        gw,
        GoiManProfile(bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, near_radius=6, army_ids=["a1"])}),
        BattleTacticsConfig(),
        notify=lambda _m: None,
    )
    assert task.run_step() == "launched"
    assert gw.move_calls == []
    assert gw.quote_calls == []
    assert len(gw.district_calls) == 1
    assert gw.district_calls[0][0] == "launch-campaign"


def test_goi_man_pulls_and_launches_updates_lock_and_respects_quote_cap() -> None:
    state = _make_state(armies=[_make_army("a1", morale=90)], bag_stock={"man-token:basic": 2})
    overview = {"patrols": [[200, 200, 1]]}
    sectors = {
        (200 // 32, 200 // 32): {"settlements": [{"id": "s_far", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 200, "y": 200, "fighting": False}]}
    }
    gw = FakeGateway(state, overview=overview, sectors=sectors)
    locks = TargetLockRegistry()
    task = GoiManTask(
        gw,
        GoiManProfile(bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, near_radius=6, army_ids=["a1"])}),
        BattleTacticsConfig(),
        locks=locks,
        notify=lambda _m: None,
    )
    res = task.run_step()
    assert res == "called_and_launched"
    assert len(gw.move_calls) == 1
    assert not locks.is_locked_by_other("s_far", "binhman_other")  # old ID released
    assert locks.is_locked_by_other("moved-s_far", "binhman_other")  # moved ID claimed under goiman:c1

    # Cap at MAX_GOI_MAN_QUOTE_CANDIDATES when quotes keep denying
    gw_deny = FakeGateway(
        state,
        overview=overview,
        sectors=sectors,
        quote_fn=lambda _sid, x, y: {"quote": {"allowed": False, "available": 2, "reason": "Ô bị chiếm"}},
    )
    task_deny = GoiManTask(
        gw_deny,
        GoiManProfile(bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, near_radius=6, army_ids=["a1"])}),
        BattleTacticsConfig(),
        notify=lambda _m: None,
    )
    assert task_deny.run_step() == "no_empty_tile"
    assert len(gw_deny.quote_calls) == MAX_GOI_MAN_QUOTE_CANDIDATES
    assert gw_deny.move_calls == []


def test_goi_man_round_robin_skips_empty_tier_and_stops_when_all_empty() -> None:
    state = _make_state(
        armies=[_make_army("a1", morale=90)],
        bag_stock={"man-token:basic": 2, "man-token:medium": 0, "man-token:advanced": 0},
    )
    overview = {"patrols": [[200, 200, 4], [220, 220, 1]]}
    sectors = {
        (200 // 32, 200 // 32): {"settlements": [{"id": "s_sv", "kind": "man", "camp": "son-viet", "level": 4, "x": 200, "y": 200, "fighting": False}]},
        (220 // 32, 220 // 32): {"settlements": [{"id": "s_uq", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 220, "y": 220, "fighting": False}]},
    }
    gw = FakeGateway(state, overview=overview, sectors=sectors)
    task = GoiManTask(
        gw,
        GoiManProfile(
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, man_types=["son-viet", "uy-quoc"], army_ids=["a1"])}
        ),
        BattleTacticsConfig(),
        notify=lambda _m: None,
    )
    assert task.run_step() == "called_and_launched"
    assert gw.move_calls[0][0] == "s_uq"

    # Khi mọi bậc đều hết lệnh -> out_of_tokens và log đúng 1 lần
    state_empty = _make_state(armies=[_make_army("a1", morale=90)], bag_stock={})
    logs: list[str] = []
    gw_empty = FakeGateway(state_empty, overview=overview, sectors=sectors)
    task_empty = GoiManTask(
        gw_empty,
        GoiManProfile(bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, man_types=["uy-quoc"], army_ids=["a1"])}),
        BattleTacticsConfig(),
        notify=logs.append,
    )
    assert task_empty.run_step() == "out_of_tokens"
    assert task_empty.run_step() == "out_of_tokens"
    assert sum("hết Man tộc lệnh" in m for m in logs) == 1


def test_goi_man_festival_reject_falls_back_safely() -> None:
    state = _make_state(armies=[_make_army("a1", morale=90)], bag_stock={"man-token:basic": 3})
    overview = {"patrols": [[200, 200, 8], [220, 220, 1]]}
    sectors = {
        (200 // 32, 200 // 32): {"settlements": [{"id": "s_snow", "kind": "man", "camp": "vd27-snow", "level": 8, "x": 200, "y": 200, "fighting": False}]},
        (220 // 32, 220 // 32): {"settlements": [{"id": "s_uq", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 220, "y": 220, "fighting": False}]},
    }

    def quote_fn(sid: str, x: int, y: int) -> dict[str, Any]:
        if sid == "s_snow":
            return {"quote": {"allowed": False, "available": 3, "reason": "Không thể dịch chuyển Quân hội sự kiện."}}
        return {"quote": {"allowed": True, "available": 3, "x": x, "y": y}}

    gw = FakeGateway(state, overview=overview, sectors=sectors, quote_fn=quote_fn)
    task = GoiManTask(
        gw,
        GoiManProfile(
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, man_types=["vd27-snow", "uy-quoc"], army_ids=["a1"])}
        ),
        BattleTacticsConfig(),
        notify=lambda _m: None,
    )
    assert task.run_step() == "called_and_launched"
    assert gw.move_calls[0][0] == "s_uq"


def test_goi_man_helper_caller_no_fallback_on_empty_or_expired() -> None:
    main_state = _make_state(armies=[_make_army("a1", morale=90)], bag_stock={"man-token:basic": 99})
    overview = {"patrols": [[200, 200, 1]]}
    sectors = {
        (200 // 32, 200 // 32): {"settlements": [{"id": "s_far", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 200, "y": 200, "fighting": False}]}
    }
    main_gw = FakeGateway(main_state, overview=overview, sectors=sectors)
    helper_empty_gw = FakeGateway(_make_state(bag_stock={"man-token:basic": 0}))

    task_empty = GoiManTask(
        main_gw,
        GoiManProfile(
            caller_enabled=True,
            caller_account_key="helper @ S1",
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, army_ids=["a1"])},
        ),
        BattleTacticsConfig(),
        caller_resolver=lambda _k: (helper_empty_gw, "helper @ S1", ""),
        notify=lambda _m: None,
    )
    assert task_empty.run_step() == "caller_out_of_tokens"
    assert main_gw.move_calls == []
    assert helper_empty_gw.move_calls == []

    # Helper session expired during get_state -> stop without propagating main SessionExpiredError or fallback
    class ExpiredHelperGw(FakeGateway):
        def get_state(self, city_id: Optional[str] = None, **_kw: Any) -> dict[str, Any]:
            raise SessionExpiredError("expired", status=401)

    task_exp = GoiManTask(
        main_gw,
        GoiManProfile(
            caller_enabled=True,
            caller_account_key="helper @ S1",
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, army_ids=["a1"])},
        ),
        BattleTacticsConfig(),
        caller_resolver=lambda _k: (ExpiredHelperGw(_make_state()), "helper @ S1", ""),
        notify=lambda _m: None,
    )
    assert task_exp.run_step() == "caller_session_expired"
    assert main_gw.move_calls == []


def test_lock_registry_reset_isolation_and_scan_summary() -> None:
    locks = TargetLockRegistry()
    assert locks.claim("s_bm", "c1") is True
    assert locks.claim("s_gm", "goiman:c1") is True

    bm = BinhManTask(FakeGateway(_make_state()), BinhManProfile(), BattleTacticsConfig(), locks=locks, notify=lambda _m: None)
    bm.reset()
    assert locks.is_locked_by_other("s_bm", "other") is False
    assert locks.is_locked_by_other("s_gm", "other") is True

    assert locks.claim("s_bm", "c1") is True
    gm = GoiManTask(FakeGateway(_make_state()), GoiManProfile(), BattleTacticsConfig(), locks=locks, notify=lambda _m: None)
    gm.reset()
    assert locks.is_locked_by_other("s_gm", "other") is False
    assert locks.is_locked_by_other("s_bm", "other") is True

    state = _make_state(armies=[_make_army("a1", morale=90)], bag_stock={"man-token:basic": 7})
    overview = {"patrols": [[102, 100, 1], [200, 200, 1], [210, 210, 4]]}
    sectors = {
        (102 // 32, 100 // 32): {"settlements": [{"id": "s1", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 102, "y": 100, "fighting": False}]}
    }
    res = scan_goi_man_sites_for_base(
        FakeGateway(state, overview=overview, sectors=sectors),
        "c1",
        "city",
        "c1",
        6,
        ["uy-quoc", "son-viet"],
        state=state,
        army_ids=["a1"],
    )
    assert len(res["sites"]) == 1
    assert res["map_counts"] == {"uy-quoc": 2, "son-viet": 1}
    assert res["token_stock"]["basic"] == 7


def test_goi_man_mixed_tier_exhaustion_does_not_falsely_report_out_of_tokens() -> None:
    state = _make_state(
        armies=[_make_army("a1", morale=90)],
        bag_stock={"man-token:medium": 1, "man-token:basic": 2},
    )
    overview = {"patrols": [[200, 200, 4]]}  # chỉ có sơn việt, không có uy quốc
    sectors = {
        (200 // 32, 200 // 32): {"settlements": [{"id": "s_sv", "kind": "man", "camp": "son-viet", "level": 4, "x": 200, "y": 200, "fighting": False}]}
    }
    gw = FakeGateway(
        state,
        overview=overview,
        sectors=sectors,
        quote_fn=lambda _sid, _x, _y: {"quote": {"allowed": False, "available": 0, "reason": "Hết lệnh"}},
    )
    logs: list[str] = []
    task = GoiManTask(
        gw,
        GoiManProfile(
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, man_types=["son-viet", "uy-quoc"], army_ids=["a1"])}
        ),
        BattleTacticsConfig(),
        notify=logs.append,
    )
    res = task.run_step()
    assert res != "out_of_tokens"
    assert not any("hết Man tộc lệnh cho toàn bộ" in m for m in logs)


def test_goi_man_city_army_threshold_blocks_token_spend() -> None:
    state = _make_state(
        armies=[_make_army("a1", morale=90, units=200)],  # capacity=2000 -> 10% < 50%
        bag_stock={"man-token:basic": 5},
    )
    overview = {"patrols": [[200, 200, 1]]}
    sectors = {
        (200 // 32, 200 // 32): {"settlements": [{"id": "s_far", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 200, "y": 200, "fighting": False}]}
    }
    gw = FakeGateway(state, overview=overview, sectors=sectors)
    task = GoiManTask(
        gw,
        GoiManProfile(
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, army_ids=["a1"], army_threshold=50)}
        ),
        BattleTacticsConfig(),
        notify=lambda _m: None,
    )
    assert task.run_step() == "waiting_troops"
    assert gw.move_calls == []


def test_goi_man_no_empty_tile_stops_without_multiplying_quotes() -> None:
    state = _make_state(
        armies=[_make_army("a1", morale=90)],
        bag_stock={"man-token:basic": 5, "man-token:medium": 5},
    )
    overview = {"patrols": [[200, 200, 1], [220, 220, 4]]}
    sectors = {
        (200 // 32, 200 // 32): {"settlements": [{"id": "s_uq", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 200, "y": 200, "fighting": False}]},
        (220 // 32, 220 // 32): {"settlements": [{"id": "s_sv", "kind": "man", "camp": "son-viet", "level": 4, "x": 220, "y": 220, "fighting": False}]},
    }
    gw = FakeGateway(
        state,
        overview=overview,
        sectors=sectors,
        quote_fn=lambda _sid, _x, _y: {"quote": {"allowed": False, "available": 5, "reason": "Ô bị chiếm"}},
    )
    task = GoiManTask(
        gw,
        GoiManProfile(
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, man_types=["uy-quoc", "son-viet"], army_ids=["a1"])}
        ),
        BattleTacticsConfig(),
        notify=lambda _m: None,
    )
    assert task.run_step() == "no_empty_tile"
    assert len(gw.quote_calls) == MAX_GOI_MAN_QUOTE_CANDIDATES


def test_binh_man_skips_active_runs_locked_by_goiman() -> None:
    locks = TargetLockRegistry()
    locks.claim("s_gm", "goiman:c1")
    active_run = {
        "command": "cmd-gm-1",
        "camp": "uy-quoc",
        "owner": "c1",
        "arrived": 1_000_000,
        "due": 1_005_000,
        "battle": {"targetSite": {"id": "s_gm"}, "phase": "orders", "round": 1},
    }
    state = _make_state(armies=[_make_army("a1", morale=90)], runs=[active_run])
    gw = FakeGateway(state)
    bm = BinhManTask(
        gw,
        BinhManProfile(bases={"c1": BinhManBaseConfig(base_id="c1", enabled=True, army_ids=["a1"])}),
        BattleTacticsConfig(),
        locks=locks,
        notify=lambda _m: None,
    )
    bm.run_step()
    assert "cmd-gm-1" not in bm._active_runs_by_cmd
    assert locks.is_locked_with_prefix("s_gm", "goiman:") is True


# ---------------------------------------------------------------------------
# Avoid other players' Lv.3+ cities and outposts when pulling Man
# ---------------------------------------------------------------------------
def test_goi_man_avoid_other_city_radius_profile_defaults_and_clamping() -> None:
    assert GoiManProfile().avoid_other_city_radius == 2
    assert GoiManProfile.from_dict({}).avoid_other_city_radius == 2
    assert GoiManProfile(avoid_other_city_radius=0).avoid_other_city_radius == 0
    assert GoiManProfile(avoid_other_city_radius=-5).avoid_other_city_radius == 0
    assert GoiManProfile(avoid_other_city_radius=99).avoid_other_city_radius == 20
    loaded = GoiManProfile.from_dict(GoiManProfile(avoid_other_city_radius=4).to_dict())
    assert loaded.avoid_other_city_radius == 4


def test_find_pullable_site_avoids_other_lv3_city_across_sector_boundary() -> None:
    # Lv.3 city at origin=(30, 30), mapSide=3 occupies x=30..32, y=30..32 (sector 0,0)
    # Man at (34, 34) in sector (1,1) -> Chebyshev edge distance = 2 -> skipped
    # Man at (35, 34) in sector (1,1) -> Chebyshev edge distance = 3 -> allowed
    overview = {"patrols": [[34, 34, 1], [35, 34, 1]]}
    sectors = {
        (0, 0): {
            "settlements": [
                {
                    "id": "city_enemy_lv3",
                    "kind": "city",
                    "login": "Stranger",
                    "own": False,
                    "level": 3,
                    "origin": {"x": 30, "y": 30},
                    "mapSide": 3,
                    "x": 30,
                    "y": 30,
                }
            ]
        },
        (1, 1): {
            "settlements": [
                {"id": "m_near", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 34, "y": 34, "fighting": False},
                {"id": "m_safe", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 35, "y": 34, "fighting": False},
            ]
        },
    }
    gw = FakeGateway(_make_state(), overview=overview, sectors=sectors)
    scanner = ManMapScanner(gw)
    stats = PullableSiteStats()
    site = scanner.find_pullable_site(
        34,
        34,
        "uy-quoc",
        owner_base_id="goiman:c1",
        avoid_other_radius=2,
        stats=stats,
    )
    assert site is not None
    assert site.site_id == "m_safe"
    assert stats.skipped_near_other == 1

    # When avoid_other_radius=0, m_near is allowed again
    site_off = scanner.find_pullable_site(
        34,
        34,
        "uy-quoc",
        owner_base_id="goiman:c1",
        avoid_other_radius=0,
    )
    assert site_off is not None
    assert site_off.site_id == "m_near"


def test_find_pullable_site_avoids_outpost_any_level_but_allows_lv1_lv2_building_and_friendly() -> None:
    overview = {"patrols": [[200, 200, 1], [210, 200, 1], [220, 200, 1], [230, 200, 1]]}
    sectors = {
        (200 // 32, 200 // 32): {
            "settlements": [
                # Enemy outpost level 1 -> MUST avoid
                {"id": "m_outpost", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 200, "y": 200, "fighting": False},
                {"id": "op_enemy", "kind": "outpost", "login": "Enemy1", "own": False, "level": 1, "x": 202, "y": 200},
                # Friendly Lv.3 city (case-insensitive login match) -> MUST allow
                {"id": "m_friend", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 210, "y": 200, "fighting": False},
                {"id": "c_friend", "kind": "city", "login": "MyAlt", "own": False, "level": 3, "origin": {"x": 211, "y": 200}, "mapSide": 3, "x": 211, "y": 200},
                # Enemy Lv.2 city -> MUST allow
                {"id": "m_lv2", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 220, "y": 200, "fighting": False},
                {"id": "c_lv2", "kind": "city", "login": "Enemy2", "own": False, "level": 2, "origin": {"x": 221, "y": 200}, "mapSide": 2, "x": 221, "y": 200},
            ]
        },
        (230 // 32, 200 // 32): {
            "settlements": [
                # Enemy Lv.3 city still under construction (building=True) -> MUST allow
                {"id": "m_bld", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 230, "y": 200, "fighting": False},
                {"id": "c_bld", "kind": "city", "login": "Enemy3", "own": False, "level": 3, "building": True, "origin": {"x": 231, "y": 200}, "mapSide": 1, "x": 231, "y": 200},
            ]
        },
    }
    gw = FakeGateway(_make_state(), overview=overview, sectors=sectors)
    scanner = ManMapScanner(gw)

    # Distance from (200, 200) is smallest -> skips m_outpost, picks m_friend (friendly_logins={"myalt"})
    site = scanner.find_pullable_site(
        195,
        200,
        "uy-quoc",
        avoid_other_radius=2,
        friendly_logins={"myalt"},
    )
    assert site is not None
    assert site.site_id == "m_friend"

    # Without friendly_logins, m_friend is skipped too -> picks m_lv2
    site_no_friend = scanner.find_pullable_site(
        195,
        200,
        "uy-quoc",
        avoid_other_radius=2,
    )
    assert site_no_friend is not None
    assert site_no_friend.site_id == "m_lv2"

    # Direct proximity check for building=True
    assert (
        scanner.has_other_player_settlement_near(230, 200, 2)
        is False
    )


def test_has_other_player_settlement_near_allows_own_true_lv3_city() -> None:
    sectors = {
        (3, 3): {
            "settlements": [
                {"id": "c_own", "kind": "city", "login": "RenamedLord", "own": True, "level": 3, "origin": {"x": 100, "y": 100}, "mapSide": 3, "x": 100, "y": 100},
            ]
        }
    }
    gw = FakeGateway(_make_state(), sectors=sectors)
    scanner = ManMapScanner(gw)
    assert scanner.has_other_player_settlement_near(103, 100, 2) is False


def test_goi_man_hard_blocks_and_rotates_to_clean_type_then_waits_with_log() -> None:
    state = _make_state(
        armies=[_make_army("a1", morale=90)],
        bag_stock={"man-token:basic": 5, "man-token:medium": 5},
    )
    overview = {"patrols": [[200, 200, 1], [240, 200, 4]]}
    sectors = {
        (200 // 32, 200 // 32): {
            "settlements": [
                {"id": "m_uq", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 200, "y": 200, "fighting": False},
                {"id": "c_enemy", "kind": "city", "login": "Rival", "own": False, "level": 3, "origin": {"x": 201, "y": 200}, "mapSide": 3, "x": 201, "y": 200},
            ]
        },
        (240 // 32, 200 // 32): {
            "settlements": [
                {"id": "m_sv", "kind": "man", "camp": "son-viet", "level": 4, "x": 240, "y": 200, "fighting": False},
            ]
        },
    }
    gw = FakeGateway(state, overview=overview, sectors=sectors)
    logs: list[str] = []
    task = GoiManTask(
        gw,
        GoiManProfile(
            avoid_other_city_radius=2,
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, man_types=["uy-quoc", "son-viet"], army_ids=["a1"])},
        ),
        BattleTacticsConfig(),
        notify=logs.append,
    )
    # uy-quoc is near enemy Lv.3 city -> rotates to son-viet and pulls it
    res = task.run_step()
    assert res == "called_and_launched"
    assert len(gw.move_calls) == 1
    assert gw.move_calls[0][0] == "m_sv"

    # Now only uy-quoc enabled -> hard block, no token spent, logs skipped count
    gw2 = FakeGateway(state, overview={"patrols": [[200, 200, 1]]}, sectors=sectors)
    logs2: list[str] = []
    task2 = GoiManTask(
        gw2,
        GoiManProfile(
            avoid_other_city_radius=2,
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, man_types=["uy-quoc"], army_ids=["a1"])},
        ),
        BattleTacticsConfig(),
        notify=logs2.append,
    )
    res2 = task2.run_step()
    assert res2 == "skipped_near_other_city"
    assert gw2.move_calls == []
    assert any("1 mục tiêu" in m and "Lv.3+" in m for m in logs2)


def test_goi_man_skipped_near_other_city_not_masked_by_other_type_status() -> None:
    # uy-quoc skipped due to enemy Lv.3 city (basic tokens still remain),
    # son-viet hits rejected/unavailable status -> log & return MUST still report skipped_near_other_city
    state = _make_state(
        armies=[_make_army("a1", morale=90)],
        bag_stock={"man-token:basic": 5, "man-token:medium": 5},
    )
    overview = {"patrols": [[200, 200, 1], [240, 200, 4]]}
    sectors = {
        (200 // 32, 200 // 32): {
            "settlements": [
                {"id": "m_uq", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 200, "y": 200, "fighting": False},
                {"id": "c_enemy", "kind": "city", "login": "Rival", "own": False, "level": 3, "origin": {"x": 201, "y": 200}, "mapSide": 3, "x": 201, "y": 200},
            ]
        },
        (240 // 32, 200 // 32): {
            "settlements": [
                {"id": "m_sv", "kind": "man", "camp": "son-viet", "level": 4, "x": 240, "y": 200, "fighting": False},
            ]
        },
    }
    gw = FakeGateway(
        state,
        overview=overview,
        sectors=sectors,
        quote_fn=lambda _sid, _x, _y: {"quote": {"allowed": False, "available": 0, "reason": "Hết lệnh trung cấp"}},
    )
    logs: list[str] = []
    task = GoiManTask(
        gw,
        GoiManProfile(
            avoid_other_city_radius=2,
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, man_types=["uy-quoc", "son-viet"], army_ids=["a1"])},
        ),
        BattleTacticsConfig(),
        notify=logs.append,
    )
    res = task.run_step()
    assert res == "skipped_near_other_city"
    assert gw.move_calls == []
    assert any("1 mục tiêu" in m and "Lv.3+" in m for m in logs)


def test_goi_man_direct_near_attack_not_blocked_by_other_city() -> None:
    state = _make_state(
        x=100,
        y=100,
        armies=[_make_army("a1", morale=90)],
        bag_stock={"man-token:basic": 0},
    )
    overview = {"patrols": [[102, 100, 1]]}
    sectors = {
        (102 // 32, 100 // 32): {
            "settlements": [
                {"id": "m_close", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 102, "y": 100, "fighting": False},
                {"id": "c_enemy", "kind": "city", "login": "Rival", "own": False, "level": 3, "origin": {"x": 103, "y": 100}, "mapSide": 3, "x": 103, "y": 100},
            ]
        }
    }
    gw = FakeGateway(state, overview=overview, sectors=sectors)
    task = GoiManTask(
        gw,
        GoiManProfile(
            avoid_other_city_radius=2,
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, near_radius=6, man_types=["uy-quoc"], army_ids=["a1"])},
        ),
        BattleTacticsConfig(),
        notify=lambda _m: None,
    )
    res = task.run_step()
    assert res == "launched"
    assert gw.move_calls == []
    assert gw.district_calls and gw.district_calls[0][0] == "launch-campaign"


def test_goi_man_friendly_logins_getter_exempts_multi_account() -> None:
    state = _make_state(
        armies=[_make_army("a1", morale=90)],
        bag_stock={"man-token:basic": 5},
    )
    overview = {"patrols": [[200, 200, 1]]}
    sectors = {
        (200 // 32, 200 // 32): {
            "settlements": [
                {"id": "m_uq", "kind": "man", "camp": "uy-quoc", "level": 1, "x": 200, "y": 200, "fighting": False},
                {"id": "op_alt", "kind": "outpost", "login": "MyAltLord", "own": False, "level": 1, "x": 201, "y": 200},
            ]
        }
    }
    gw = FakeGateway(state, overview=overview, sectors=sectors)
    task = GoiManTask(
        gw,
        GoiManProfile(
            avoid_other_city_radius=2,
            bases={"c1": GoiManBaseConfig(base_id="c1", enabled=True, man_types=["uy-quoc"], army_ids=["a1"])},
        ),
        BattleTacticsConfig(),
        friendly_logins_getter=lambda: frozenset({"myaltlord"}),
        notify=lambda _m: None,
    )
    assert task.run_step() == "called_and_launched"
    assert len(gw.move_calls) == 1
    assert gw.move_calls[0][0] == "m_uq"
