"""Lõi chiến thuật & giám sát chiến trường dùng chung cho mọi trận đấu.

- Phân bổ mục tiêu thông minh: `spread` (mặc định - chia đều cân bằng lực lượng),
  `focus_weakest`, `focus_strongest`.
- Tự chỉnh trận hình riêng từng đạo quân ta để khắc chế mục tiêu địch được phân bổ
  (fallback ma trận tương khắc 5x5 khi mục tiêu chưa lộ trận).
- Bộ chống gửi trùng lệnh `OrderGuard` dùng chung giữa `BattleMonitorTask` và `ThaoPhatTask`.
- Tái sử dụng được cho mọi chiến trường (`missions.active` + `missions.additional`),
  kể cả khi không bật giám sát thủ công.
"""

from dataclasses import dataclass
import threading
import time
from typing import Any, Callable, Optional, Union

from .catalog import (
    ADVISOR_PLAN_HP_COST,
    ADVISOR_PLANS,
    BATTLE_PHASE_LABELS,
    CAMPAIGN_CATALOG,
    CAPTURE_COIN_COST,
    CAPTURE_RULES_MAN_ELITE,
    DEFAULT_CAPTURE_MAX_ATTEMPTS,
    DEFAULT_CAPTURE_MAX_HP_PCT,
    DEFAULT_CAPTURE_MIN_COIN,
    FORMATION_CYCLE,
    FORMATIONS,
    MAN_CATALOG,
    MIN_COMBAT_MORALE,
    TACTICS,
    TARGET_MODES,
    best_formation_against_pool,
    calc_works_capacity,
    counter_formation,
    formation_matchup_label,
    formation_score,
)
from .gateway import DThienHaGateway, GatewayError, SessionExpiredError


def format_launch_order(armies: list[dict[str, Any]], army_ids: list[str]) -> str:
    """Định dạng Thứ tự Xuất quân ngắn gọn dạng `#1 Quan Vũ → #2 Trương Phi`."""
    by_id: dict[str, str] = {}
    for a in armies or []:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or a.get("army") or "").strip()
        if not aid:
            continue
        raw_name = a.get("officerTitle") or a.get("commander")
        if isinstance(raw_name, dict):
            raw_name = raw_name.get("title") or raw_name.get("name") or raw_name.get("id")
        name = str(raw_name or aid).strip() or aid
        by_id[aid] = name
    clean_ids = [str(aid).strip() for aid in (army_ids or []) if str(aid or "").strip()]
    return " → ".join(f"#{idx} {by_id.get(aid, aid)}" for idx, aid in enumerate(clean_ids, start=1))


def _now_ms_from_state(state: dict[str, Any]) -> int:
    world = state.get("world")
    if isinstance(world, dict):
        clock = world.get("clock")
        if isinstance(clock, dict) and clock.get("now") is not None:
            try:
                return int(clock["now"])
            except (TypeError, ValueError):
                pass
    return int(time.time() * 1000)


class OrderGuard:
    """Bộ nhớ chống gửi trùng lệnh `(run_id, round_num, army_id)` thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sent: set[tuple[str, int, str]] = set()

    def has(self, run_id: str, round_num: int, army_id: str) -> bool:
        with self._lock:
            return (str(run_id), int(round_num), str(army_id)) in self._sent

    def mark(self, run_id: str, round_num: int, army_id: str) -> None:
        with self._lock:
            self._sent.add((str(run_id), int(round_num), str(army_id)))

    def claim(self, run_id: str, round_num: int, army_id: str) -> bool:
        key = (str(run_id), int(round_num), str(army_id))
        with self._lock:
            if key in self._sent:
                return False
            self._sent.add(key)
            return True

    def clear_run(self, run_id: str) -> None:
        rid = str(run_id)
        with self._lock:
            self._sent = {k for k in self._sent if k[0] != rid}

    def clear(self) -> None:
        with self._lock:
            self._sent.clear()


@dataclass
class BattleTacticsConfig:
    target_mode: str = "spread"
    auto_counter_formation: bool = True
    formation: str = "auto"
    tactic: str = "auto"
    use_advisor_plan: str = ""
    retreat_below: Optional[int] = None
    auto_capture_elite: bool = False
    capture_min_coin: int = DEFAULT_CAPTURE_MIN_COIN
    capture_max_hp_pct: int = DEFAULT_CAPTURE_MAX_HP_PCT
    capture_max_attempts: int = DEFAULT_CAPTURE_MAX_ATTEMPTS

    def __post_init__(self) -> None:
        if self.target_mode not in TARGET_MODES:
            self.target_mode = "spread"
        self.auto_counter_formation = bool(self.auto_counter_formation)
        self.formation = str(self.formation or "auto").strip() or "auto"
        self.tactic = str(self.tactic or "auto").strip() or "auto"
        self.use_advisor_plan = str(self.use_advisor_plan or "").strip()
        if self.retreat_below is not None:
            self.retreat_below = max(0, min(90, int(self.retreat_below)))
        self.auto_capture_elite = bool(self.auto_capture_elite)
        self.capture_min_coin = max(0, int(self.capture_min_coin or 0))
        self.capture_max_hp_pct = max(1, min(100, int(self.capture_max_hp_pct or DEFAULT_CAPTURE_MAX_HP_PCT)))
        self.capture_max_attempts = max(1, min(50, int(self.capture_max_attempts or DEFAULT_CAPTURE_MAX_ATTEMPTS)))

    @classmethod
    def from_profile(cls, bp: Any) -> "BattleTacticsConfig":
        return cls(
            target_mode=str(getattr(bp, "target_mode", "spread") or "spread"),
            auto_counter_formation=bool(getattr(bp, "auto_counter_formation", True)),
            formation=str(getattr(bp, "formation", "auto") or "auto"),
            tactic=str(getattr(bp, "tactic", "auto") or "auto"),
            use_advisor_plan=str(getattr(bp, "use_advisor_plan", "") or ""),
            retreat_below=getattr(bp, "retreat_below", None),
            auto_capture_elite=bool(getattr(bp, "auto_capture_elite", False)),
            capture_min_coin=int(getattr(bp, "capture_min_coin", DEFAULT_CAPTURE_MIN_COIN)),
            capture_max_hp_pct=int(getattr(bp, "capture_max_hp_pct", DEFAULT_CAPTURE_MAX_HP_PCT)),
            capture_max_attempts=int(getattr(bp, "capture_max_attempts", DEFAULT_CAPTURE_MAX_ATTEMPTS)),
        )


@dataclass
class CaptureContext:
    current_coin: Optional[int] = None
    works_free_slots: Optional[int] = None
    owned_officer_ids: frozenset[str] = frozenset()
    owned_officer_titles: frozenset[str] = frozenset()


def extract_capture_context(state: Optional[dict[str, Any]]) -> CaptureContext:
    """Trích xuất ngữ cảnh an toàn cho lệnh Bắt sống từ payload `GET /api/state`."""
    if not isinstance(state, dict):
        return CaptureContext()
    current_coin: Optional[int] = None
    lord = state.get("lord")
    if isinstance(lord, dict):
        funds = lord.get("funds")
        raw_coin = funds.get("coin") if isinstance(funds, dict) else None
        if raw_coin is None:
            raw_coin = lord.get("coin")
        if raw_coin is not None:
            try:
                current_coin = int(raw_coin)
            except (TypeError, ValueError):
                current_coin = None

    officers = [o for o in (state.get("officers") or []) if isinstance(o, dict)]
    owned_ids = frozenset(str(o["id"]) for o in officers if o.get("id"))
    owned_titles = frozenset(
        str(o["title"]).strip().lower() for o in officers if o.get("title") and str(o["title"]).strip()
    )
    warrior_count = sum(1 for o in officers if o.get("kind") == "Võ")

    works_free_slots: Optional[int] = None
    city = state.get("city") or {}
    buildings = city.get("buildings")
    if isinstance(buildings, list):
        works_lv = 0
        for b in buildings:
            if isinstance(b, dict) and b.get("type") == "works":
                try:
                    works_lv = max(works_lv, int(b.get("level") or 0))
                except (TypeError, ValueError):
                    pass
        works_free_slots = max(0, calc_works_capacity(works_lv) - warrior_count)

    return CaptureContext(
        current_coin=current_coin,
        works_free_slots=works_free_slots,
        owned_officer_ids=owned_ids,
        owned_officer_titles=owned_titles,
    )


@dataclass
class PlannedArmyOrder:
    army_id: str
    army_title: str
    army_troops: int
    army_morale: int
    target_id: str
    target_title: str
    target_troops: int
    target_formation: str
    formation: str
    tactic: str
    plan: str
    retreat_below: int
    matchup_score: float
    matchup_label: str
    formation_reason: str


def army_troops(army: dict[str, Any]) -> int:
    if army.get("units") is not None:
        return int(army.get("units") or 0)
    if army.get("troops") is not None:
        return int(army.get("troops") or 0)
    total = 0
    for g in (army.get("lines") or army.get("groups") or []):
        total += int(g.get("count") or 0)
    return total


def army_start_troops(army: dict[str, Any]) -> int:
    lines = army.get("lines") or army.get("groups") or []
    start_total = 0
    has_start = False
    for g in lines:
        if isinstance(g, dict) and g.get("start") is not None:
            has_start = True
            start_total += max(0, int(g.get("start") or 0))
    if has_start and start_total > 0:
        return start_total
    return army_troops(army)


def count_capture_attempts(battle: dict[str, Any]) -> int:
    """Đếm số lượt đã dùng kế Bắt sống trong trận đấu."""
    total = 0
    for rnd in battle.get("rounds") or []:
        if not isinstance(rnd, dict):
            continue
        round_hits = 0
        for act in rnd.get("actions") or []:
            if not isinstance(act, dict):
                continue
            if (
                act.get("kind") in ("capture", "capture-miss")
                or act.get("move") == "capture"
                or act.get("plan") == "capture"
            ):
                round_hits += 1
        if round_hits == 0:
            used_map = rnd.get("used")
            if isinstance(used_map, dict):
                for entry in used_map.values():
                    if isinstance(entry, dict) and entry.get("plan") == "capture":
                        round_hits += 1
        total += round_hits
    return total


def _is_elite_owned(foe: dict[str, Any], capture_ctx: Optional[CaptureContext]) -> bool:
    if capture_ctx is None:
        return False
    cmd = foe.get("commander")
    if not isinstance(cmd, dict):
        return False
    cid = str(cmd.get("id") or foe.get("commanderId") or "").strip()
    if cid and cid in capture_ctx.owned_officer_ids:
        return True
    title = str(cmd.get("title") or "").strip().lower()
    if title and title in capture_ctx.owned_officer_titles:
        return True
    return False


def _plan_label(plan: str) -> str:
    if plan == "capture":
        return "Bắt sống"
    return ADVISOR_PLANS.get(plan, plan)


def army_title(army: dict[str, Any]) -> str:
    cmd = army.get("commander")
    if isinstance(cmd, dict) and cmd.get("title"):
        return str(cmd["title"])
    return str(army.get("officerTitle") or army.get("title") or army.get("id") or "?")


def foe_formation(foe: dict[str, Any], battle: dict[str, Any]) -> str:
    fmt = foe.get("formation")
    if fmt:
        return str(fmt)
    rounds = battle.get("rounds") or []
    if rounds:
        last_used = (rounds[-1].get("used") or {}).get(str(foe.get("id") or "")) or {}
        if last_used.get("formation"):
            return str(last_used["formation"])
    return ""


def determine_campaign_phase(run: dict[str, Any], now_ms: int) -> str:
    """Xác định pha hiện tại của một trận chiến (khớp hàm `Xe` trong `play-ANGR2TOV.js`)."""
    if run.get("returned"):
        return "done"
    battle = run.get("battle")
    if isinstance(battle, dict) and battle.get("recalledAt") is not None:
        return "return"
    arrived = run.get("arrived")
    if arrived is not None and now_ms < int(arrived):
        return "march"
    report = run.get("report")
    if report:
        ended_at = int(report.get("endedAt") or 0)
        return "play" if (battle and now_ms < ended_at + 4000) else "return"
    if not battle or battle.get("marching"):
        return "wait"
    ends_at = battle.get("endsAt")
    if ends_at is not None and now_ms >= int(ends_at):
        return "wait"
    round_start = battle.get("roundStart")
    if round_start is not None and now_ms < int(round_start):
        return "play"
    return "orders"


def get_active_campaign_runs(missions: dict[str, Any]) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    if isinstance(missions.get("active"), dict):
        runs.append(missions["active"])
    for extra in missions.get("additional") or []:
        if isinstance(extra, dict):
            runs.append(extra)
    return runs


def resolve_advisor_plan(ally: dict[str, Any], round_num: int, configured_plan: str) -> str:
    raw = str(configured_plan or "").strip()
    if not raw:
        return ""
    adv = ally.get("advisor")
    if not isinstance(adv, dict) or int(adv.get("hp") or 0) < ADVISOR_PLAN_HP_COST:
        return ""
    if raw == "auto":
        return "flood" if round_num == 1 else "ambush"
    return raw if raw in ADVISOR_PLANS else ""


def assign_targets(
    allies: list[dict[str, Any]],
    foes: list[dict[str, Any]],
    target_mode: str = "spread",
) -> dict[str, dict[str, Any]]:
    """Phân bổ mục tiêu địch cho từng đạo quân ta.

    - `spread`:
      * Khi `len(allies) >= len(foes)`: lượt 1 ghép 1-1 mạnh-đông (đảm bảo mọi địch đều bị đánh),
        các đạo ta còn dư tiếp tục gán vào địch có tỷ lệ `tổng_quân_ta_gán / quân_địch` thấp nhất.
      * Khi `len(allies) < len(foes)`: chọn `len(allies)` đạo địch ít quân nhất còn sống,
        sau đó ghép mạnh-đông trong nhóm đó để triệt tiêu nhanh từng đạo địch.
    - `focus_weakest`: dồn mọi đạo ta vào địch ít quân nhất.
    - `focus_strongest`: dồn mọi đạo ta vào địch đông quân nhất.
    """
    if not allies or not foes:
        return {}

    mode = target_mode if target_mode in TARGET_MODES else "spread"
    if mode == "focus_weakest":
        target = min(foes, key=lambda f: (army_troops(f), int(f.get("index") or 0), str(f.get("id") or "")))
        return {str(a.get("id") or ""): target for a in allies}

    if mode == "focus_strongest":
        target = min(foes, key=lambda f: (-army_troops(f), int(f.get("index") or 0), str(f.get("id") or "")))
        return {str(a.get("id") or ""): target for a in allies}

    # spread
    allies_sorted = sorted(
        allies,
        key=lambda a: (-army_troops(a), int(a.get("index") or 0), str(a.get("id") or "")),
    )
    if len(allies_sorted) < len(foes):
        weakest_subset = sorted(
            foes,
            key=lambda f: (army_troops(f), int(f.get("index") or 0), str(f.get("id") or "")),
        )[: len(allies_sorted)]
        foes_pool = sorted(
            weakest_subset,
            key=lambda f: (-army_troops(f), int(f.get("index") or 0), str(f.get("id") or "")),
        )
        return {str(ally.get("id") or ""): foes_pool[idx] for idx, ally in enumerate(allies_sorted)}

    foes_sorted = sorted(
        foes,
        key=lambda f: (-army_troops(f), int(f.get("index") or 0), str(f.get("id") or "")),
    )
    assignments: dict[str, dict[str, Any]] = {}
    assigned_load: dict[str, float] = {str(f.get("id") or ""): 0.0 for f in foes_sorted}

    # Lượt 1: đảm bảo mọi đạo địch đều có 1 đạo ta đánh
    for idx, foe in enumerate(foes_sorted):
        ally = allies_sorted[idx]
        fid = str(foe.get("id") or "")
        assignments[str(ally.get("id") or "")] = foe
        assigned_load[fid] += max(1.0, float(army_troops(ally)))

    # Lượt dư: gán vào đạo địch có tỷ lệ quân_ta_gán / quân_địch thấp nhất
    for ally in allies_sorted[len(foes_sorted) :]:
        chosen_foe = min(
            foes_sorted,
            key=lambda f: (
                assigned_load[str(f.get("id") or "")] / max(1.0, float(army_troops(f))),
                -army_troops(f),
                int(f.get("index") or 0),
                str(f.get("id") or ""),
            ),
        )
        fid = str(chosen_foe.get("id") or "")
        assignments[str(ally.get("id") or "")] = chosen_foe
        assigned_load[fid] += max(1.0, float(army_troops(ally)))

    return assignments


def choose_army_formation(
    ally: dict[str, Any],
    target_foe: Optional[dict[str, Any]],
    all_foes: list[dict[str, Any]],
    battle: dict[str, Any],
    config: BattleTacticsConfig,
) -> tuple[str, str]:
    """Chọn trận hình tối ưu cho riêng một đạo quân ta và trả `(formation, reason)`."""
    base_fmt = (
        str(ally.get("formation") or ally.get("defaultFormation") or "truy")
        if config.formation == "auto"
        else config.formation
    )
    if not config.auto_counter_formation:
        return base_fmt, "Cố định"

    if target_foe is not None:
        t_fmt = foe_formation(target_foe, battle)
        if t_fmt in FORMATION_CYCLE:
            chosen = counter_formation(t_fmt, fallback=base_fmt)
            return chosen, f"Khắc chế {FORMATIONS.get(t_fmt, t_fmt)}"

    pool = [
        (foe_formation(f, battle), float(max(1, army_troops(f))))
        for f in all_foes
        if foe_formation(f, battle) in FORMATION_CYCLE
    ]
    if pool:
        chosen = best_formation_against_pool(pool, fallback=base_fmt)
        return chosen, "Ưu thế ma trận 5×5"
    return base_fmt, "Mặc định"


def _can_activate_capture(
    battle: dict[str, Any],
    foes: list[dict[str, Any]],
    config: BattleTacticsConfig,
    capture_ctx: Optional[CaptureContext],
) -> list[dict[str, Any]]:
    """Kiểm tra 4 chốt an toàn trước khi bật chế độ Bắt sống Tướng Man (fail-closed)."""
    if not config.auto_capture_elite:
        return []
    if battle.get("captureRules") != CAPTURE_RULES_MAN_ELITE:
        return []
    if capture_ctx is None:
        return []
    if capture_ctx.current_coin is None or (
        capture_ctx.current_coin <= config.capture_min_coin
        or capture_ctx.current_coin < CAPTURE_COIN_COST
    ):
        return []
    if capture_ctx.works_free_slots is None or capture_ctx.works_free_slots <= 0:
        return []
    if count_capture_attempts(battle) >= config.capture_max_attempts:
        return []
    return [f for f in foes if f.get("elite") and not _is_elite_owned(f, capture_ctx)]


def _build_planned_order(
    ally: dict[str, Any],
    target_foe: Optional[dict[str, Any]],
    foes: list[dict[str, Any]],
    battle: dict[str, Any],
    round_num: int,
    config: BattleTacticsConfig,
    *,
    override_plan: Optional[str] = None,
    override_tactic: Optional[str] = None,
) -> PlannedArmyOrder:
    aid = str(ally.get("id") or "")
    target_id = str(target_foe.get("id") or "") if target_foe else ""
    t_title = army_title(target_foe) if target_foe else "—"
    t_troops = army_troops(target_foe) if target_foe else 0
    t_fmt = foe_formation(target_foe, battle) if target_foe else ""

    chosen_fmt, fmt_reason = choose_army_formation(ally, target_foe, foes, battle, config)
    if override_plan is not None:
        chosen_plan = override_plan
    else:
        chosen_plan = resolve_advisor_plan(ally, round_num, config.use_advisor_plan)

    if override_tactic is not None:
        chosen_tac = override_tactic
    elif chosen_plan:
        chosen_tac = ""
    else:
        chosen_tac = (
            str(ally.get("tactic") or ally.get("defaultTactic") or "balanced")
            if config.tactic == "auto"
            else config.tactic
        )
    retreat = config.retreat_below if config.retreat_below is not None else int(ally.get("retreatBelow") or 0)
    m_score = formation_score(chosen_fmt, t_fmt) if t_fmt else 1.0
    m_label = formation_matchup_label(chosen_fmt, t_fmt) if t_fmt else "—"
    return PlannedArmyOrder(
        army_id=aid,
        army_title=army_title(ally),
        army_troops=army_troops(ally),
        army_morale=int(round(float(ally.get("morale") or 0))),
        target_id=target_id,
        target_title=t_title,
        target_troops=t_troops,
        target_formation=t_fmt,
        formation=chosen_fmt,
        tactic=chosen_tac,
        plan=chosen_plan,
        retreat_below=retreat,
        matchup_score=m_score,
        matchup_label=m_label,
        formation_reason=fmt_reason,
    )


def plan_round_orders(
    battle: dict[str, Any],
    config: BattleTacticsConfig,
    *,
    capture_ctx: Optional[CaptureContext] = None,
) -> list[PlannedArmyOrder]:
    """Lập kế hoạch lệnh chiến đấu cho toàn bộ đạo quân ta đang sẵn sàng trong hiệp."""
    round_num = len(battle.get("rounds") or []) + 1
    allies = [
        a for a in (battle.get("armies") or [])
        if a.get("side") == "ally" and a.get("status") == "ready"
    ]
    foes = [
        f for f in (battle.get("armies") or [])
        if f.get("side") == "foe" and f.get("status") == "ready"
    ]

    capturable_elites = _can_activate_capture(battle, foes, config, capture_ctx)
    if capturable_elites:
        regular_foes = [f for f in foes if not f.get("elite")]
        if regular_foes:
            # Cô lập: diệt sạch lính hộ vệ thường trước khi đụng Tướng Man
            target_map = assign_targets(allies, regular_foes, target_mode=config.target_mode)
            return [
                _build_planned_order(
                    ally, target_map.get(str(ally.get("id") or "")), foes, battle, round_num, config
                )
                for ally in allies
            ]

        def _hp_pct(foe: dict[str, Any]) -> float:
            start = max(1, army_start_troops(foe))
            return 100.0 * army_troops(foe) / start

        target_elite = min(capturable_elites, key=lambda e: (_hp_pct(e), army_troops(e)))
        if _hp_pct(target_elite) <= float(config.capture_max_hp_pct):
            eligible_catchers = [
                a for a in allies
                if isinstance(a.get("advisor"), dict)
                and int(a["advisor"].get("hp") or 0) >= ADVISOR_PLAN_HP_COST
                and float(a.get("morale") or 0) >= float(MIN_COMBAT_MORALE)
            ]
            if eligible_catchers:
                catcher = max(eligible_catchers, key=lambda a: int(a["advisor"].get("hp") or 0))
                catcher_id = str(catcher.get("id") or "")
                orders: list[PlannedArmyOrder] = []
                for ally in allies:
                    if str(ally.get("id") or "") == catcher_id:
                        orders.append(
                            _build_planned_order(
                                ally,
                                target_elite,
                                foes,
                                battle,
                                round_num,
                                config,
                                override_plan="capture",
                                override_tactic="",
                            )
                        )
                    else:
                        orders.append(
                            _build_planned_order(
                                ally,
                                target_elite,
                                foes,
                                battle,
                                round_num,
                                config,
                                override_plan="",
                                override_tactic="guard",
                            )
                        )
                return orders
        else:
            # Còn > ngưỡng %: cấu rỉa xuống dưới ngưỡng trước khi bắt sống
            return [
                _build_planned_order(ally, target_elite, foes, battle, round_num, config)
                for ally in allies
            ]

    target_map = assign_targets(allies, foes, target_mode=config.target_mode)
    return [
        _build_planned_order(
            ally, target_map.get(str(ally.get("id") or "")), foes, battle, round_num, config
        )
        for ally in allies
    ]


def execute_battle_orders(
    gateway: DThienHaGateway,
    run: dict[str, Any],
    now_ms: int,
    config: BattleTacticsConfig,
    *,
    order_guard: Optional[OrderGuard] = None,
    logged_rounds: Optional[set[tuple[str, int]]] = None,
    notify: Callable[[str], None] = print,
    city_fallback: str = "",
    capture_ctx: Optional[CaptureContext] = None,
) -> tuple[str, int, dict[str, Any]]:
    """Đọc trạng thái chiến trường & gửi lệnh hiệp hiện tại cho một trận đang chạy."""
    guard = order_guard if order_guard is not None else OrderGuard()
    seen_logs = logged_rounds if logged_rounds is not None else set()
    run_id = str(run.get("command") or "")
    owner = str(run.get("owner") or city_fallback or "")
    detail: dict[str, Any] = {}

    if run_id:
        try:
            detail = gateway.get_campaign_battle(run_id, owner_city_id=owner or None)
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            notify(f"Lỗi đọc chiến trường: {exc}")
            return "battle_poll_error", 0, detail
        if isinstance(detail.get("run"), dict):
            run = detail["run"]
        if detail.get("finished"):
            return "battle_finished", 0, detail
        if detail.get("at") is not None:
            now_ms = int(detail["at"])

    phase = determine_campaign_phase(run, now_ms)
    if phase != "orders":
        return f"battle_{phase}", 0, detail

    battle = run.get("battle") or {}
    round_num = len(battle.get("rounds") or []) + 1
    version = int(battle.get("version") or 3)
    planned = plan_round_orders(battle, config, capture_ctx=capture_ctx)
    foes = [
        f for f in (battle.get("armies") or [])
        if f.get("side") == "foe" and f.get("status") == "ready"
    ]

    if (run_id, round_num) not in seen_logs:
        seen_logs.add((run_id, round_num))
        ally_desc = ", ".join(f"{o.army_title}({o.army_troops})" for o in planned)
        foe_desc = ", ".join(
            f"{army_title(f)}({army_troops(f)},{FORMATIONS.get(foe_formation(f, battle), foe_formation(f, battle) or '?')})"
            for f in foes
        )
        mode_lbl = TARGET_MODES.get(config.target_mode, config.target_mode)
        notify(f"Giám sát Hiệp {round_num} [{mode_lbl}] | Ta: [{ally_desc}] | Địch: [{foe_desc}]")

    if not planned:
        return "waiting_round", 0, detail

    sent_count = 0
    for o in planned:
        if guard.has(run_id, round_num, o.army_id):
            continue
        try:
            gateway.send_campaign_order(
                run_id,
                round_num,
                o.formation,
                o.tactic,
                army_id=o.army_id,
                target=o.target_id,
                plan=o.plan,
                retreat_below=o.retreat_below,
                battle_version=version,
                owner_city_id=owner or None,
            )
            guard.mark(run_id, round_num, o.army_id)
            sent_count += 1
            if o.plan == "capture" and capture_ctx is not None and capture_ctx.current_coin is not None:
                capture_ctx.current_coin = max(0, capture_ctx.current_coin - CAPTURE_COIN_COST)
            fmt_lbl = FORMATIONS.get(o.formation, o.formation)
            action_lbl = (
                f"kế={_plan_label(o.plan)}"
                if o.plan
                else f"lệnh={TACTICS.get(o.tactic, o.tactic)}"
            )
            notify(
                f"  → Hiệp {round_num} | {o.army_title}: trận={fmt_lbl} ({o.formation_reason}, {o.matchup_label}), "
                f"{action_lbl}, mục tiêu={o.target_title}"
            )
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            notify(f"Lỗi gửi lệnh hiệp {round_num} cho đội {o.army_title}: {exc}")

    return "orders_sent", sent_count, detail


def summarize_battle_snapshot(
    run: dict[str, Any],
    detail: Optional[dict[str, Any]],
    now_ms: int,
    config: BattleTacticsConfig,
    *,
    capture_ctx: Optional[CaptureContext] = None,
) -> dict[str, Any]:
    """Tạo snapshot JSON chuẩn cho bảng Phe Ta / Phe Địch trên Web & Desktop GUI."""
    effective_run = detail["run"] if (isinstance(detail, dict) and isinstance(detail.get("run"), dict)) else run
    if isinstance(detail, dict) and detail.get("at") is not None:
        now_ms = int(detail["at"])
    battle = effective_run.get("battle") or {}
    phase = determine_campaign_phase(effective_run, now_ms)
    round_num = len(battle.get("rounds") or []) + 1 if battle else 0

    rem_s: Optional[int] = None
    if phase == "march" and effective_run.get("arrived") is not None:
        rem_s = max(0, int((int(effective_run["arrived"]) - now_ms) / 1000))
    elif phase == "return" and effective_run.get("due") is not None:
        rem_s = max(0, int((int(effective_run["due"]) - now_ms) / 1000))
    elif phase == "orders" and battle.get("endsAt") is not None:
        rem_s = max(0, int((int(battle["endsAt"]) - now_ms) / 1000))

    planned_map = (
        {o.army_id: o for o in plan_round_orders(battle, config, capture_ctx=capture_ctx)}
        if battle
        else {}
    )
    allies_out: list[dict[str, Any]] = []
    foes_out: list[dict[str, Any]] = []
    foe_title_map = {
        str(a.get("id") or ""): army_title(a)
        for a in (battle.get("armies") or [])
        if a.get("side") == "foe"
    }

    for a in battle.get("armies") or []:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or "")
        side = str(a.get("side") or "")
        cur_fmt = str(a.get("formation") or a.get("defaultFormation") or "")
        if side == "ally":
            p = planned_map.get(aid)
            plan_fmt = p.formation if p else cur_fmt
            if p and p.plan:
                act_lbl = f"Kế: {_plan_label(p.plan)}"
            elif p:
                act_lbl = TACTICS.get(p.tactic, p.tactic)
            else:
                act_lbl = "—"
            tgt_id = p.target_id if p else str(a.get("target") or "")
            tgt_title = p.target_title if p else foe_title_map.get(tgt_id, "—")
            allies_out.append(
                {
                    "id": aid,
                    "title": army_title(a),
                    "troops": army_troops(a),
                    "morale": int(round(float(a.get("morale") or 0))),
                    "formation": cur_fmt,
                    "formation_label": FORMATIONS.get(cur_fmt, cur_fmt or "—"),
                    "planned_formation": plan_fmt,
                    "planned_formation_label": FORMATIONS.get(plan_fmt, plan_fmt or "—"),
                    "tactic_label": act_lbl,
                    "target_id": tgt_id,
                    "target_title": tgt_title,
                    "matchup_score": p.matchup_score if p else 1.0,
                    "matchup_label": p.matchup_label if p else "—",
                    "formation_reason": p.formation_reason if p else "—",
                    "status": str(a.get("status") or ""),
                }
            )
        elif side == "foe":
            f_fmt = foe_formation(a, battle)
            foes_out.append(
                {
                    "id": aid,
                    "title": army_title(a),
                    "troops": army_troops(a),
                    "morale": int(round(float(a.get("morale") or 0))),
                    "formation": f_fmt,
                    "formation_label": FORMATIONS.get(f_fmt, f_fmt or "Chưa lộ"),
                    "status": str(a.get("status") or ""),
                }
            )

    camp_id = str(effective_run.get("camp") or "")
    camp_title = (
        CAMPAIGN_CATALOG.get(camp_id, {}).get("title")
        or MAN_CATALOG.get(camp_id, {}).get("title")
        or camp_id
        or "Chiến trường"
    )
    return {
        "run_id": str(effective_run.get("command") or ""),
        "owner": str(effective_run.get("owner") or ""),
        "camp": camp_id,
        "camp_title": camp_title,
        "level": int(effective_run.get("level") or 0),
        "phase": phase,
        "phase_label": BATTLE_PHASE_LABELS.get(phase, phase),
        "round": round_num,
        "remaining_seconds": rem_s,
        "allies": allies_out,
        "foes": foes_out,
    }


def apply_manual_formation(
    gateway: DThienHaGateway,
    run: dict[str, Any],
    formation: str,
    config: BattleTacticsConfig,
    *,
    owner_city_id: Optional[str] = None,
) -> int:
    """Đổi trận hình ngay cho toàn bộ đạo quân ta đang sẵn sàng trong hiệp hiện tại."""
    if formation not in FORMATION_CYCLE:
        raise ValueError(f"Trận hình không hợp lệ: {formation}")
    run_id = str(run.get("command") or "")
    owner = str(owner_city_id or run.get("owner") or "")
    detail = gateway.get_campaign_battle(run_id, owner_city_id=owner or None)
    eff_run = detail["run"] if isinstance(detail.get("run"), dict) else run
    battle = eff_run.get("battle") or {}
    round_num = len(battle.get("rounds") or []) + 1
    version = int(battle.get("version") or 3)
    planned = plan_round_orders(battle, config)
    sent = 0
    for o in planned:
        gateway.send_campaign_order(
            run_id,
            round_num,
            formation,
            o.tactic,
            army_id=o.army_id,
            target=o.target_id,
            plan=o.plan,
            retreat_below=o.retreat_below,
            battle_version=version,
            owner_city_id=owner or None,
        )
        sent += 1
    return sent


def retreat_battle(
    gateway: DThienHaGateway,
    run: dict[str, Any],
    now_ms: int,
    *,
    owner_city_id: Optional[str] = None,
) -> str:
    """Rút quân cho trận đang xem (recall khi hành quân, retreat_all khi đang giao chiến)."""
    run_id = str(run.get("command") or "")
    owner = str(owner_city_id or run.get("owner") or "")
    phase = determine_campaign_phase(run, now_ms)
    if phase == "march":
        gateway.recall_campaign(run_id)
        return "recalled"
    if phase == "orders":
        detail = gateway.get_campaign_battle(run_id, owner_city_id=owner or None)
        eff_run = detail["run"] if isinstance(detail.get("run"), dict) else run
        battle = eff_run.get("battle") or {}
        round_num = len(battle.get("rounds") or []) + 1
        version = int(battle.get("version") or 3)
        allies = [
            a for a in (battle.get("armies") or [])
            if a.get("side") == "ally" and a.get("status") == "ready"
        ]
        if allies:
            gateway.send_campaign_order(
                run_id,
                round_num,
                str(allies[0].get("formation") or allies[0].get("defaultFormation") or "truy"),
                "retreat",
                army_id=str(allies[0].get("id") or ""),
                retreat_all=True,
                battle_version=version,
                owner_city_id=owner or None,
            )
            return "retreat_ordered"
    gateway.recall_campaign(run_id)
    return "recalled"


class BattleMonitorTask:
    """Tác vụ giám sát chiến trường độc lập, theo dõi mọi trận đang diễn ra."""

    def __init__(
        self,
        gateway: DThienHaGateway,
        config_or_getter: Union[BattleTacticsConfig, Callable[[], BattleTacticsConfig]],
        *,
        city_id: str = "",
        order_guard: Optional[OrderGuard] = None,
        notify: Callable[[str], None] = print,
    ):
        self.gateway = gateway
        self._config_source = config_or_getter
        self.city_id = str(city_id or "")
        self.order_guard = order_guard if order_guard is not None else OrderGuard()
        self.notify = notify
        self._logged_rounds: set[tuple[str, int]] = set()
        self._next_wait_s: Optional[float] = None

    def current_config(self) -> BattleTacticsConfig:
        if callable(self._config_source):
            return self._config_source()
        return self._config_source

    def reset(self) -> None:
        self._logged_rounds.clear()
        self._next_wait_s = None

    def suggested_wait_seconds(self) -> Optional[float]:
        return self._next_wait_s

    def run_step(self) -> str:
        self._next_wait_s = None
        state = self.gateway.get_state(city_id=self.city_id or None)
        missions = ((state.get("services") or {}).get("missions")) or {}
        now_ms = _now_ms_from_state(state)
        runs = get_active_campaign_runs(missions)
        if not runs:
            self._next_wait_s = 10.0
            return "no_active_battle"

        cfg = self.current_config()
        capture_ctx = extract_capture_context(state)
        statuses: list[str] = []
        any_orders = False
        total_sent = 0
        for run in runs:
            st, sent, _detail = execute_battle_orders(
                self.gateway,
                run,
                now_ms,
                cfg,
                order_guard=self.order_guard,
                logged_rounds=self._logged_rounds,
                notify=self.notify,
                city_fallback=self.city_id,
                capture_ctx=capture_ctx,
            )
            statuses.append(st)
            total_sent += sent
            if st in ("orders_sent", "waiting_round"):
                any_orders = True

        if any_orders or total_sent > 0:
            self._next_wait_s = 3.0
            return "orders_sent" if total_sent > 0 else statuses[0]
        if any(s == "battle_finished" for s in statuses):
            self._next_wait_s = 3.0
            return "battle_finished"
        self._next_wait_s = 5.0
        return statuses[0]
