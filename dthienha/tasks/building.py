"""Tác vụ tự động Xây dựng (BuildingTask) cho D-Game: Thiên Hạ.

Hỗ trợ:
- Công trình chính (`copy < 101`, từ `city.buildings`) và công trình ô đất phụ (`copy >= 101`, từ `city.quarter.plots`).
- Nâng cấp theo thứ tự ưu tiên hoặc nâng đồng đều (`even_upgrade`).
- Hàng đợi thi công (`queue`) khi `quote.queueable` được bật.
- Tự động tăng tốc (`speed-build`: `half` hoặc `hour`) khi còn >= `speedup_min_seconds` và đủ Coin.
- Tự động kích hoạt gói 3 suất xây (`build-pass`) nếu bật.
- Tự động An dân (`civic-aid`: `alms` / `prayer` / `ceremony`) khi dân nộ >= ngưỡng.
"""

import logging
import time
from typing import Callable, Optional

from ..catalog import BUILDING_LABELS, calc_civic_aid
from ..gateway import DThienHaGateway, GatewayError, SessionExpiredError
from ..profile import BuildingPlan
from .base import format_duration_s, now_ms_from_state

logger = logging.getLogger("dthienha.tasks.building")


class BuildingTask:
    def __init__(
        self,
        gateway: DThienHaGateway,
        city_id: str,
        plans: list[BuildingPlan],
        *,
        even_upgrade: bool = False,
        use_queue: bool = True,
        auto_speedup: bool = False,
        speedup_mode: str = "half",
        speedup_min_seconds: int = 3600,
        speedup_min_coin: int = 10,
        auto_build_pass: bool = False,
        auto_civic_aid: bool = False,
        civic_aid_id: str = "alms",
        civic_aid_anger_threshold: int = 20,
        notify: Callable[[str], None] = print,
        resource_cooldown: float = 60.0,
    ):
        self.gateway = gateway
        self.city_id = str(city_id or "")
        self.plans = list(plans)
        self.even_upgrade = bool(even_upgrade)
        self.use_queue = bool(use_queue)
        self.auto_speedup = bool(auto_speedup)
        self.speedup_mode = speedup_mode if speedup_mode in ("half", "hour") else "half"
        self.speedup_min_seconds = max(60, int(speedup_min_seconds))
        self.speedup_min_coin = max(0, int(speedup_min_coin))
        self.auto_build_pass = bool(auto_build_pass)
        self.auto_civic_aid = bool(auto_civic_aid)
        self.civic_aid_id = civic_aid_id if civic_aid_id in ("alms", "prayer", "ceremony") else "alms"
        self.civic_aid_anger_threshold = max(1, int(civic_aid_anger_threshold))
        self.notify = notify
        self.resource_cooldown = float(resource_cooldown)
        self._resource_cooldown_until: float = 0.0
        self._next_wait_s: Optional[float] = None
        self._build_pass_tried: bool = False

    def reset(self) -> None:
        self._resource_cooldown_until = 0.0
        self._next_wait_s = None
        self._build_pass_tried = False

    def suggested_wait_seconds(self) -> Optional[float]:
        return self._next_wait_s

    def _find_building_entry(self, state: dict, plan: BuildingPlan) -> tuple[Optional[dict], Optional[dict]]:
        """Tìm thông tin công trình (core hoặc quarter plot). Trả `(entry, plot_meta)`."""
        city = state.get("city") or {}
        plots = ((city.get("quarter") or {}).get("plots")) or []

        # Ưu tiên tìm trong city.buildings trước (cả công trình chính lẫn copy >= 101 vì server kèm sẵn `upgrade`).
        for b in city.get("buildings") or []:
            if b.get("type") == plan.type and int(b.get("copy") or 1) == plan.copy:
                if plan.copy >= 101:
                    plot_meta = dict(b)
                    if plot_meta.get("instance") is None or plot_meta.get("version") is None:
                        plot_id = plan.copy - 100
                        for p in plots:
                            if int(p.get("id") or 0) == plot_id:
                                plot_meta.setdefault("instance", p.get("instance"))
                                plot_meta.setdefault("version", p.get("version"))
                                if plot_meta.get("instance") is None:
                                    plot_meta["instance"] = p.get("instance")
                                if plot_meta.get("version") is None:
                                    plot_meta["version"] = p.get("version")
                                break
                    return b, plot_meta
                return b, None

        if plan.copy >= 101:
            plot_id = plan.copy - 100
            for p in plots:
                if int(p.get("id") or 0) == plot_id:
                    if p.get("type") and p.get("type") != plan.type:
                        return None, None
                    return p, p
        return None, None

    def _maybe_civic_aid(self, state: dict) -> bool:
        if not self.auto_civic_aid:
            return False
        city = state.get("city") or {}
        survival = city.get("survival") or {}
        anger = float(survival.get("anger") or 0)
        if anger < self.civic_aid_anger_threshold:
            return False
        people_cap = int(((city.get("stats") or {}).get("peopleCap")) or 0)
        city_id = str(city.get("id") or self.city_id)
        if not city_id or people_cap < 1:
            return False
        quote = calc_civic_aid(self.civic_aid_id, city_id, people_cap, anger)
        if not quote:
            return False
        resources = state.get("resources") or {}
        for res_key, cost in quote["charges"].items():
            if float(resources.get(res_key) or 0) < cost:
                return False
        try:
            self.gateway.district_action(
                "civic-aid",
                target=quote["id"],
                option=quote["option"],
                city_id=self.city_id or city_id,
            )
            self.notify(f"An dân ({quote['label']}) thành công — dân nộ {anger:.0f} → {quote['after']:.0f}.")
            return True
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self.notify(f"Không thể an dân ({quote['label']}): {exc}")
            return False

    def _maybe_speedup(self, state: dict, works: list[dict], now_ms: int) -> bool:
        if not self.auto_speedup or not works:
            return False
        coin = int((((state.get("lord") or {}).get("funds")) or {}).get("coin") or (state.get("lord") or {}).get("coin") or 0)
        if coin < self.speedup_min_coin or coin <= 0:
            return False

        for w in works:
            cmd = w.get("command")
            due = w.get("due")
            if not cmd or due is None:
                continue
            rem_s = (int(due) - now_ms) / 1000.0
            if rem_s < self.speedup_min_seconds:
                continue
            try:
                self.gateway.district_action(
                    "speed-build",
                    target=str(cmd),
                    option=f"{self.speedup_mode}~{due}",
                    city_id=self.city_id or None,
                )
                label = BUILDING_LABELS.get(str(w.get("type") or ""), str(w.get("type") or ""))
                self.notify(
                    f"Tăng tốc xây dựng ({self.speedup_mode}) cho {label} Lv.{w.get('target')} "
                    f"(còn {format_duration_s(rem_s)})."
                )
                return True
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"Tăng tốc xây dựng thất bại: {exc}")
                return False
        return False

    def _maybe_build_pass(self, state: dict) -> bool:
        if not self.auto_build_pass or self._build_pass_tried:
            return False
        city = state.get("city") or {}
        gov = (state.get("services") or {}).get("governance") or {}
        try:
            slots = int(gov.get("slots") or 0)
        except (TypeError, ValueError):
            slots = 0
        if slots >= 3 or city.get("buildPassActive"):
            return False
        try:
            build_until = int(gov.get("buildUntil") or 0)
        except (TypeError, ValueError):
            build_until = 0
        self._build_pass_tried = True
        try:
            self.gateway.district_action(
                "build-pass",
                target="week",
                option=str(build_until),
                city_id=self.city_id or None,
            )
            self.notify("Đã kích hoạt gói 3 suất xây dựng (build-pass).")
            return True
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self.notify(f"Không kích hoạt được build-pass: {exc}")
            return False

    def _can_afford(self, state: dict, cost: dict) -> bool:
        resources = state.get("resources") or {}
        for key, amount in (cost or {}).items():
            try:
                need = float(amount)
            except (TypeError, ValueError):
                continue
            if float(resources.get(key) or 0) < need:
                return False
        return True

    def run_step(self) -> str:
        self._next_wait_s = None
        enabled_plans = [p for p in self.plans if p.enabled]
        if not enabled_plans:
            return "all_buildings_completed"

        state = self.gateway.get_state(city_id=self.city_id or None)
        city = state.get("city") or {}
        resolved_city_id = str(city.get("id") or self.city_id)
        now_ms = now_ms_from_state(state)

        works = list(city.get("works") or [])
        queued = list(city.get("queued") or [])

        # An dân nếu dân nộ cao
        self._maybe_civic_aid(state)

        # Tăng tốc công trình đang xây nếu đủ điều kiện
        if self._maybe_speedup(state, works, now_ms):
            self._next_wait_s = 3.0
            return "sped_up"

        # Nếu có công trình đang chạy, tính thời gian còn lại ngắn nhất để ngủ hợp lý
        soonest_due_s: Optional[float] = None
        for w in works:
            due = w.get("due")
            if due is not None:
                rem = max(0.0, (int(due) - now_ms) / 1000.0)
                soonest_due_s = rem if soonest_due_s is None else min(soonest_due_s, rem)

        if self._resource_cooldown_until > time.time():
            rem_cd = self._resource_cooldown_until - time.time()
            self._next_wait_s = min(rem_cd, soonest_due_s) if soonest_due_s is not None else rem_cd
            return "waiting_resources"

        active_keys = {(str(w.get("type") or ""), int(w.get("copy") or 1)) for w in works}
        queued_keys = {(str(q.get("type") or ""), int(q.get("copy") or 1)) for q in queued}

        pending: list[tuple[int, int, BuildingPlan, dict, Optional[dict]]] = []
        any_incomplete = False

        for idx, plan in enumerate(enabled_plans):
            entry, plot_meta = self._find_building_entry(state, plan)
            if entry is None:
                continue
            cur_level = int(entry.get("level") or 0)
            key = (plan.type, plan.copy)
            effective_level = cur_level
            for w in works:
                if w.get("type") == plan.type and int(w.get("copy") or 1) == plan.copy:
                    effective_level = max(effective_level, int(w.get("target") or (cur_level + 1)))
            for q in queued:
                if q.get("type") == plan.type and int(q.get("copy") or 1) == plan.copy:
                    effective_level = max(effective_level, int(q.get("target") or (effective_level + 1)))

            if effective_level >= plan.target_level:
                continue
            any_incomplete = True

            if key in active_keys or key in queued_keys:
                continue
            pending.append((cur_level, idx, plan, entry, plot_meta))

        if not any_incomplete:
            self.notify(f"Thành {city.get('title') or resolved_city_id}: đã hoàn tất toàn bộ quy hoạch xây dựng.")
            return "all_buildings_completed"

        if not pending:
            self._next_wait_s = (soonest_due_s + 2.0) if soonest_due_s is not None else 20.0
            return "busy"

        if self.even_upgrade:
            pending.sort(key=lambda item: (item[0], item[1]))
        else:
            pending.sort(key=lambda item: item[1])

        tried_any_reason = False
        saw_resource_shortage = False

        for _, _, plan, entry, plot_meta in pending:
            upgrade = entry.get("upgrade") or {}
            action = str(upgrade.get("action") or "upgrade")
            reason = str(upgrade.get("reason") or "")
            queueable = bool(upgrade.get("queueable"))
            cost = upgrade.get("cost") or {}

            if action == "queue" or (reason and queueable and self.use_queue):
                if not self.use_queue:
                    tried_any_reason = True
                    continue
                send_action = "queue"
            elif reason:
                tried_any_reason = True
                low_reason = reason.lower()
                if any(kw in low_reason for kw in ("thiếu", "không đủ", "vật tư", "vàng", "lương", "gỗ", "đá", "kim loại")):
                    saw_resource_shortage = True
                elif "suất xây" in low_reason:
                    if self._maybe_build_pass(state):
                        self._next_wait_s = 2.0
                        return "build_pass_activated"
                continue
            else:
                send_action = "upgrade"

            if cost and not self._can_afford(state, cost):
                saw_resource_shortage = True
                tried_any_reason = True
                continue

            kwargs: dict = {"city_id": resolved_city_id or None}
            if plan.copy >= 101 and plot_meta is not None:
                kwargs["instance"] = plot_meta.get("instance")
                kwargs["version"] = plot_meta.get("version")

            try:
                self.gateway.construction(send_action, plan.type, plan.copy, **kwargs)
                target_lv = int(upgrade.get("target") or (int(entry.get("level") or 0) + 1))
                verb = "Xếp hàng nâng" if send_action == "queue" else "Khởi công nâng"
                self.notify(
                    f"[{city.get('title') or resolved_city_id}] {verb} {plan.label} → Lv.{target_lv}."
                )
                self._next_wait_s = 3.0
                return "queued" if send_action == "queue" else "upgrading"
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"Lỗi nâng cấp {plan.label}: {exc}")
                tried_any_reason = True
                continue

        if saw_resource_shortage:
            self._resource_cooldown_until = time.time() + self.resource_cooldown
            self._next_wait_s = (
                min(self.resource_cooldown, soonest_due_s + 2.0)
                if soonest_due_s is not None
                else self.resource_cooldown
            )
            return "waiting_resources"

        if tried_any_reason:
            self._next_wait_s = (soonest_due_s + 2.0) if soonest_due_s is not None else 20.0
            return "waiting"

        return "waiting"
