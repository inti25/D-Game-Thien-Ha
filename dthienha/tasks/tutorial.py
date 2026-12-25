"""Tác vụ tự động **Hành trình Tân thủ** (`TutorialTask`).

Bao phủ đồng thời trên **Thành trì** chính:
- Hướng dẫn nhập thành (`POST /api/missions/welcome`)
- Chuỗi 61 nhiệm vụ tuần tự (`01`, `01A`, `02` → `60` qua `POST /api/missions/tutorial`)
- 4 **Mốc Phồn vinh Tân thủ** (`beginner-court`, `beginner-homes`, `beginner-depot`,
  `beginner-transport` qua `POST /api/missions/claim`)

Rào cản an toàn theo ADR 0019:
- Tuyệt đối không dùng Coin tăng tốc (`speed-build`) hay mua vật phẩm ngoài `01A`.
- Nếu `01A` thiếu 50 Coin: chỉ tạm chờ (không tự nhận Quà Đăng nhập 7 ngày hay Quà Mở server).
- Nếu đầy ngân khố Vàng chặn nhận thưởng (`canClaim == False`): ưu tiên nâng *Vật Tư Khố*, ngược lại chờ.
- Nếu Sảnh Chờ đầy 3 tướng hoặc còn tin chiêu hiền dang dở ở bước `14`: tạm dừng chờ (không tự hủy/sa thải).
- Nếu khu đất bị kẹt không còn hướng mở hợp lệ ở `30`/`60`: tạm dừng chờ (không tự dùng *Dời Thành Lệnh*).
"""

import logging
import math
from typing import Any, Callable, Optional, Union

from ..battle import BattleMonitorTask, BattleTacticsConfig, OrderGuard, get_active_campaign_runs
from ..catalog import (
    BEGINNER_MILESTONES,
    BUILDING_LABELS,
    GEAR_LABELS,
    MAX_RESEARCH_QUEUE,
    MINE_RESOURCE_TYPES,
    RESOURCE_LABELS,
    TECH_LABELS,
    TROOP_MAIN_GEAR_TYPE,
    TUTORIAL_BUILDING_ROADMAP,
    TUTORIAL_CHAPTER_LABELS,
    TUTORIAL_QUIZ_ANSWERS,
    TUTORIAL_STEP_ORDER,
    TUTORIAL_STEPS,
    calc_officer_capacity,
    calc_recruit_max,
    calc_research_gold,
    calc_train_morale,
)
from ..gateway import DThienHaGateway, GatewayError, SessionExpiredError
from ..military import (
    equip_army_gear,
    recruit_troops,
    resolve_officer_status,
    save_army,
)
from ..profile import TutorialProfile
from ..world_mines import count_expand_3x3_room, find_nearby_mines
from .base import is_army_combat_ready, now_ms_from_state
from .craft import collect_city_gear_state, start_craft_order
from .thao_phat import build_launch_option

logger = logging.getLogger("dthienha.tasks.tutorial")

_ECONOMY_FALLBACK_TECHS: tuple[str, ...] = (
    "construction",
    "farming",
    "quarrying",
    "metalworking",
    "storage",
    "housing",
)
_MIN_IDLE_POP_FLOOR = 50
_MIN_IDLE_POP_RATIO = 0.25
_MAX_AUTO_MINING_CREWS = 12
_TARGET_STARTER_TROOPS = 150
_POP_TARGET_CH3 = 1250
_POP_TARGET_CH6 = 1400
_NODE_STRIDE = 65536
_STARTER_ARMOR_ID = "gear:armor:1"
_STARTER_UNIT_ID = "infantry_1"
_TAX_STEPS = frozenset({"07", "08"})
_POP_PUSH_STEPS = frozenset({"27", "59"})
_EXPAND_STEPS = frozenset({"30", "60"})
_STEP_ORDER_INDEX: dict[str, int] = {sid: idx for idx, sid in enumerate(TUTORIAL_STEP_ORDER)}


def _safe_float(val: Any) -> Optional[float]:
    try:
        return float(val or 0)
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any) -> Optional[int]:
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _format_res_amounts(pairs: list[tuple[str, float]]) -> str:
    parts: list[str] = []
    for k, v in pairs:
        if v > 0:
            parts.append(f"{int(math.ceil(v)):,} {RESOURCE_LABELS.get(k, k)}")
    return ", ".join(parts)


def _can_afford_cost(resources: dict[str, Any], cost: dict[str, Any], *, grain_reserve: float = 0.0) -> bool:
    for res_key, amount in (cost or {}).items():
        need = _safe_float(amount)
        if need is None:
            continue
        if res_key == "grain":
            need += float(grain_reserve or 0)
        if float(resources.get(res_key) or 0) < need:
            return False
    return True


def _shortage_text(shortage: dict[str, Any]) -> str:
    pairs = [(k, v) for k, raw in (shortage or {}).items() if (v := _safe_float(raw)) is not None and v > 0]
    return _format_res_amounts(pairs)


def _format_cost_shortfall(resources: dict[str, Any], cost: dict[str, Any], *, grain_reserve: float = 0.0) -> str:
    pairs: list[tuple[str, float]] = []
    for k, raw in (cost or {}).items():
        need = _safe_float(raw)
        if need is None:
            continue
        if k == "grain":
            need += float(grain_reserve or 0)
        diff = need - float(resources.get(k) or 0)
        if diff > 0:
            pairs.append((k, diff))
    return _format_res_amounts(pairs)


def _extract_coin(state: dict[str, Any]) -> int:
    lord = state.get("lord") if isinstance(state.get("lord"), dict) else {}
    if lord.get("coin") is not None:
        val = _safe_int(lord.get("coin"))
        if val is not None:
            return val
    funds = lord.get("funds") if isinstance(lord.get("funds"), dict) else {}
    coin_val = _safe_int(funds.get("coin")) or 0
    dcoin_val = _safe_int(funds.get("dcoin")) or 0
    return coin_val + dcoin_val


def _build_slots_for_city(city: dict[str, Any], services: Optional[dict[str, Any]] = None) -> int:
    gov = (services or {}).get("governance") if isinstance(services, dict) else None
    if isinstance(gov, dict) and gov.get("slots") is not None:
        slots = _safe_int(gov.get("slots"))
        if slots is not None and slots >= 1:
            return slots
    if city.get("buildPassActive"):
        return 3
    level = int(city.get("level") or 1)
    return 2 if level >= 2 else 1


def _find_core_building(city: dict[str, Any], btype: str, copy_num: int = 1) -> Optional[dict[str, Any]]:
    for b in city.get("buildings") or []:
        if isinstance(b, dict) and b.get("type") == btype and int(b.get("copy") or 1) == int(copy_num):
            return b
    return None


def _effective_building_level(city: dict[str, Any], btype: str, copy_num: int = 1) -> int:
    entry = _find_core_building(city, btype, copy_num)
    if entry is None:
        return 0
    lv = int(entry.get("level") or 0)
    for w in city.get("works") or []:
        if isinstance(w, dict) and w.get("type") == btype and int(w.get("copy") or 1) == copy_num:
            lv = max(lv, int(w.get("target") or (lv + 1)))
    for q in city.get("queued") or []:
        if isinstance(q, dict) and q.get("type") == btype and int(q.get("copy") or 1) == copy_num:
            lv = max(lv, int(q.get("target") or (lv + 1)))
    return lv


def _is_building_in_progress(city: dict[str, Any], btype: str, copy_num: int = 1) -> bool:
    for item in (*(city.get("works") or []), *(city.get("queued") or [])):
        if isinstance(item, dict) and item.get("type") == btype and int(item.get("copy") or 1) == copy_num:
            return True
    return False


def _pick_best_expand_plot(plots: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    valid = [p for p in (plots or []) if isinstance(p, dict) and p.get("origin") is not None]
    if not valid:
        return None
    if len(valid) == 1:
        return valid[0]
    scored = []
    for idx, p in enumerate(valid):
        origin = _safe_int(p.get("origin"))
        raw_x = p.get("x")
        raw_y = p.get("y")
        try:
            if raw_x is not None and raw_y is not None:
                px, py = int(raw_x), int(raw_y)
            elif origin is not None and origin >= 0:
                px, py = origin % _NODE_STRIDE, origin // _NODE_STRIDE
            else:
                px, py = 0, 0
            score = count_expand_3x3_room(px, py)
        except (TypeError, ValueError):
            score = 0
        scored.append((-score, idx, p))
    scored.sort(key=lambda item: (item[0], item[1]))
    return scored[0][2]


def _check_entries(row: dict[str, Any]) -> list[tuple[str, float, float]]:
    out: list[tuple[str, float, float]] = []
    for item in row.get("check") or []:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        try:
            out.append((str(item[0]), float(item[1] or 0), float(item[2] or 0)))
        except (TypeError, ValueError):
            continue
    return out


def _primary_officer_score(officer: dict[str, Any], kind: str) -> tuple[int, int, int]:
    stats = officer.get("stats") if isinstance(officer.get("stats"), dict) else {}
    if kind == "Văn":
        key_val = int(stats.get("politics") or officer.get("politics") or stats.get("intel") or 0)
    else:
        key_val = int(stats.get("command") or stats.get("lead") or officer.get("command") or stats.get("might") or 0)
    if key_val == 0 and any(officer.get(k) is not None for k in ("a", "b", "c")):
        key_val = int(officer.get("a") or 0) + int(officer.get("b") or 0) + int(officer.get("c") or 0)
    lv = int(officer.get("level") or 1)
    quality = int(officer.get("quality") or 0)
    return (key_val, quality, lv)


def _army_unit_groups(army: dict[str, Any]) -> list[dict[str, Any]]:
    groups = army.get("groups") or army.get("lines") or []
    return [g for g in groups if isinstance(g, dict)]


def _army_total_troops(army: dict[str, Any]) -> int:
    if army.get("units") is not None:
        try:
            return int(army.get("units") or 0)
        except (TypeError, ValueError):
            pass
    total = 0
    for g in _army_unit_groups(army):
        total += int(g.get("count") or 0)
    return total


def _main_gear_id_for_kind(kind: str, gear_stock: dict[str, Any]) -> Optional[str]:
    gtype = TROOP_MAIN_GEAR_TYPE.get(kind)
    if not gtype:
        return None
    if gtype == "core":
        return "gear:core:1" if int(gear_stock.get("gear:core:1") or 0) > 0 else None
    for tier in range(5, 0, -1):
        gid = f"gear:{gtype}:{tier}"
        if int(gear_stock.get(gid) or 0) > 0:
            return gid
    return None


def summarize_tutorial_state(state: dict[str, Any]) -> dict[str, Any]:
    """Trích xuất tóm tắt tiến độ **Hành trình Tân thủ** và **Mốc Phồn vinh Tân thủ** từ `state`."""
    missions = ((state.get("services") or {}).get("missions")) or {}
    tut = missions.get("tutorial") if isinstance(missions.get("tutorial"), dict) else {}
    if not tut:
        return {
            "available": False,
            "completed": 0,
            "total": len(TUTORIAL_STEP_ORDER),
            "done": False,
            "current": "",
            "current_title": "",
            "chapter": 0,
            "chapter_label": "",
            "group": "",
            "ready": 0,
            "can_claim": False,
            "can_skip": False,
            "locked": False,
            "shortage": {},
            "welcome": False,
            "beginner_ready": 0,
            "skipped_01": False,
        }

    rows = tut.get("rows") if isinstance(tut.get("rows"), dict) else {}
    skipped_01 = bool(((rows.get("01") or {}).get("skipped")))
    total = max(1, len(TUTORIAL_STEP_ORDER) - (1 if skipped_01 else 0))
    completed = int(tut.get("completed") or 0)
    current = str(tut.get("current") or "").strip()
    done = not current
    row = rows.get(current) if current and isinstance(rows.get(current), dict) else {}
    meta = TUTORIAL_STEPS.get(current) or {}
    chapter = int(meta.get("chapter") or 0)
    chapter_label = (
        TUTORIAL_CHAPTER_LABELS[chapter - 1]
        if 1 <= chapter <= len(TUTORIAL_CHAPTER_LABELS)
        else ""
    )

    progress = missions.get("progress") if isinstance(missions.get("progress"), dict) else {}
    claims = missions.get("claims") if isinstance(missions.get("claims"), dict) else {}
    beginner_ready = sum(
        1
        for m in BEGINNER_MILESTONES
        if float(progress.get(m["id"]) or 0) >= float(m["level"]) and m["id"] not in claims
    )

    return {
        "available": True,
        "completed": completed,
        "total": total,
        "done": done,
        "current": current,
        "current_title": str(meta.get("title") or current),
        "chapter": chapter,
        "chapter_label": chapter_label,
        "group": str(meta.get("group") or ""),
        "ready": int(tut.get("ready") or 0),
        "can_claim": bool(row.get("canClaim")),
        "can_skip": bool(row.get("canSkip")),
        "locked": bool(row.get("locked")),
        "shortage": dict(row.get("shortage") or {}) if isinstance(row.get("shortage"), dict) else {},
        "welcome": bool(tut.get("welcome")),
        "beginner_ready": beginner_ready,
        "skipped_01": skipped_01,
    }


class TutorialTask:
    """Tác vụ nền tự động thực thi **Hành trình Tân thủ** trên **Thành trì** chính."""

    def __init__(
        self,
        gateway: DThienHaGateway,
        config: Union[TutorialProfile, Callable[[], TutorialProfile]],
        *,
        battle_config: Optional[Union[BattleTacticsConfig, Callable[[], BattleTacticsConfig]]] = None,
        order_guard: Optional[OrderGuard] = None,
        notify: Callable[[str], None] = print,
        status_cb: Optional[Callable[[str], None]] = None,
        progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    ):
        self.gateway = gateway
        self._config_src = config
        self._battle_config_src = battle_config
        self.order_guard = order_guard or OrderGuard()
        self.notify = notify
        self._status_cb = status_cb
        self._progress_cb = progress_cb
        self._last_progress_sig: Optional[tuple] = None
        self._waiting_reason: str = ""
        self._last_notices: dict[str, str] = {}
        self._next_wait_s: Optional[float] = None
        self._attempted_quiz: set[tuple[str, str]] = set()
        self._main_city_id: str = ""
        self._battle_monitor: Optional[BattleMonitorTask] = None

    @property
    def waiting_reason(self) -> str:
        return self._waiting_reason

    def suggested_wait_seconds(self) -> Optional[float]:
        return self._next_wait_s

    def _cfg(self) -> TutorialProfile:
        return self._config_src() if callable(self._config_src) else self._config_src

    def _battle_cfg(self) -> BattleTacticsConfig:
        if callable(self._battle_config_src):
            return self._battle_config_src()
        if isinstance(self._battle_config_src, BattleTacticsConfig):
            return self._battle_config_src
        return BattleTacticsConfig(formation="truy", tactic="balanced", target_mode="spread")

    def _set_waiting(self, reason: str) -> None:
        clean = str(reason or "").strip()
        if clean != self._waiting_reason:
            self._waiting_reason = clean
            if self._status_cb is not None:
                try:
                    self._status_cb(clean)
                except Exception:
                    pass

    def _emit_progress(self, state: dict[str, Any]) -> None:
        if self._progress_cb is None:
            return
        summary = summarize_tutorial_state(state)
        sig = (
            summary["available"],
            summary["completed"],
            summary["total"],
            summary["done"],
            summary["current"],
            summary["ready"],
            summary["can_claim"],
            summary["locked"],
        )
        if sig == self._last_progress_sig:
            return
        self._last_progress_sig = sig
        try:
            self._progress_cb(summary)
        except Exception:
            pass

    def _notify_once(self, key: str, msg: str) -> None:
        if self._last_notices.get(key) != msg:
            self._last_notices[key] = msg
            self.notify(msg)

    def _clear_notice(self, key: str) -> None:
        self._last_notices.pop(key, None)

    def _fetch_main_state(self) -> tuple[dict[str, Any], str]:
        state = self.gateway.get_state(city_id=self._main_city_id or None)
        city = state.get("city") or {}
        if city.get("main") is False:
            colonies = state.get("colonies") if isinstance(state.get("colonies"), dict) else {}
            main_obj = colonies.get("main") if isinstance(colonies.get("main"), dict) else {}
            main_id = str(main_obj.get("id") or "")
            if main_id:
                self._main_city_id = main_id
                state = self.gateway.get_state(city_id=main_id)
                city = state.get("city") or {}
        resolved_id = str(city.get("id") or self._main_city_id)
        if resolved_id and city.get("main") is not False:
            self._main_city_id = resolved_id
        return state, resolved_id

    def _soonest_pending_due_s(self, state: dict[str, Any], now_ms: int) -> Optional[float]:
        city = state.get("city") or {}
        services = state.get("services") or {}
        mil = services.get("military") or {}
        dues: list[int] = []
        for w in city.get("works") or []:
            if isinstance(w, dict) and w.get("due") is not None:
                val = _safe_int(w["due"])
                if val is not None:
                    dues.append(val)
        for r in services.get("research") or []:
            if isinstance(r, dict) and r.get("due") is not None:
                val = _safe_int(r["due"])
                if val is not None:
                    dues.append(val)
        for j in mil.get("jobs") or []:
            if isinstance(j, dict) and j.get("due") is not None:
                val = _safe_int(j["due"])
                if val is not None:
                    dues.append(val)
        for a in mil.get("armies") or []:
            if isinstance(a, dict) and a.get("trainingUntil") is not None:
                val = _safe_int(a["trainingUntil"])
                if val is not None:
                    dues.append(val)
        for h in state.get("harvests") or []:
            if isinstance(h, dict) and not h.get("delivered") and h.get("arrived") is not None:
                arr = _safe_int(h["arrived"])
                if arr is not None and arr > now_ms:
                    dues.append(arr)
        future = [d for d in dues if d > now_ms]
        if not future:
            return None
        return max(1.0, (min(future) - now_ms) / 1000.0)

    def _set_smart_wait(self, state: dict[str, Any], now_ms: int, fallback: float) -> None:
        due_s = self._soonest_pending_due_s(state, now_ms)
        if due_s is not None:
            self._next_wait_s = max(2.0, min(fallback, due_s + 2.0))
        else:
            self._next_wait_s = max(2.0, fallback)

    # ------------------------------------------------------------------
    # Nhận Mốc Phồn vinh Tân thủ & Welcome popup
    # ------------------------------------------------------------------

    def _handle_welcome(self, tut: dict[str, Any], main_id: str) -> bool:
        if not tut.get("welcome"):
            return False
        try:
            self.gateway.tutorial_welcome("finish", city_id=main_id or None)
            self.notify("🎓 Đã đóng hướng dẫn nhập thành.")
            return True
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self._notify_once("welcome_err", f"🎓 Chưa đóng được hướng dẫn nhập thành: {exc}")
            return False

    def _claim_beginner_milestones(self, missions: dict[str, Any], main_id: str) -> bool:
        progress = missions.get("progress") if isinstance(missions.get("progress"), dict) else {}
        claims = missions.get("claims") if isinstance(missions.get("claims"), dict) else {}
        claimed_any = False
        for m in BEGINNER_MILESTONES:
            mid = m["id"]
            if mid in claims:
                continue
            if float(progress.get(mid) or 0) < float(m["level"]):
                continue
            try:
                self.gateway.claim_mission(mid, city_id=main_id or None)
                self.notify(f"🎓 Đã nhận Mốc Phồn vinh Tân thủ: {m['label']} Lv.{m['level']} (+{m['prosperity']} Phồn vinh).")
                claimed_any = True
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self._notify_once(f"bm_{mid}", f"🎓 Chưa nhận được mốc {mid}: {exc}")
        return claimed_any

    # ------------------------------------------------------------------
    # Trắc nghiệm (15, 32, 35, 41, 48, 49)
    # ------------------------------------------------------------------

    def _handle_quiz(self, cur_id: str, main_id: str) -> str:
        candidates = TUTORIAL_QUIZ_ANSWERS.get(cur_id, ())
        last_err = ""
        for ans in candidates:
            if (cur_id, ans) in self._attempted_quiz:
                continue
            try:
                self.gateway.tutorial_action(cur_id, "answer", answer=ans, city_id=main_id or None)
                self._set_waiting("")
                self.notify(f"🎓 Bước {cur_id}: đã trả lời trắc nghiệm chính xác ({ans}).")
                self._next_wait_s = 2.0
                return "tutorial_quiz_answered"
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                last_err = str(exc)
                if exc.status == 400:
                    self._attempted_quiz.add((cur_id, ans))
                    continue
                self._set_waiting(f"Bước {cur_id}: lỗi gửi trắc nghiệm ({exc}).")
                return "tutorial_waiting"

        # Fallback riêng bước 49: xem 1 đạo Man tộc trên Sơn Hà Đồ
        if cur_id == "49":
            try:
                overview = self.gateway.get_map_overview(city_id=main_id or None)
                patrols = overview.get("patrols") or []
                first = next((p for p in patrols if isinstance(p, dict) and p.get("id")), None)
                if first is not None:
                    self.gateway.tutorial_action("49", "view", target=first["id"], city_id=main_id or None)
                    self._set_waiting("")
                    self.notify(f"🎓 Bước 49: đã xem đạo Man tộc ({first['id']}) trên Sơn Hà Đồ.")
                    self._next_wait_s = 2.0
                    return "tutorial_step_done"
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                last_err = str(exc)

        reason = f"Bước {cur_id}: không gửi được đáp án trắc nghiệm ({last_err or 'đã thử hết ứng viên'})."
        self._set_waiting(reason)
        self._notify_once(f"quiz_{cur_id}", f"🎓 {reason}")
        return "tutorial_waiting"

    # ------------------------------------------------------------------
    # Bước 01 (Thư đầu triều) & 01A (Gói 3 suất xây dựng)
    # ------------------------------------------------------------------

    def _handle_step_01_mail(self, main_id: str) -> str:
        try:
            mail_resp = self.gateway.get_mail("inbox")
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self._set_waiting(f"Bước 01: không đọc được Hòm thư ({exc}).")
            return "tutorial_waiting"

        messages = mail_resp.get("messages") or []
        claimed_cnt = 0
        for msg in messages:
            if not isinstance(msg, dict) or not msg.get("claimable"):
                continue
            mid = msg.get("id")
            if mid is None:
                continue
            try:
                self.gateway.claim_mail(int(mid))
                claimed_cnt += 1
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self._notify_once(f"mail_{mid}", f"🎓 Bước 01: chưa nhận được quà thư #{mid}: {exc}")

        if claimed_cnt > 0:
            self._set_waiting("")
            self.notify(f"🎓 Bước 01: đã nhận quà ở {claimed_cnt} thư đầu triều.")
            self._next_wait_s = 2.0
            return "tutorial_mail_claimed"

        reason = "Bước 01: chưa thấy thư đầu triều có quà để nhận."
        self._set_waiting(reason)
        self._notify_once("step_01_wait", f"🎓 {reason}")
        return "tutorial_waiting"

    def _handle_step_01a_build_pass(self, state: dict[str, Any], cfg: TutorialProfile, main_id: str) -> str:
        if not cfg.auto_build_pass:
            reason = "Bước 01A: đang tắt tùy chọn tự mua gói 3 suất xây (50 Coin)."
            self._set_waiting(reason)
            self._notify_once("01a_off", f"🎓 {reason}")
            return "tutorial_waiting_01a_disabled"

        coin = _extract_coin(state)
        if coin < 50:
            reason = f"Bước 01A: thiếu {50 - coin} Coin để mua gói 3 suất xây (chỉ chờ tích Coin, không tự nhận quà login/opening)."
            self._set_waiting(reason)
            self._notify_once("01a_coin", f"🎓 {reason}")
            return "tutorial_waiting_coin"

        gov = (state.get("services") or {}).get("governance") or {}
        build_until = _safe_int(gov.get("buildUntil")) or 0
        try:
            self.gateway.district_action(
                "build-pass",
                target="week",
                option=str(build_until),
                city_id=main_id or None,
            )
            self._set_waiting("")
            self._clear_notice("01a_coin")
            self.notify("🎓 Bước 01A: đã kích hoạt gói 3 suất xây (50 Coin, sẽ nhận hoàn 50 Coin).")
            self._next_wait_s = 2.0
            return "tutorial_build_pass_bought"
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            reason = f"Bước 01A: chưa mua được gói 3 suất xây ({exc})."
            self._set_waiting(reason)
            self._notify_once("01a_err", f"🎓 {reason}")
            return "tutorial_waiting"

    # ------------------------------------------------------------------
    # Khai thác mỏ (04, 05, 06, 16) & Thuế suất (07, 08)
    # ------------------------------------------------------------------

    def _pick_best_mine(
        self,
        city: dict[str, Any],
        resource_key: str,
        exclude_ids: set[int],
        main_id: str,
        *,
        max_probes: int = 8,
    ) -> Optional[dict[str, Any]]:
        cx = int(city.get("x") or 0)
        cy = int(city.get("y") or 0)
        candidates = find_nearby_mines(cx, cy, resource_key, sector_radius=1, exclude_node_ids=exclude_ids)
        if not candidates:
            return None
        for mine in candidates[:max_probes]:
            nid = int(mine["id"])
            try:
                info = self.gateway.get_mine_info(nid, city_id=main_id or None)
            except SessionExpiredError:
                raise
            except GatewayError:
                continue
            crews = int(info.get("crews") or 0)
            cap = int(info.get("capacity") or 999)
            if crews < cap:
                return mine
        return None

    def _active_harvest_node_ids(self, state: dict[str, Any]) -> set[int]:
        out: set[int] = set()
        for h in state.get("harvests") or []:
            if isinstance(h, dict) and not h.get("delivered") and h.get("node") is not None:
                try:
                    out.add(int(h["node"]))
                except (TypeError, ValueError):
                    pass
        return out

    def _dispatch_miners(
        self,
        state: dict[str, Any],
        resource_key: str,
        people: int,
        main_id: str,
        label_prefix: str,
        *,
        preserve_waiting: bool = False,
    ) -> bool:
        city = state.get("city") or {}
        avail = int(city.get("available") or 0)
        if avail < people or people <= 0:
            if not preserve_waiting:
                self._set_waiting(f"{label_prefix}: cần {people} dân nhàn rỗi (hiện có {avail}).")
            return False
        exclude = self._active_harvest_node_ids(state)
        mine = self._pick_best_mine(city, resource_key, exclude, main_id)
        if mine is None:
            if not preserve_waiting:
                self._set_waiting(
                    f"{label_prefix}: chưa tìm thấy mỏ {RESOURCE_LABELS.get(resource_key, resource_key)} trống gần Thành Chính."
                )
            return False
        try:
            self.gateway.start_harvest(int(mine["id"]), int(people), city_id=main_id or None)
            if not preserve_waiting:
                self._set_waiting("")
            self.notify(
                f"🎓 {label_prefix}: đã cử Đoàn khai thác {people} dân tới mỏ "
                f"{RESOURCE_LABELS.get(resource_key, resource_key)} ({mine['x']}, {mine['y']})."
            )
            self._next_wait_s = 3.0
            return True
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            if not preserve_waiting:
                self._set_waiting(f"{label_prefix}: lỗi cử dân khai thác ({exc}).")
            return False

    def _handle_mining_steps(self, state: dict[str, Any], cur_id: str, main_id: str) -> str:
        city = state.get("city") or {}
        now_ms = now_ms_from_state(state)
        if cur_id == "04":
            return "tutorial_mining_sent" if self._dispatch_miners(state, "wood", 10, main_id, "Bước 04") else "tutorial_waiting"
        if cur_id == "05":
            return "tutorial_mining_sent" if self._dispatch_miners(state, "grain", 5, main_id, "Bước 05") else "tutorial_waiting"
        if cur_id == "06":
            active = [
                h
                for h in (state.get("harvests") or [])
                if isinstance(h, dict) and not h.get("delivered") and h.get("recall_at") is None
            ]
            arrived = [h for h in active if h.get("arrived") is None or int(h.get("arrived") or 0) <= now_ms]
            if not arrived:
                if active:
                    soonest = min(int(h.get("arrived") or now_ms) for h in active)
                    rem_s = max(2.0, (soonest - now_ms) / 1000.0)
                    self._next_wait_s = min(30.0, rem_s + 1.0)
                    self._set_waiting("Bước 06: đang chờ Đoàn khai thác tới mỏ để điều chỉnh.")
                else:
                    # Nếu chưa có đoàn nào thì cử tạm 1 đoàn nhỏ
                    self._dispatch_miners(state, "wood", min(5, max(1, int(city.get("available") or 0))), main_id, "Bước 06")
                return "tutorial_waiting"
            crew = arrived[0]
            cmd = str(crew.get("command") or "")
            cur_ppl = int(crew.get("people") or 1)
            avail = int(city.get("available") or 0)
            new_ppl = cur_ppl + 1 if avail > 0 else max(1, cur_ppl - 1)
            if new_ppl == cur_ppl:
                new_ppl = max(0, cur_ppl - 1)
            try:
                self.gateway.adjust_harvest(cmd, new_ppl, city_id=main_id or None)
                self._set_waiting("")
                self.notify(f"🎓 Bước 06: đã điều chỉnh Đoàn khai thác ({cur_ppl} → {new_ppl} dân).")
                self._next_wait_s = 2.0
                return "tutorial_harvest_adjusted"
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self._set_waiting(f"Bước 06: chưa điều chỉnh được đoàn ({exc}).")
                return "tutorial_waiting"

        # Bước 16: khai thác đủ 4 loại
        tut = ((state.get("services") or {}).get("missions") or {}).get("tutorial") or {}
        done_mines = set(str(x) for x in (tut.get("mines") or []))
        active_items = {
            str(h.get("item") or "")
            for h in (state.get("harvests") or [])
            if isinstance(h, dict) and not h.get("delivered") and h.get("recall_at") is None
        }
        missing = [k for k in MINE_RESOURCE_TYPES if k not in done_mines and k not in active_items]
        if not missing:
            self._set_waiting("Bước 16: đang chờ các Đoàn khai thác đủ 4 loại cập nhật tiến độ.")
            return "tutorial_waiting"
        if self._dispatch_miners(state, missing[0], 1, main_id, "Bước 16"):
            return "tutorial_mining_sent"
        return "tutorial_waiting"

    def _set_tax_rate(self, target_rate: int, main_id: str, reason_log: str) -> bool:
        rate = max(0, min(100, (int(target_rate) // 10) * 10))
        try:
            self.gateway.district_action("tax-rate", target=str(rate), option="", city_id=main_id or None)
            self.notify(f"🎓 {reason_log}: thuế suất → {rate}%.")
            return True
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self._notify_once(f"tax_{rate}", f"🎓 Chưa đổi được thuế suất sang {rate}%: {exc}")
            return False

    def _handle_tax_steps(self, state: dict[str, Any], cur_id: str, main_id: str) -> str:
        gov = (state.get("services") or {}).get("governance") or {}
        cur_tax = int(gov.get("tax") or 0)
        next_tax = 20 if cur_tax == 10 else 10
        if self._set_tax_rate(next_tax, main_id, f"Bước {cur_id}"):
            self._set_waiting("")
            self._next_wait_s = 2.0
            return "tutorial_tax_changed"
        self._set_waiting(f"Bước {cur_id}: chưa đổi được thuế suất.")
        return "tutorial_waiting"

    # ------------------------------------------------------------------
    # Tướng & Chiêu hiền (11, 12, 13, 14)
    # ------------------------------------------------------------------

    def _acquire_officer(self, state: dict[str, Any], kind: str, cur_id: str, main_id: str) -> str:
        services = state.get("services") or {}
        bag = services.get("bagStock") if isinstance(services.get("bagStock"), dict) else {}
        card_id = "hero-card-officer-5" if kind == "Văn" else "hero-card-general-5"
        role_label = "Quan văn" if kind == "Văn" else "Võ tướng"

        if int(bag.get(card_id) or 0) > 0:
            try:
                self.gateway.use_inventory(card_id)
                self._set_waiting("")
                self.notify(f"🎓 Bước {cur_id}: đã mở thẻ Danh tướng {role_label} ({card_id}).")
                self._next_wait_s = 2.0
                return "tutorial_officer_card_used"
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                reason = f"Bước {cur_id}: chưa dùng được thẻ {card_id} ({exc})."
                self._set_waiting(reason)
                self._notify_once(f"card_{card_id}", f"🎓 {reason}")
                return "tutorial_waiting"

        halls = services.get("officerHalls") if isinstance(services.get("officerHalls"), dict) else {}
        if (halls.get(kind) or {}).get("full"):
            reason = f"Bước {cur_id}: phủ {role_label} đã đầy — không thể thuê thêm."
            self._set_waiting(reason)
            self._notify_once(f"hall_full_{kind}", f"🎓 {reason}")
            return "tutorial_waiting"

        gold = float((state.get("resources") or {}).get("gold") or 0)
        offers = [
            o
            for o in (services.get("offers") or [])
            if isinstance(o, dict) and not o.get("sold") and not o.get("master") and o.get("kind") == kind
        ]
        if offers:
            offers.sort(key=lambda o: float(o.get("price") or 0))
            best = offers[0]
            price = float(best.get("price") or 0)
            if gold < price:
                reason = f"Bước {cur_id}: thiếu {int(math.ceil(price - gold)):,} Vàng để thuê {role_label} thường."
                self._set_waiting(reason)
                return "tutorial_waiting"
            try:
                self.gateway.district_action("recruit", target=str(best["id"]), option="", city_id=main_id or None)
                self._set_waiting("")
                self.notify(f"🎓 Bước {cur_id}: đã thuê {role_label} thường từ Sảnh Chờ ({int(price):,} Vàng).")
                self._next_wait_s = 2.0
                return "tutorial_officer_recruited"
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self._set_waiting(f"Bước {cur_id}: chưa thuê được {role_label} ({exc}).")
                return "tutorial_waiting"

        reason = f"Bước {cur_id}: không có thẻ {role_label} và chưa có ứng viên phù hợp ở Sảnh Chờ."
        self._set_waiting(reason)
        return "tutorial_waiting"

    def _handle_officer_steps(self, state: dict[str, Any], cur_id: str, main_id: str) -> str:
        if cur_id == "11":
            return self._acquire_officer(state, "Văn", cur_id, main_id)
        if cur_id == "13":
            return self._acquire_officer(state, "Võ", cur_id, main_id)

        services = state.get("services") or {}
        if cur_id == "12":
            idle_civil = [
                o
                for o in (state.get("officers") or [])
                if isinstance(o, dict)
                and o.get("kind") == "Văn"
                and resolve_officer_status(o, services)[0] == "idle"
            ]
            if not idle_civil:
                return self._acquire_officer(state, "Văn", cur_id, main_id)
            idle_civil.sort(key=lambda o: _primary_officer_score(o, "Văn"), reverse=True)
            chosen = idle_civil[0]
            try:
                self.gateway.district_action("govern", target=str(chosen["id"]), option="", city_id=main_id or None)
                self._set_waiting("")
                self.notify(f"🎓 Bước 12: đã bổ nhiệm Thái thú {chosen.get('title') or chosen.get('name') or chosen['id']}.")
                self._next_wait_s = 2.0
                return "tutorial_governor_set"
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self._set_waiting(f"Bước 12: chưa bổ nhiệm được Thái thú ({exc}).")
                return "tutorial_waiting"

        # Bước 14: Chiêu hiền (không tự hủy tin dang dở hay sa thải tướng Sảnh Chờ)
        hall_count = services.get("hallCount") if isinstance(services.get("hallCount"), dict) else {}
        if hall_count and (int(hall_count.get("count") or 0) + int(hall_count.get("reserved") or 0)) >= int(hall_count.get("limit") or 3):
            reason = "Bước 14: Sảnh Chờ đã đầy 3 danh tướng — tạm dừng để tránh mất tướng của bạn."
            self._set_waiting(reason)
            self._notify_once("14_hall_full", f"🎓 {reason}")
            return "tutorial_waiting_hall_full"

        candidate = services.get("candidate")
        if isinstance(candidate, dict) and candidate.get("state") and candidate.get("state") != "hall":
            reason = "Bước 14: đang có tin chiêu hiền dang dở — tạm dừng chờ bạn xử lý."
            self._set_waiting(reason)
            self._notify_once("14_candidate", f"🎓 {reason}")
            return "tutorial_waiting_candidate"

        free_rumor = services.get("freeRumor")
        rumor = free_rumor if isinstance(free_rumor, dict) else (services.get("rumor") if isinstance(services.get("rumor"), dict) else {})
        bag = services.get("bagStock") if isinstance(services.get("bagStock"), dict) else {}
        if int(rumor.get("remaining") or 0) > 0:
            target = "rumor"
            label = "Tin đồn miễn phí"
        elif int(bag.get("bamboo") or 0) > 0:
            target = "bamboo"
            label = "Thẻ tre"
        else:
            reason = "Bước 14: hết lượt Tin đồn miễn phí và không còn Thẻ tre."
            self._set_waiting(reason)
            self._notify_once("14_no_item", f"🎓 {reason}")
            return "tutorial_waiting"

        try:
            self.gateway.district_action("seek", target=target, option="", city_id=main_id or None)
            self._set_waiting("")
            self.notify(f"🎓 Bước 14: đã dò tìm chiêu hiền bằng {label}.")
            self._next_wait_s = 2.0
            return "tutorial_seek_done"
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            reason = f"Bước 14: chưa thể chiêu hiền ({exc})."
            self._set_waiting(reason)
            self._notify_once("14_err", f"🎓 {reason}")
            return "tutorial_waiting"

    # ------------------------------------------------------------------
    # Khoa kỹ (33, 34)
    # ------------------------------------------------------------------

    def _handle_research_steps(self, state: dict[str, Any], cur_id: str, main_id: str) -> str:
        city = state.get("city") or {}
        services = state.get("services") or {}
        academies = sorted(
            [b for b in (city.get("buildings") or []) if isinstance(b, dict) and b.get("type") == "academy" and int(b.get("level") or 0) > 0],
            key=lambda b: (-int(b.get("level") or 0), int(b.get("copy") or 1)),
        )
        if not academies:
            self._set_waiting(f"Bước {cur_id}: cần xây Đại Học Điện trước khi nghiên cứu.")
            return "tutorial_waiting"

        tech_map = services.get("technology") or {}
        learned = services.get("learned") or tech_map
        research_list = list(services.get("research") or [])
        research_slots = int(services.get("researchSlots") or 1)
        active_non_queued = sum(1 for r in research_list if isinstance(r, dict) and not r.get("queued"))
        if cur_id == "33":
            subject = "logging"
        else:
            subject = next((s for s in _ECONOMY_FALLBACK_TECHS if int(learned.get(s) or 0) < 1), "construction")

        if any(r.get("subject") == subject for r in research_list if isinstance(r, dict)):
            self._set_waiting(f"Bước {cur_id}: đang nghiên cứu {TECH_LABELS.get(subject, subject)}.")
            return "tutorial_waiting"

        local_lv = int(tech_map.get(subject, 0) or 0)
        learned_lv = int(learned.get(subject, local_lv) or 0)
        if local_lv < learned_lv:
            self._set_waiting(f"Bước {cur_id}: đang chờ đồng bộ cấp khoa kỹ {TECH_LABELS.get(subject, subject)}.")
            return "tutorial_waiting"

        ac = academies[0]
        ac_copy = int(ac.get("copy") or 1)
        ac_level = int(ac.get("level") or 0)
        ac_research = sorted(
            [r for r in research_list if isinstance(r, dict) and not r.get("cityId") and int(r.get("academy") or 0) == ac_copy],
            key=lambda r: int(r.get("due") or 0),
        )
        has_active = any(not r.get("queued") for r in ac_research)
        if has_active and len(ac_research) > MAX_RESEARCH_QUEUE:
            self._set_waiting(f"Bước {cur_id}: hàng đợi Đại Học Điện đã đầy.")
            return "tutorial_waiting"
        if not has_active and active_non_queued >= research_slots:
            self._set_waiting(f"Bước {cur_id}: đã hết suất nghiên cứu đồng thời.")
            return "tutorial_waiting"

        next_lv = learned_lv + 1
        if next_lv > ac_level:
            self._set_waiting(f"Bước {cur_id}: cần nâng Đại Học Điện lên Lv.{next_lv} trước khi nghiên cứu {TECH_LABELS.get(subject, subject)}.")
            return "tutorial_waiting"
        gold_cost = calc_research_gold(subject, next_lv)
        gold_have = float((state.get("resources") or {}).get("gold") or 0)
        if gold_have < gold_cost:
            self._set_waiting(f"Bước {cur_id}: thiếu {int(math.ceil(gold_cost - gold_have)):,} Vàng để nghiên cứu {TECH_LABELS.get(subject, subject)} Lv.{next_lv}.")
            return "tutorial_waiting"

        if has_active and ac_research[-1].get("due") is not None:
            option = f"{ac_copy}~queue~{ac_research[-1]['due']}~v2~{next_lv}~{gold_cost}"
        else:
            option = f"{ac_copy}~v2~{next_lv}~{gold_cost}"

        try:
            self.gateway.district_action("research", target=subject, option=option, city_id=main_id or None)
            self._set_waiting("")
            self.notify(f"🎓 Bước {cur_id}: đã bắt đầu nghiên cứu {TECH_LABELS.get(subject, subject)} Lv.{next_lv}.")
            self._next_wait_s = 3.0
            return "tutorial_research_started"
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self._set_waiting(f"Bước {cur_id}: chưa nghiên cứu được {TECH_LABELS.get(subject, subject)} ({exc}).")
            return "tutorial_waiting"

    # ------------------------------------------------------------------
    # Chương V: Quân sự (42..47)
    # ------------------------------------------------------------------

    def _try_craft_armor(self, state: dict[str, Any], target_qty: int, cur_id: str, main_id: str) -> str:
        gear_info = collect_city_gear_state(state)
        armory_ws = next((w for w in gear_info["workshops"] if w["type"] == "armory"), None)
        if armory_ws is None:
            self._set_waiting(f"Bước {cur_id}: chưa có Xưởng Khôi Giáp.")
            return "tutorial_waiting"
        if armory_ws["active_job"] is not None:
            self._set_waiting(f"Bước {cur_id}: đang chế tạo tại Xưởng Khôi Giáp.")
            return "tutorial_waiting"
        qty = max(1, min(int(target_qty), int(armory_ws["max_batch"] or 1)))
        try:
            crafted = start_craft_order(self.gateway, main_id, state, _STARTER_ARMOR_ID, qty, reserve=None)
            self._set_waiting("")
            self.notify(f"🎓 Bước {cur_id}: đã chế tạo {crafted['quantity']} × {GEAR_LABELS[_STARTER_ARMOR_ID]}.")
            self._next_wait_s = 3.0
            return "tutorial_craft_started"
        except SessionExpiredError:
            raise
        except (GatewayError, ValueError) as exc:
            self._set_waiting(f"Bước {cur_id}: chưa chế tạo được Bì Giáp ({exc}).")
            return "tutorial_waiting"

    def _recruit_starter_infantry(
        self,
        state: dict[str, Any],
        need: int,
        b_copy: int,
        cur_id: str,
        main_id: str,
    ) -> str:
        city = state.get("city") or {}
        mil = (state.get("services") or {}).get("military") or {}
        unit_spec: Optional[dict[str, Any]] = None
        for entry in mil.get("availableUnits") or []:
            if isinstance(entry, dict) and int(entry.get("copy") or 1) == int(b_copy):
                for u in entry.get("units") or []:
                    if isinstance(u, dict) and str(u.get("id") or "") == _STARTER_UNIT_ID:
                        unit_spec = u
                        break
            if unit_spec is not None:
                break
        if unit_spec is None:
            for u in mil.get("unitCatalog") or []:
                if isinstance(u, dict) and str(u.get("id") or "") == _STARTER_UNIT_ID:
                    unit_spec = u
                    break
        if unit_spec is None:
            unit_spec = {"population": 1, "price": {"gold": 20}}

        avail_pop = int(city.get("available") or 0)
        gold = float((state.get("resources") or {}).get("gold") or 0)
        max_aff = calc_recruit_max(unit_spec, avail_pop, gold)
        qty = min(max(0, int(need)), max_aff)
        if qty <= 0:
            if avail_pop <= 0:
                self._set_waiting(f"Bước {cur_id}: chưa đủ dân nhàn rỗi để chiêu binh.")
            else:
                self._set_waiting(f"Bước {cur_id}: chưa đủ Vàng để chiêu binh Bộ binh bậc I.")
            return "tutorial_waiting"
        try:
            recruit_troops(self.gateway, main_id, _STARTER_UNIT_ID, qty, barracks_copy=b_copy)
            self._set_waiting("")
            self.notify(f"🎓 Bước {cur_id}: đã chiêu mộ {qty} Bộ binh bậc I.")
            self._next_wait_s = 2.0
            return "tutorial_recruited"
        except SessionExpiredError:
            raise
        except (GatewayError, ValueError) as exc:
            self._set_waiting(f"Bước {cur_id}: chưa chiêu mộ được Bộ binh ({exc}).")
            return "tutorial_waiting"

    def _select_starter_army(self, state: dict[str, Any]) -> Optional[dict[str, Any]]:
        armies = ((state.get("services") or {}).get("military") or {}).get("armies") or []
        valid = [a for a in armies if isinstance(a, dict) and a.get("id") and _army_total_troops(a) > 0]
        if not valid:
            return None
        valid.sort(key=lambda a: (0 if is_army_combat_ready(a) else 1, -_army_total_troops(a)))
        return valid[0]

    def _handle_military_steps(self, state: dict[str, Any], cur_id: str, row: dict[str, Any], main_id: str) -> str:
        city = state.get("city") or {}
        services = state.get("services") or {}
        mil = services.get("military") or {}
        gear_info = collect_city_gear_state(state)
        armor_stock = int(gear_info["stock_by_gear"].get(_STARTER_ARMOR_ID, 0))
        barracks = _find_core_building(city, "barracks", 1)
        b_copy = int(barracks.get("copy") or 1) if barracks else 1
        b_level = int(barracks.get("level") or 1) if barracks else 1

        if cur_id == "42":
            need_armor = max(1, _TARGET_STARTER_TROOPS - armor_stock)
            return self._try_craft_armor(state, need_armor, cur_id, main_id)

        if cur_id == "43":
            checks = _check_entries(row)
            cur_val, tgt_val = (checks[0][1], checks[0][2]) if checks else (0.0, float(_TARGET_STARTER_TROOPS))
            need = max(0, int(math.ceil(tgt_val - cur_val)))
            if need <= 0:
                return "tutorial_waiting"
            return self._recruit_starter_infantry(state, need, b_copy, cur_id, main_id)

        if cur_id == "44":
            existing = self._select_starter_army(state)
            if existing is not None:
                self._set_waiting("Bước 44: đã có Đội quân sẵn có — chờ máy chủ cập nhật.")
                return "tutorial_waiting"
            recruits = mil.get("recruits") or []
            inf_cnt = sum(
                int(r.get("count") or 0)
                for r in recruits
                if isinstance(r, dict)
                and (str(r.get("id") or "") == "infantry" or str(r.get("id") or "").startswith("infantry_"))
            )
            if inf_cnt <= 0:
                return self._recruit_starter_infantry(state, _TARGET_STARTER_TROOPS, b_copy, cur_id, main_id)
            idle_war = [
                o
                for o in (state.get("officers") or [])
                if isinstance(o, dict)
                and o.get("kind") == "Võ"
                and resolve_officer_status(o, services)[0] == "idle"
            ]
            if not idle_war:
                return self._acquire_officer(state, "Võ", cur_id, main_id)
            idle_war.sort(key=lambda o: _primary_officer_score(o, "Võ"), reverse=True)
            off = idle_war[0]
            leadership = int((services.get("technology") or {}).get("leadership") or 0)
            off_cap = calc_officer_capacity(int(off.get("level") or 1), leadership)
            assign_cnt = min(_TARGET_STARTER_TROOPS, inf_cnt, off_cap)
            try:
                save_army(
                    self.gateway,
                    main_id,
                    str(off["id"]),
                    None,
                    {"infantry": assign_cnt},
                    default_formation="truy",
                    default_tactic="balanced",
                )
                self._set_waiting("")
                self.notify(f"🎓 Bước 44: đã biên chế Đội quân với Võ tướng {off.get('title') or off.get('name') or off['id']}.")
                self._next_wait_s = 2.0
                return "tutorial_army_saved"
            except SessionExpiredError:
                raise
            except (GatewayError, ValueError) as exc:
                self._set_waiting(f"Bước 44: chưa biên chế được Đội quân ({exc}).")
                return "tutorial_waiting"

        army = self._select_starter_army(state)
        if army is None:
            self._set_waiting(f"Bước {cur_id}: chưa tìm thấy Đội quân nào tại Thành Chính.")
            return "tutorial_waiting"
        army_id = str(army["id"])

        if cur_id == "45":
            gear_stock = gear_info["stock_by_gear"]
            groups = _army_unit_groups(army)
            unit_gears: list[tuple[str, list[Optional[str]]]] = []
            for grp in groups:
                uid = str(grp.get("unit") or grp.get("id") or "")
                kind = str(grp.get("kind") or (uid.split("_", 1)[0] if "_" in uid else ""))
                cnt = int(grp.get("count") or 0)
                if not uid or cnt <= 0:
                    continue
                cur_gear = list(grp.get("gear") or [None, None, None])[:3]
                while len(cur_gear) < 3:
                    cur_gear.append(None)
                if cur_gear[0]:
                    continue
                chosen_gid = _main_gear_id_for_kind(kind, gear_stock)
                if chosen_gid and int(gear_stock.get(chosen_gid) or 0) >= cnt:
                    cur_gear[0] = chosen_gid
                    unit_gears.append((uid, cur_gear))
                elif kind == "infantry" and armor_stock < cnt:
                    return self._try_craft_armor(state, cnt - armor_stock, cur_id, main_id)
                elif chosen_gid:
                    cur_gear[0] = chosen_gid
                    unit_gears.append((uid, cur_gear))
            if not unit_gears:
                self._set_waiting("Bước 45: chưa đủ Quân giới chính trong kho để trang bị.")
                return "tutorial_waiting"
            try:
                equip_army_gear(self.gateway, main_id, army_id, unit_gears)
                self._set_waiting("")
                self.notify(f"🎓 Bước 45: đã trang bị Quân giới chính cho Đội quân {army_id}.")
                self._next_wait_s = 2.0
                return "tutorial_equipped"
            except SessionExpiredError:
                raise
            except (GatewayError, ValueError) as exc:
                self._set_waiting(f"Bước 45: chưa trang bị được Quân giới ({exc}).")
                return "tutorial_waiting"

        if cur_id == "46":
            jobs = mil.get("jobs") or []
            active_train_job = next((j for j in jobs if isinstance(j, dict) and str(j.get("army") or "") == army_id), None)
            if str(army.get("status") or "") == "training" or army.get("trainingUntil") is not None or active_train_job is not None:
                self._set_waiting("Bước 46: Đội quân đang luyện sĩ khí.")
                return "tutorial_waiting"
            cur_morale_f = float(army.get("morale") or 0)
            cur_morale = int(round(cur_morale_f))
            if cur_morale_f >= 60:
                self._set_waiting("Bước 46: sĩ khí đã đạt 60 — chờ máy chủ cập nhật.")
                return "tutorial_waiting"
            units = int(army.get("people") or _army_total_troops(army))
            quick_rem = int(army.get("quickTraining") or 0)
            quote = calc_train_morale(b_level, units, cur_morale, 60, quick_rem)
            grain_cost = float((quote or {}).get("grain") or 0)
            grain_have = float((state.get("resources") or {}).get("grain") or 0)
            if grain_cost > 0 and grain_have < grain_cost:
                self._set_waiting(f"Bước 46: thiếu {int(math.ceil(grain_cost - grain_have)):,} Lương để luyện sĩ khí mốc 60.")
                return "tutorial_waiting"
            quick_use = int((quote or {}).get("quick") or 0)
            try:
                self.gateway.district_action(
                    "train-army",
                    target=army_id,
                    option=f"{b_copy}~60~{b_level}~{quick_use}",
                    city_id=main_id or None,
                )
                self._set_waiting("")
                self.notify(f"🎓 Bước 46: đã gửi lệnh luyện sĩ khí mốc 60 cho Đội quân {army_id}.")
                self._next_wait_s = 3.0
                return "tutorial_training"
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self._set_waiting(f"Bước 46: chưa luyện được sĩ khí ({exc}).")
                return "tutorial_waiting"

        # Bước 47: Đánh Sơn tặc ải 1 & điều phối hiệp đấu dùng chung BattleMonitorTask + OrderGuard
        missions = services.get("missions") or {}
        active_runs = get_active_campaign_runs(missions)
        if active_runs:
            if self._battle_monitor is None:
                self._battle_monitor = BattleMonitorTask(
                    self.gateway,
                    self._battle_cfg(),
                    order_guard=self.order_guard,
                    notify=self.notify,
                )
            else:
                self._battle_monitor.config = self._battle_cfg()
            self._battle_monitor.run_step()
            self._set_waiting("Bước 47: đang giao chiến Thảo phạt Sơn tặc 1.")
            self._next_wait_s = 4.0
            return "tutorial_battle_active"

        if float(army.get("morale") or 0) < 60:
            self._set_waiting("Bước 47: đang chờ sĩ khí Đội quân đạt 60 trước khi xuất kích.")
            return "tutorial_waiting"
        if not is_army_combat_ready(army):
            self._set_waiting("Bước 47: Đội quân chưa sẵn sàng xuất kích.")
            return "tutorial_waiting"

        option_json = build_launch_option([army_id], "truy", "balanced", 1)
        try:
            self.gateway.district_action(
                "launch-campaign",
                target="grass-bandits",
                option=option_json,
                city_id=main_id or None,
            )
            self._set_waiting("")
            self.notify(f"🎓 Bước 47: đã xuất quân Thảo phạt Sơn tặc ải 1 (Đội quân {army_id}).")
            self._next_wait_s = 4.0
            return "tutorial_campaign_launched"
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self._set_waiting(f"Bước 47: chưa xuất quân được Sơn tặc 1 ({exc}).")
            return "tutorial_waiting"

    # ------------------------------------------------------------------
    # Nâng cấp công trình, xây đón đầu, bù Phồn vinh & Mở thành (30/60)
    # ------------------------------------------------------------------

    def _try_upgrade_building(
        self,
        state: dict[str, Any],
        btype: str,
        copy_num: int,
        main_id: str,
        note: str,
        *,
        reserve_cost: Optional[dict[str, float]] = None,
    ) -> Optional[str]:
        city = state.get("city") or {}
        if _is_building_in_progress(city, btype, copy_num):
            return None
        entry = _find_core_building(city, btype, copy_num)
        if entry is None:
            return None
        upgrade = entry.get("upgrade") if isinstance(entry.get("upgrade"), dict) else {}
        action = str(upgrade.get("action") or "upgrade")
        reason = str(upgrade.get("reason") or "")
        queueable = bool(upgrade.get("queueable"))
        cost = upgrade.get("cost") if isinstance(upgrade.get("cost"), dict) else {}
        grain_res = float(upgrade.get("reserve") or 0)
        resources = state.get("resources") or {}

        if action == "queue" or (reason and queueable):
            send_action = "queue"
        elif reason:
            return None
        else:
            send_action = "upgrade"

        # Kiểm tra đủ tài nguyên (+ dự trữ cho công trình của bước hiện tại nếu đang xây đón đầu)
        adj_res = dict(resources)
        if reserve_cost:
            for rk, rv in reserve_cost.items():
                adj_res[rk] = max(0.0, float(adj_res.get(rk) or 0) - float(rv or 0))
        if cost and not _can_afford_cost(adj_res, cost, grain_reserve=grain_res):
            return None

        try:
            self.gateway.construction(send_action, btype, copy_num, city_id=main_id or None)
            lbl = BUILDING_LABELS.get(btype, btype)
            target_lv = int(entry.get("level") or 0) + 1
            verb = "Xếp hàng nâng" if send_action == "queue" else "Khởi công nâng"
            self.notify(f"🎓 {note}: {verb} {lbl} #{copy_num} → Lv.{target_lv}.")
            self._next_wait_s = 3.0
            return "tutorial_building_started"
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self._notify_once(f"bld_{btype}_{copy_num}", f"🎓 Chưa nâng được {BUILDING_LABELS.get(btype, btype)} #{copy_num}: {exc}")
            return None

    def _try_prosperity_filler(self, state: dict[str, Any], main_id: str, cur_id: str) -> Optional[str]:
        city = state.get("city") or {}
        candidates: list[tuple[int, int, str, int]] = []
        for b in city.get("buildings") or []:
            if not isinstance(b, dict):
                continue
            btype = str(b.get("type") or "")
            copy_num = int(b.get("copy") or 1)
            if copy_num >= 101 or btype == "court":
                continue
            if _is_building_in_progress(city, btype, copy_num):
                continue
            upg = b.get("upgrade") if isinstance(b.get("upgrade"), dict) else {}
            if upg.get("reason") and not upg.get("queueable"):
                continue
            prio = 0 if (btype == "homes" and copy_num >= 2) else 1
            cost_sum = sum(float(v or 0) for v in (upg.get("cost") or {}).values())
            candidates.append((int(cost_sum), prio, btype, copy_num))
        candidates.sort()
        for _, _, btype, copy_num in candidates:
            res = self._try_upgrade_building(state, btype, copy_num, main_id, f"Bước {cur_id} (bù Phồn vinh)")
            if res is not None:
                return res
        return None

    def _handle_expand_step(
        self,
        state: dict[str, Any],
        cur_id: str,
        cfg: TutorialProfile,
        main_id: str,
    ) -> str:
        city = state.get("city") or {}
        if any(isinstance(w, dict) and w.get("action") == "expand" for w in (city.get("works") or [])):
            self._set_waiting(f"Bước {cur_id}: đang thi công mở rộng Thành Chính.")
            return "tutorial_waiting"

        expand = city.get("expand") if isinstance(city.get("expand"), dict) else {}
        plots = expand.get("plots") if isinstance(expand.get("plots"), list) else []

        if cur_id == "28":
            best = _pick_best_expand_plot(plots)
            if best is None:
                reason = "Bước 28: không còn hướng mở rộng 2×2 hợp lệ (tuyệt đối không tự dùng Dời Thành Lệnh)."
                self._set_waiting(reason)
                self._notify_once("28_no_plot", f"🎓 {reason}")
                return "tutorial_waiting_no_plot"
            try:
                self.gateway.tutorial_action("28", "view", target=int(best["origin"]), city_id=main_id or None)
                self._set_waiting("")
                self.notify(f"🎓 Bước 28: đã chọn hướng mở thành tối ưu ({best.get('direction') or best['origin']}).")
                self._next_wait_s = 2.0
                return "tutorial_expand_viewed"
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self._set_waiting(f"Bước 28: chưa chọn được hướng mở thành ({exc}).")
                return "tutorial_waiting"

        if not cfg.auto_expand:
            reason = f"Bước {cur_id}: đang tắt tùy chọn tự mở rộng thành."
            self._set_waiting(reason)
            self._notify_once(f"{cur_id}_off", f"🎓 {reason}")
            return "tutorial_waiting_expand_disabled"

        if not plots:
            reason = f"Bước {cur_id}: khu đất hiện tại kẹt hướng mở thành — vui lòng xử lý thủ công (không tự dùng Dời Thành Lệnh)."
            self._set_waiting(reason)
            self._notify_once(f"{cur_id}_no_plot", f"🎓 {reason}")
            return "tutorial_waiting_no_plot"

        checks = expand.get("checks") or []
        unmet = [str(c.get("label") or "") for c in checks if isinstance(c, dict) and not c.get("met")]
        if unmet:
            self._set_waiting(f"Bước {cur_id}: chưa đủ điều kiện mở thành ({', '.join(unmet[:3])}).")
            return "tutorial_waiting"

        cost = expand.get("cost") if isinstance(expand.get("cost"), dict) else {}
        reserve = float(expand.get("reserve") or 0)
        resources = state.get("resources") or {}
        if cost and not _can_afford_cost(resources, cost, grain_reserve=reserve):
            miss = _format_cost_shortfall(resources, cost, grain_reserve=reserve)
            self._set_waiting(f"Bước {cur_id}: đang tích lũy mở thành (thiếu {miss}).")
            return "tutorial_waiting"

        best = _pick_best_expand_plot(plots)
        if best is None:
            return "tutorial_waiting"
        try:
            self.gateway.construction(
                str(expand.get("action") or "expand"),
                str(expand.get("type") or "court"),
                int(expand.get("copy") or 1),
                city_id=main_id or None,
                origin=int(best["origin"]),
            )
            self._set_waiting("")
            self.notify(f"🎓 Bước {cur_id}: đã khởi công mở rộng Thành Chính theo hướng {best.get('direction') or best['origin']}.")
            self._next_wait_s = 5.0
            return "tutorial_expand_started"
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self._set_waiting(f"Bước {cur_id}: chưa khởi công mở thành được ({exc}).")
            return "tutorial_waiting"

    def _handle_building_and_lookahead(
        self,
        state: dict[str, Any],
        cur_id: str,
        row: dict[str, Any],
        main_id: str,
    ) -> Optional[str]:
        city = state.get("city") or {}
        resources = state.get("resources") or {}
        build_slots = _build_slots_for_city(city, state.get("services"))
        cur_chapter = int((TUTORIAL_STEPS.get(cur_id) or {}).get("chapter") or 0)
        cur_idx = _STEP_ORDER_INDEX.get(cur_id, -1)

        # 1. Xử lý công trình bắt buộc của bước hiện tại trước
        current_targets: list[tuple[str, int]] = []
        for ckey, cur_v, tgt_v in _check_entries(row):
            if ckey in BUILDING_LABELS and cur_v < tgt_v:
                current_targets.append((ckey, int(tgt_v)))

        reserve_cost: dict[str, float] = {}
        waiting_parts: list[str] = []
        all_current_in_progress = True
        for btype, tgt_lv in current_targets:
            if _effective_building_level(city, btype, 1) >= tgt_lv:
                continue
            started = self._try_upgrade_building(state, btype, 1, main_id, f"Bước {cur_id}")
            if started is not None:
                return started
            if not _is_building_in_progress(city, btype, 1):
                all_current_in_progress = False
                entry = _find_core_building(city, btype, 1)
                if entry:
                    upg = entry.get("upgrade") if isinstance(entry.get("upgrade"), dict) else {}
                    cost = upg.get("cost") if isinstance(upg.get("cost"), dict) else {}
                    for rk, rv in cost.items():
                        reserve_cost[rk] = reserve_cost.get(rk, 0.0) + float(rv or 0)
                    short = _format_cost_shortfall(resources, cost, grain_reserve=float(upg.get("reserve") or 0))
                    if short:
                        waiting_parts.append(f"{BUILDING_LABELS.get(btype, btype)} thiếu {short}")

        # 2. Xây đón đầu trong cùng chương khi công trình hiện tại đang thi công và còn suất xây trống
        active_works = len(city.get("works") or [])
        if cur_chapter > 0 and active_works < build_slots and current_targets and all_current_in_progress:
            for sid, btype, tgt_lv in TUTORIAL_BUILDING_ROADMAP:
                s_chapter = int((TUTORIAL_STEPS.get(sid) or {}).get("chapter") or 0)
                if s_chapter != cur_chapter:
                    continue
                if _STEP_ORDER_INDEX.get(sid, -1) <= cur_idx:
                    continue
                if _effective_building_level(city, btype, 1) >= tgt_lv:
                    continue
                started = self._try_upgrade_building(
                    state,
                    btype,
                    1,
                    main_id,
                    f"Đón đầu bước {sid}",
                    reserve_cost=reserve_cost or None,
                )
                if started is not None:
                    return started

        if waiting_parts:
            self._set_waiting(f"Bước {cur_id}: đang chờ tài nguyên ({'; '.join(waiting_parts[:2])}).")
            return "tutorial_waiting"
        return None

    # ------------------------------------------------------------------
    # Điều phối kinh tế tự động (auto_economy)
    # ------------------------------------------------------------------

    def _pick_economy_resource(self, state: dict[str, Any], cur_id: str) -> str:
        cur_chapter = int((TUTORIAL_STEPS.get(cur_id) or {}).get("chapter") or 1)
        flow = state.get("resourceFlow") if isinstance(state.get("resourceFlow"), dict) else {}
        grain_raw = flow.get("grain")
        grain_rate = _safe_float(grain_raw.get("rate") if isinstance(grain_raw, dict) else grain_raw)
        if grain_rate is not None and grain_rate < 0:
            return "grain"
        if cur_id in ("29", "30", "59", "60"):
            city = state.get("city") or {}
            expand = city.get("expand") if isinstance(city.get("expand"), dict) else {}
            cost = expand.get("cost") if isinstance(expand.get("cost"), dict) else {}
            g_need = float(cost.get("grain") or 0) + float(expand.get("reserve") or 0)
            if float((state.get("resources") or {}).get("grain") or 0) < g_need:
                return "grain"
        resources = state.get("resources") or {}
        city = state.get("city") or {}
        cur_idx = _STEP_ORDER_INDEX.get(cur_id, 0)
        for sid, btype, tgt_lv in TUTORIAL_BUILDING_ROADMAP:
            if _STEP_ORDER_INDEX.get(sid, -1) < cur_idx:
                continue
            if _effective_building_level(city, btype, 1) >= tgt_lv:
                continue
            entry = _find_core_building(city, btype, 1)
            cost = ((entry or {}).get("upgrade") or {}).get("cost") or {}
            deficits = [
                (float(v or 0) - float(resources.get(k) or 0), k)
                for k, v in cost.items()
                if k in MINE_RESOURCE_TYPES and float(v or 0) > float(resources.get(k) or 0)
            ]
            if deficits:
                deficits.sort(reverse=True)
                return deficits[0][1]
            break
        return "wood" if cur_chapter >= 3 else "grain"

    def _maybe_auto_economy(
        self,
        state: dict[str, Any],
        cur_id: str,
        cfg: TutorialProfile,
        main_id: str,
    ) -> bool:
        if not cfg.auto_economy:
            return False
        cur_idx = _STEP_ORDER_INDEX.get(cur_id, -1)
        idx_08 = _STEP_ORDER_INDEX.get("08", 8)
        if cur_idx <= idx_08:
            return False

        city = state.get("city") or {}
        gov = (state.get("services") or {}).get("governance") or {}
        cur_tax = int(gov.get("tax") or 0)
        people = int(city.get("people") or 0)
        need_pop_push = False
        if cur_id in _POP_PUSH_STEPS:
            pop_target = _POP_TARGET_CH6 if cur_id == "59" else _POP_TARGET_CH3
            if people < pop_target:
                need_pop_push = True

        if need_pop_push and cur_tax != 0:
            return self._set_tax_rate(0, main_id, f"Tự đẩy dân bước {cur_id}")
        if not need_pop_push and cur_tax != 10:
            return self._set_tax_rate(10, main_id, "Khôi phục thuế suất")

        # Điều phối dân rảnh ra mỏ (giữ tối thiểu max(50, 25% dân số))
        avail = int(city.get("available") or 0)
        min_idle = max(_MIN_IDLE_POP_FLOOR, int(people * _MIN_IDLE_POP_RATIO))
        surplus = avail - min_idle
        if surplus < 5:
            return False
        active_crews = [
            h
            for h in (state.get("harvests") or [])
            if isinstance(h, dict) and not h.get("delivered") and h.get("recall_at") is None
        ]
        if len(active_crews) >= _MAX_AUTO_MINING_CREWS:
            return False
        res_key = self._pick_economy_resource(state, cur_id)
        send_ppl = min(surplus, 50)
        return self._dispatch_miners(state, res_key, send_ppl, main_id, "Kinh tế tự động", preserve_waiting=True)

    # ------------------------------------------------------------------
    # Chu kỳ chính
    # ------------------------------------------------------------------

    def run_step(self) -> str:
        self._next_wait_s = None
        cfg = self._cfg()
        state, main_id = self._fetch_main_state()
        now_ms = now_ms_from_state(state)
        missions = ((state.get("services") or {}).get("missions")) or {}
        tut = missions.get("tutorial") if isinstance(missions.get("tutorial"), dict) else {}

        if not tut:
            self._set_waiting("Chưa đọc được dữ liệu Hành trình Tân thủ từ máy chủ.")
            self._next_wait_s = max(5.0, cfg.interval_seconds)
            return "tutorial_unavailable"

        self._emit_progress(state)

        # 1. Đóng hướng dẫn nhập thành nếu còn
        if self._handle_welcome(tut, main_id):
            self._next_wait_s = 2.0
            return "tutorial_welcome_closed"

        # 2. Tự nhận 4 Mốc Phồn vinh Tân thủ đã đạt
        if self._claim_beginner_milestones(missions, main_id):
            self._next_wait_s = 2.0
            return "tutorial_beginner_claimed"

        cur_id = str(tut.get("current") or "").strip()
        if not cur_id:
            self._set_waiting("")
            skipped_01 = bool(((tut.get("rows") or {}).get("01") or {}).get("skipped"))
            total_steps = len(TUTORIAL_STEP_ORDER) - (1 if skipped_01 else 0)
            done_steps = int(tut.get("completed") or total_steps)
            self._notify_once("completed", f"🎓 Chúc mừng! Tài khoản đã hoàn tất Hành trình Tân thủ ({done_steps}/{total_steps}).")
            return "tutorial_completed"

        rows = tut.get("rows") if isinstance(tut.get("rows"), dict) else {}
        row = rows.get(cur_id) if isinstance(rows.get(cur_id), dict) else {}

        # 3. Nếu đã đạt mục tiêu: nhận thưởng hoặc xử lý đầy ngân khố Vàng
        if row.get("done"):
            if row.get("canClaim"):
                try:
                    self.gateway.tutorial_action(cur_id, "claim", city_id=main_id or None)
                    self._set_waiting("")
                    self._clear_notice(f"gold_room_{cur_id}")
                    self.notify(f"🎓 Đã nhận thưởng bước {cur_id} ({(TUTORIAL_STEPS.get(cur_id) or {}).get('title', cur_id)}).")
                    self._next_wait_s = 2.0
                    return "tutorial_claimed"
                except SessionExpiredError:
                    raise
                except GatewayError as exc:
                    self._set_waiting(f"Bước {cur_id}: chưa nhận được thưởng ({exc}).")
                    return "tutorial_waiting"
            # Đầy ngân khố Vàng chặn nhận thưởng -> thử nâng Vật Tư Khố, không tiêu Vàng bừa bãi
            short_txt = _shortage_text(row.get("shortage") or {})
            started = self._try_upgrade_building(state, "depot", 1, main_id, f"Bước {cur_id} (nới kho Vàng)")
            if started is not None:
                self._set_waiting(f"Bước {cur_id}: ngân khố đầy ({short_txt}) — đang nâng Vật Tư Khố.")
                return started
            reason = f"Bước {cur_id}: ngân khố đầy chặn nhận thưởng — cần giải phóng {short_txt or 'chỗ trống kho'}."
            self._set_waiting(reason)
            self._notify_once(f"gold_room_{cur_id}", f"🎓 {reason}")
            self._set_smart_wait(state, now_ms, max(cfg.interval_seconds, 30.0))
            return "tutorial_waiting_gold_room"

        # 4. Bước 01 thiếu thư -> tự defer
        if cur_id == "01" and row.get("canSkip"):
            try:
                self.gateway.tutorial_action("01", "defer", city_id=main_id or None)
                self._set_waiting("")
                self.notify("🎓 Bước 01: thư đầu triều đã thiếu — đã chuyển sang bước kế tiếp.")
                self._next_wait_s = 2.0
                return "tutorial_deferred"
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self._set_waiting(f"Bước 01: chưa thể bỏ qua ({exc}).")
                return "tutorial_waiting"

        # 5. Đường tắt trắc nghiệm (15, 32, 35, 41, 48, 49)
        if cur_id in TUTORIAL_QUIZ_ANSWERS and not row.get("locked"):
            return self._handle_quiz(cur_id, main_id)

        # 6. Handler theo từng bước đặc thù
        res: Optional[str] = None
        if cur_id == "01":
            res = self._handle_step_01_mail(main_id)
        elif cur_id == "01A":
            res = self._handle_step_01a_build_pass(state, cfg, main_id)
        elif cur_id in ("04", "05", "06", "16"):
            res = self._handle_mining_steps(state, cur_id, main_id)
        elif cur_id in _TAX_STEPS:
            res = self._handle_tax_steps(state, cur_id, main_id)
        elif cur_id in ("11", "12", "13", "14"):
            res = self._handle_officer_steps(state, cur_id, main_id)
        elif cur_id in ("33", "34"):
            res = self._handle_research_steps(state, cur_id, main_id)
        elif cur_id in ("42", "43", "44", "45", "46", "47"):
            res = self._handle_military_steps(state, cur_id, row, main_id)
        elif cur_id in ("28", "30", "60"):
            res = self._handle_expand_step(state, cur_id, cfg, main_id)
        elif cur_id in ("26", "27", "59"):
            # Ưu tiên xây công trình yêu cầu của bước (vd Quan Phủ 20 ở 59) trước
            res = self._handle_building_and_lookahead(state, cur_id, row, main_id)
            if res is None:
                checks = _check_entries(row)
                city = state.get("city") or {}
                claims = missions.get("claims") if isinstance(missions.get("claims"), dict) else {}
                all_milestones_claimed = all(m["id"] in claims for m in BEGINNER_MILESTONES)
                main_buildings_met = all(
                    cur_v >= tgt_v for k, cur_v, tgt_v in checks if k in BUILDING_LABELS
                )
                needs_prosperity = any(k == "prosperity" and cur_v < tgt_v for k, cur_v, tgt_v in checks)
                needs_pop = any(k == "people" and cur_v < tgt_v for k, cur_v, tgt_v in checks)
                if needs_pop and int(((city.get("stats") or {}).get("peopleCap")) or 0) < next(
                    (tgt_v for k, _, tgt_v in checks if k == "people"), 0
                ):
                    res = self._try_upgrade_building(state, "homes", 1, main_id, f"Bước {cur_id} (tăng chỗ ở)")
                if res is None and needs_prosperity and all_milestones_claimed and main_buildings_met:
                    res = self._try_prosperity_filler(state, main_id, cur_id)
                if res is None:
                    self._set_waiting(f"Bước {cur_id}: đang chờ đạt mốc dân số / Phồn vinh.")
        elif cur_id == "29":
            self._set_waiting("Bước 29: đang tích lũy 6 giờ Lương dự trữ để mở Thành cấp 2.")
        elif cur_id == "31":
            city = state.get("city") or {}
            if row.get("locked") and not any(isinstance(w, dict) and w.get("action") == "expand" for w in (city.get("works") or [])):
                res = self._handle_expand_step(state, "30", cfg, main_id)
            else:
                self._set_waiting("Bước 31: đang chờ hoàn tất nâng Thành Chính cấp 2.")
        else:
            res = self._handle_building_and_lookahead(state, cur_id, row, main_id)

        # 7. Điều phối kinh tế tự động (không tranh với bước 04..08 đang thực thi)
        if res in (None, "tutorial_waiting"):
            if self._maybe_auto_economy(state, cur_id, cfg, main_id):
                self._next_wait_s = 3.0
                return "tutorial_economy_adjusted"

        if self._next_wait_s is None:
            self._set_smart_wait(state, now_ms, cfg.interval_seconds)
        return res or "tutorial_waiting"
