"""Tác vụ tự động Thảo phạt (ThaoPhatTask) cho D-Game: Thiên Hạ.

Khớp chính xác logic trong `play-ANGR2TOV.js`:
- Theo dõi trận đánh đang diễn ra (`missions.active` + `missions.additional`).
- Xác định pha `Xe(run, now_ms)`: `march` | `play` | `orders` | `wait` | `return` | `done`.
- Trong pha `orders`: gọi `GET /api/missions/campaign?scope=city&id=<command>`,
  giám sát quân ta/địch từng hiệp, focus-fire đội địch ít quân nhất, tự đổi trận hình
  khắc chế (`FORMATION_COUNTER`), dùng mưu kế Mưu sĩ khi đủ HP (>= 200), và gửi lệnh
  `POST /api/missions/campaign/order` (tối đa 1 lần / đội / hiệp).
- Chuẩn bị trước khi xuất quân:
  - Tự chiêu binh (`recruit-troops`) nếu bật `auto_recruit`.
  - Bắt buộc chọn tường minh danh sách đội quân (`army_ids`); tất cả đội đã chọn
    phải sẵn sàng và đạt `min_morale` trước khi xuất quân.
  - Tự luyện sĩ khí song song (`train-army`) cho các đội đã chọn chưa đạt `min_morale`
    (khi đã đạt `min_morale`, kể cả đang luyện dở trong thành, vẫn xuất quân ngay).
- Xuất quân (`launch-campaign`): option JSON `[army_ids, formation, tactic, stage_level]`
  hoặc `[army_ids, formation, tactic, stage_level, null, retreat_below]`.
"""

import json
import logging
from typing import Callable, Optional

from ..battle import (
    BattleTacticsConfig,
    OrderGuard,
    determine_campaign_phase,
    execute_battle_orders,
    format_launch_order,
    get_active_campaign_runs,
)
from ..catalog import (
    CAMPAIGN_CATALOG,
    MAX_CAMPAIGN_ARMIES,
    TARGET_MODES,
    allowed_campaign_stages,
    barracks_training_slots,
    calc_train_morale,
    effective_train_goal,
    resolve_auto_train_goal,
)
from ..gateway import DThienHaGateway, GatewayError, SessionExpiredError
from ..military import balance_selected_squads, refill_selected_squads
from .base import format_duration_s, is_army_combat_ready, now_ms_from_state

logger = logging.getLogger("dthienha.tasks.thao_phat")


def build_launch_option(
    army_ids: list[str],
    formation: str,
    tactic: str,
    stage_level: int,
    retreat_below: Optional[int] = None,
) -> str:
    """Đóng gói `option` JSON cho `launch-campaign` (khớp `play-ANGR2TOV.js` offset 811400+)."""
    arr: list = [list(army_ids), formation, tactic, int(stage_level)]
    if retreat_below is not None:
        arr.append(None)
        arr.append(int(retreat_below))
    return json.dumps(arr, separators=(",", ":"))


def _army_troops(army: dict) -> int:
    if army.get("units") is not None:
        return int(army.get("units") or 0)
    if army.get("troops") is not None:
        return int(army.get("troops") or 0)
    total = 0
    for g in (army.get("lines") or army.get("groups") or []):
        total += int(g.get("count") or 0)
    return total


def _army_title(army: dict) -> str:
    cmd = army.get("commander")
    if isinstance(cmd, dict) and cmd.get("title"):
        return str(cmd["title"])
    return str(army.get("officerTitle") or army.get("id") or "?")


def _foe_formation(foe: dict, battle: dict) -> str:
    fmt = foe.get("formation")
    if fmt:
        return str(fmt)
    rounds = battle.get("rounds") or []
    if rounds:
        last_used = (rounds[-1].get("used") or {}).get(str(foe.get("id") or "")) or {}
        if last_used.get("formation"):
            return str(last_used["formation"])
    return ""


class ThaoPhatTask:
    def __init__(
        self,
        gateway: DThienHaGateway,
        city_id: str = "",
        *,
        camp_id: str = "grass-bandits",
        stage_mode: str = "auto_next",
        stage_level: int = 1,
        army_ids: Optional[list[str]] = None,
        formation: str = "auto",
        tactic: str = "auto",
        plan: str = "",
        retreat_below: Optional[int] = None,
        min_morale: int = 20,
        auto_train_morale: bool = False,
        train_morale_goal: int = 60,
        auto_counter_formation: bool = True,
        use_advisor_plan: str = "",
        target_mode: str = "spread",
        order_guard: Optional[OrderGuard] = None,
        battle_config_getter: Optional[Callable[[], BattleTacticsConfig]] = None,
        auto_refill: bool = False,
        allow_partial_refill: bool = False,
        auto_balance: bool = False,
        refill_mode: str = "per_squad",
        refill_mode_getter: Optional[Callable[[], str]] = None,
        shared_targets: Optional[dict[str, int]] = None,
        shared_targets_getter: Optional[Callable[[], dict[str, int]]] = None,
        squad_targets: Optional[dict[str, dict[str, int]]] = None,
        squad_targets_getter: Optional[Callable[[], dict[str, dict[str, int]]]] = None,
        auto_recruit: bool = False,
        recruit_reserve_pop: int = 0,
        recruit_reserve_gold: int = 0,
        recruit_unit_id: str = "",
        recruit_target_count: int = 0,
        max_runs: int = 0,
        notify: Callable[[str], None] = print,
    ):
        self.gateway = gateway
        self.city_id = str(city_id or "")
        self.camp_id = camp_id if camp_id in CAMPAIGN_CATALOG else "grass-bandits"
        self.stage_mode = stage_mode if stage_mode in ("auto_next", "repeat_cleared", "fixed") else "auto_next"
        self.stage_level = max(1, int(stage_level))
        seen_aids: set[str] = set()
        clean_aids: list[str] = []
        for a in (army_ids or []):
            s = str(a).strip()
            if s and s not in seen_aids:
                seen_aids.add(s)
                clean_aids.append(s)
        self.army_ids = clean_aids
        self.formation = formation or "auto"
        self.tactic = tactic or "auto"
        self.plan = plan or ""
        self.retreat_below = None if retreat_below is None else int(retreat_below)
        self.min_morale = max(20, min(100, int(min_morale)))
        self.auto_train_morale = bool(auto_train_morale)
        self.train_morale_goal = train_morale_goal if train_morale_goal in (0, 60, 80, 100) else 60
        self.auto_counter_formation = bool(auto_counter_formation)
        self.use_advisor_plan = str(use_advisor_plan or "").strip()
        self.target_mode = target_mode if target_mode in TARGET_MODES else "spread"
        self.order_guard = order_guard if order_guard is not None else OrderGuard()
        self._battle_config_getter = battle_config_getter
        self.auto_refill = bool(auto_refill)
        self.allow_partial_refill = bool(allow_partial_refill)
        self.auto_balance = bool(auto_balance)
        self.refill_mode = str(refill_mode or "per_squad")
        self._refill_mode_getter = refill_mode_getter
        self.shared_targets: dict[str, int] = dict(shared_targets or {})
        self._shared_targets_getter = shared_targets_getter
        self.squad_targets: dict[str, dict[str, int]] = dict(squad_targets or {})
        self._squad_targets_getter = squad_targets_getter
        self.auto_recruit = bool(auto_recruit)
        self.recruit_reserve_pop = max(0, int(recruit_reserve_pop or 0))
        self.recruit_reserve_gold = max(0, int(recruit_reserve_gold or 0))
        self.recruit_unit_id = str(recruit_unit_id or "")
        self.recruit_target_count = max(0, int(recruit_target_count))
        self.max_runs = max(0, int(max_runs))
        self.notify = notify

        self.runs_completed: int = 0
        self._logged_rounds: set[tuple[str, int]] = set()
        self._last_active_cmd: Optional[str] = None
        self._next_wait_s: Optional[float] = None

    def _battle_config(self) -> BattleTacticsConfig:
        if self._battle_config_getter is not None:
            return self._battle_config_getter()
        return BattleTacticsConfig(
            target_mode=self.target_mode,
            auto_counter_formation=self.auto_counter_formation,
            formation=self.formation,
            tactic=self.tactic,
            use_advisor_plan=self.use_advisor_plan or self.plan,
            retreat_below=self.retreat_below,
        )

    def _current_squad_targets(self) -> dict[str, dict[str, int]]:
        if self._squad_targets_getter is not None:
            return self._squad_targets_getter() or {}
        return self.squad_targets

    def _current_refill_mode(self) -> str:
        if self._refill_mode_getter is not None:
            return str(self._refill_mode_getter() or "per_squad")
        return self.refill_mode

    def _current_shared_targets(self) -> dict[str, int]:
        if self._shared_targets_getter is not None:
            return self._shared_targets_getter() or {}
        return self.shared_targets

    def reset(self) -> None:
        self.order_guard.clear()
        self._logged_rounds.clear()
        self._last_active_cmd = None
        self._next_wait_s = None
        self.runs_completed = 0

    def suggested_wait_seconds(self) -> Optional[float]:
        return self._next_wait_s

    @property
    def effective_min_morale(self) -> int:
        return self.min_morale

    def _select_stage(self, missions: dict) -> Optional[int]:
        camps = missions.get("camps") or {}
        camp_info = camps.get(self.camp_id)
        if isinstance(camp_info, dict):
            unlocked = bool(camp_info.get("unlocked", True))
            if not unlocked:
                return None
            cleared = int(camp_info.get("cleared") or 0)
        else:
            victories = missions.get("victories") or []
            cleared = 1 if self.camp_id in victories else 0
            if self.camp_id != "grass-bandits" and cleared == 0:
                return None

        allowed = allowed_campaign_stages(cleared)
        if not allowed:
            return None
        if self.stage_mode == "auto_next":
            return max(allowed)
        if self.stage_mode == "repeat_cleared":
            return cleared if cleared in allowed else allowed[0]
        if self.stage_level in allowed:
            return self.stage_level
        return max(allowed)

    def _resolve_selected_armies(self, state: dict) -> tuple[list[dict], list[str]]:
        armies = ((state.get("services") or {}).get("military") or {}).get("armies") or []
        by_id = {str(a.get("id") or ""): a for a in armies if isinstance(a, dict)}
        found: list[dict] = []
        missing: list[str] = []
        for aid in self.army_ids[:MAX_CAMPAIGN_ARMIES]:
            if aid in by_id:
                found.append(by_id[aid])
            else:
                missing.append(aid)
        return found, missing

    def _evaluate_launch_readiness(self, state: dict) -> tuple[list[dict], list[str]]:
        if not self.army_ids:
            return [], ["Chưa chọn đội quân xuất kích — hãy tick ít nhất 1 đội trong danh sách."]
        found, missing = self._resolve_selected_armies(state)
        reasons: list[str] = []
        for mid in missing:
            reasons.append(f"không tìm thấy đội {mid}")
        for a in found:
            name = str(a.get("officerTitle") or a.get("id") or "?")
            morale_f = float(a.get("morale") or 0)
            if a.get("wounded"):
                reasons.append(f"{name} (tướng trọng thương)")
            elif a.get("missingCore"):
                reasons.append(f"{name} (thiếu Lõi Công thành xa)")
            elif morale_f < self.min_morale:
                reasons.append(f"{name} (sĩ khí {int(round(morale_f))}/{self.min_morale})")
            elif not is_army_combat_ready(a):
                reasons.append(f"{name} ({a.get('status') or 'chưa sẵn sàng'})")
        if reasons:
            return [], reasons
        return found, []

    def _select_armies(self, state: dict) -> list[dict]:
        ready, _ = self._evaluate_launch_readiness(state)
        return ready

    def _maybe_recruit(self, state: dict) -> bool:
        if not self.auto_recruit or not self.recruit_unit_id or self.recruit_target_count <= 0:
            return False
        city = state.get("city") or {}
        military = ((state.get("services") or {}).get("military")) or {}
        barracks = next(
            (b for b in (city.get("buildings") or []) if b.get("type") == "barracks" and int(b.get("level") or 0) > 0),
            None,
        )
        if not barracks:
            return False
        recruits = military.get("recruits") or []
        cur_count = 0
        for r in recruits:
            if str(r.get("id") or "") == self.recruit_unit_id:
                cur_count = int(r.get("count") or 0)
                break
        need = self.recruit_target_count - cur_count
        if need <= 0:
            return False
        available_pop = int(city.get("available") or 0)
        if available_pop <= 0:
            return False
        qty = min(need, available_pop)
        b_copy = int(barracks.get("copy") or 1)
        try:
            self.gateway.district_action(
                "recruit-troops",
                target=self.recruit_unit_id,
                option=f"{b_copy}~{qty}",
                city_id=self.city_id or str(city.get("id") or ""),
            )
            self.notify(f"Đã chiêu binh {qty:,} {self.recruit_unit_id} tại Binh Trường #{b_copy}.")
            return True
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self.notify(f"Không chiêu binh được: {exc}")
            return False

    def _check_and_train_morale(self, state: dict, now_ms: int) -> Optional[str]:
        """Kiểm tra & khởi chạy luyện sĩ khí song song cho các đội đã chọn dưới `min_morale`."""
        if not self.auto_train_morale or not self.army_ids:
            return None

        city = state.get("city") or {}
        military = ((state.get("services") or {}).get("military")) or {}
        target_armies, _missing = self._resolve_selected_armies(state)
        if not target_armies:
            return None

        min_m = self.min_morale
        desired_goal = resolve_auto_train_goal(self.train_morale_goal, min_m)
        jobs = list(military.get("jobs") or [])
        grain = float(((state.get("resources") or {}).get("grain")) or 0)
        slots_info = barracks_training_slots(city.get("buildings") or [], jobs)
        free_slots = slots_info["free"]
        nxt_slot = slots_info["next"]

        started_any = False
        training_dues: list[int] = []
        still_low = False

        for army in target_armies:
            aid = str(army.get("id") or "")
            morale_f = float(army.get("morale") or 0)
            morale = int(round(morale_f))
            status = str(army.get("status") or "")
            if morale_f >= min_m or morale >= 100:
                continue

            still_low = True
            if status == "training":
                due = army.get("trainingUntil")
                if due is None:
                    job = next((j for j in jobs if str(j.get("army") or "") == aid), None)
                    due = job.get("due") if job else None
                if due is not None:
                    training_dues.append(int(due))
                continue

            if army.get("wounded") or status != "idle" or not army.get("officerTitle") or int(army.get("units") or 0) <= 0:
                continue

            if free_slots <= 0 or nxt_slot is None:
                continue

            people = int(army.get("people") or army.get("units") or 0)
            if people <= 0:
                continue
            goal = effective_train_goal(nxt_slot["level"], morale, desired_goal)
            quick_rem = int(army.get("quickTraining") or 0)
            calc = calc_train_morale(nxt_slot["level"], people, morale, goal, quick_rem)
            if calc["rounds"] <= 0 or grain < calc["grain"]:
                continue

            option = f"{nxt_slot['school']}~{goal}~{nxt_slot['level']}~{calc['quick']}"
            goal_lbl = f"gói {goal}" if goal > 0 else "1 lượt"
            try:
                self.gateway.district_action(
                    "train-army",
                    target=aid,
                    option=option,
                    city_id=self.city_id or str(city.get("id") or ""),
                )
                self.notify(
                    f"Luyện sĩ khí đội {army.get('officerTitle')} ({morale} → {goal_lbl}, tối thiểu {min_m}, {calc['grain']} Lương)."
                )
                started_any = True
                grain -= calc["grain"]
                free_slots -= 1
                # Cập nhật danh sách suất nếu còn luyện nhiều đội trong 1 step
                if free_slots > 0:
                    refreshed = self.gateway.get_state(city_id=self.city_id or None)
                    r_city = refreshed.get("city") or {}
                    r_mil = ((refreshed.get("services") or {}).get("military")) or {}
                    slots_info = barracks_training_slots(r_city.get("buildings") or [], r_mil.get("jobs") or [])
                    free_slots = slots_info["free"]
                    nxt_slot = slots_info["next"]
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"Không luyện sĩ khí được cho {army.get('officerTitle')}: {exc}")

        if started_any:
            self._next_wait_s = 5.0
            return "training_morale"

        if still_low:
            if training_dues:
                soonest = min(training_dues)
                rem_s = max(2.0, (soonest - now_ms) / 1000.0)
                self._next_wait_s = min(rem_s + 1.0, 60.0)
                self.notify(f"Đang chờ luyện sĩ khí đạt tối thiểu {min_m} (sớm nhất còn {format_duration_s(rem_s)}).")
            else:
                self._next_wait_s = 15.0
            return "waiting_morale"
        return None

    def _resolve_advisor_plan(self, ally: dict, round_num: int) -> str:
        raw = self.use_advisor_plan or self.plan
        if not raw:
            return ""
        adv = ally.get("advisor")
        if not isinstance(adv, dict) or int(adv.get("hp") or 0) < ADVISOR_PLAN_HP_COST:
            return ""
        if raw == "auto":
            return "flood" if round_num == 1 else "ambush"
        return raw if raw in ADVISOR_PLANS else ""

    def _log_battle_report(self, run: dict) -> None:
        report = run.get("report")
        battle = run.get("battle") or {}
        if not isinstance(report, dict) and battle.get("won") is None:
            return
        won = battle.get("won") if battle.get("won") is not None else (report or {}).get("won")
        outcome = "THẮNG" if won else "THUA"
        level = run.get("level")
        camp_title = CAMPAIGN_CATALOG.get(str(run.get("camp") or ""), {}).get("title", run.get("camp"))
        rounds_cnt = len(battle.get("rounds") or [])
        self.notify(f"Kết quả Thảo phạt {camp_title} · Ải {level}: {outcome} sau {rounds_cnt} hiệp.")

    def _handle_active_run(self, run: dict, now_ms: int) -> str:
        phase = determine_campaign_phase(run, now_ms)

        if phase == "march":
            arrived = int(run.get("arrived") or now_ms)
            rem = max(2.0, (arrived - now_ms) / 1000.0)
            self._next_wait_s = min(rem + 1.0, 30.0)
            return f"marching ({format_duration_s(rem)})"

        if phase == "return":
            due = int(run.get("due") or now_ms)
            rem = max(2.0, (due - now_ms) / 1000.0)
            self._next_wait_s = min(rem + 1.0, 30.0)
            return f"returning ({format_duration_s(rem)})"

        if phase == "done":
            self._next_wait_s = 2.0
            return "done"

        status, sent_count, detail = execute_battle_orders(
            self.gateway,
            run,
            now_ms,
            self._battle_config(),
            order_guard=self.order_guard,
            logged_rounds=self._logged_rounds,
            notify=self.notify,
            city_fallback=self.city_id,
        )
        if status == "battle_finished":
            eff_run = detail["run"] if isinstance(detail.get("run"), dict) else run
            self._log_battle_report(eff_run)
            self.runs_completed += 1
            self._last_active_cmd = None
            self.notify(f"Trận Thảo phạt kết thúc (tổng hoàn thành: {self.runs_completed}).")
            self._next_wait_s = 3.0
            return "battle_finished"
        if status == "battle_poll_error":
            self._next_wait_s = 4.0
            return status
        if status == "orders_sent":
            self._next_wait_s = 3.0 if sent_count else 2.5
            return "orders_sent"
        self._next_wait_s = 2.5
        return status

    def run_step(self) -> str:
        self._next_wait_s = None
        state = self.gateway.get_state(city_id=self.city_id or None)
        city = state.get("city") or {}
        missions = ((state.get("services") or {}).get("missions")) or {}
        now_ms = now_ms_from_state(state)

        active_runs = get_active_campaign_runs(missions)
        campaign_runs = [r for r in active_runs if r.get("camp") in CAMPAIGN_CATALOG]

        if self._last_active_cmd and not any(str(r.get("command") or "") == self._last_active_cmd for r in campaign_runs):
            self.runs_completed += 1
            self.notify(f"Đoàn quân Thảo phạt đã trở về (tổng lượt: {self.runs_completed}).")
            self._last_active_cmd = None

        if campaign_runs:
            run = campaign_runs[0]
            self._last_active_cmd = str(run.get("command") or "")
            return self._handle_active_run(run, now_ms)

        if self.max_runs > 0 and self.runs_completed >= self.max_runs:
            self.notify(f"Đã hoàn thành đủ {self.runs_completed}/{self.max_runs} lượt Thảo phạt.")
            return "max_runs_reached"

        if not self.auto_refill and self._maybe_recruit(state):
            self._next_wait_s = 3.0
            return "recruited"

        if not self.army_ids:
            self.notify("Chưa chọn đội quân xuất kích — hãy tick ít nhất 1 đội trong danh sách.")
            self._next_wait_s = 25.0
            return "no_army_selected"

        # Bước 1: Tự san đều quân (chạy trước Tự bù quân & Luyện sĩ khí để tận dụng quân thừa và tránh bị khóa khi training)
        if self.auto_balance:
            try:
                bal_res = balance_selected_squads(
                    self.gateway,
                    self.city_id or str(city.get("id") or ""),
                    state,
                    self.army_ids,
                    notify=self.notify,
                )
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"Lỗi khi tự san đều quân: {exc}")
                self._next_wait_s = 15.0
                return "balance_failed"
            if bal_res["transfers"]:
                self._next_wait_s = 3.0
                return "balanced"
            if bal_res["waiting_training_dues"]:
                soonest = min(bal_res["waiting_training_dues"])
                rem_s = max(2.0, (soonest - now_ms) / 1000.0)
                self._next_wait_s = min(rem_s + 1.0, 60.0)
                self.notify(
                    f"Đang chờ luyện sĩ khí xong để san đều quân (sớm nhất còn {format_duration_s(rem_s)})."
                )
                return "waiting_balance"

        # Bước 2: Tự bù quân theo Định mức Biên chế (chạy sau San đều quân, trước Luyện sĩ khí)
        if self.auto_refill:
            targets = self._current_squad_targets()
            refill_mode = self._current_refill_mode()
            shared_targets = self._current_shared_targets()
            try:
                refill_res = refill_selected_squads(
                    self.gateway,
                    self.city_id or str(city.get("id") or ""),
                    state,
                    self.army_ids,
                    targets,
                    refill_mode=refill_mode,
                    shared_targets=shared_targets,
                    auto_recruit=self.auto_recruit,
                    reserve_pop=self.recruit_reserve_pop,
                    reserve_gold=self.recruit_reserve_gold,
                    notify=self.notify,
                )
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"Lỗi khi tự bù quân: {exc}")
                self._next_wait_s = 15.0
                return "refill_failed"
            if refill_res["refilled"] or refill_res["recruited"]:
                self._next_wait_s = 3.0
                return "refilled"
            if not refill_res["complete"]:
                reasons_txt = "; ".join(refill_res["unmet_reasons"]) or "chưa rõ nguyên nhân"
                if not self.allow_partial_refill:
                    dues = refill_res["waiting_training_dues"]
                    if dues:
                        rem_s = max(2.0, (min(dues) - now_ms) / 1000.0)
                        self._next_wait_s = min(rem_s + 1.0, 60.0)
                    else:
                        self._next_wait_s = 20.0
                    self.notify(f"Tạm chờ bù đủ Định mức Biên chế: {reasons_txt}.")
                    return "waiting_refill"
                self.notify(f"Cảnh báo: bù quân chưa đủ ({reasons_txt}), vẫn tiếp tục theo tùy chọn cho phép xuất quân thiếu.")

        train_status = self._check_and_train_morale(state, now_ms)
        if train_status is not None:
            return train_status

        stage = self._select_stage(missions)
        if stage is None:
            self.notify(f"Chiến dịch '{self.camp_id}' chưa được mở khóa.")
            self._next_wait_s = 60.0
            return "camp_locked"

        ready_armies, not_ready_reasons = self._evaluate_launch_readiness(state)
        if not_ready_reasons:
            self.notify(
                f"Chưa thể xuất quân (cần toàn bộ đội đã chọn sẵn sàng & sĩ khí >= {self.min_morale}): "
                + ", ".join(not_ready_reasons)
                + "."
            )
            self._next_wait_s = 25.0
            return "no_ready_army"

        chosen_ids = [str(a["id"]) for a in ready_armies]
        option_json = build_launch_option(
            chosen_ids,
            self.formation,
            self.tactic,
            stage,
            retreat_below=self.retreat_below,
        )
        camp_title = CAMPAIGN_CATALOG[self.camp_id]["title"]
        try:
            self.gateway.district_action(
                "launch-campaign",
                target=self.camp_id,
                option=option_json,
                city_id=self.city_id or str(city.get("id") or ""),
            )
            order_txt = format_launch_order(ready_armies, chosen_ids)
            self.notify(
                f"Đã xuất quân Thảo phạt {camp_title} · Ải {stage} ({len(chosen_ids)} đội, "
                f"thứ tự: {order_txt}, "
                f"trận: {self.formation}, khắc chế: {self.auto_counter_formation}, mưu kế: {self.use_advisor_plan or 'tắt'})."
            )
            self._next_wait_s = 4.0
            return "launched"
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self.notify(f"Không thể xuất quân Thảo phạt {camp_title} ải {stage}: {exc}")
            self._next_wait_s = 20.0
            return "launch_failed"
