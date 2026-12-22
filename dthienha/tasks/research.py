"""Tác vụ tự động Nghiên cứu khoa kỹ (ResearchTask) cho D-Game: Thiên Hạ.

Khớp chính xác hàm `Jv` và `k1` trong `play-ANGR2TOV.js`:
- Endpoint: `POST /api/city/district` với `action: "research"`, `target: subject`.
- Format `option`:
  - Bắt đầu ngay: `f"{academy_copy}~v2~{next_level}~{gold}"`
  - Xếp hàng chờ: `f"{academy_copy}~queue~{last_due}~v2~{next_level}~{gold}"`
- Giới hạn tối đa 3 đề tài chờ cho mỗi Đại Học Điện (`len(academy_research) <= 3`).
- Khoa kỹ `encampment` chỉ được nghiên cứu tại Thành Chính (`city.main is not False`).
"""

import logging
import time
from typing import Callable, Optional

from ..catalog import MAX_RESEARCH_QUEUE, MAX_TECH_LEVEL, TECH_LABELS, calc_research_gold
from ..gateway import DThienHaGateway, GatewayError, SessionExpiredError
from ..profile import TechPlan
from .base import now_ms_from_state

logger = logging.getLogger("dthienha.tasks.research")


class ResearchTask:
    def __init__(
        self,
        gateway: DThienHaGateway,
        city_id: str,
        plans: list[TechPlan],
        *,
        even_research: bool = False,
        use_queue: bool = True,
        notify: Callable[[str], None] = print,
        resource_cooldown: float = 90.0,
    ):
        self.gateway = gateway
        self.city_id = str(city_id or "")
        self.plans = list(plans)
        self.even_research = bool(even_research)
        self.use_queue = bool(use_queue)
        self.notify = notify
        self.resource_cooldown = float(resource_cooldown)
        self._resource_cooldown_until: float = 0.0
        self._next_wait_s: Optional[float] = None

    def reset(self) -> None:
        self._resource_cooldown_until = 0.0
        self._next_wait_s = None

    def suggested_wait_seconds(self) -> Optional[float]:
        return self._next_wait_s

    def run_step(self) -> str:
        self._next_wait_s = None
        enabled_plans = [p for p in self.plans if p.enabled]
        if not enabled_plans:
            return "all_tech_completed"

        state = self.gateway.get_state(city_id=self.city_id or None)
        city = state.get("city") or {}
        services = state.get("services") or {}
        resources = state.get("resources") or {}
        now_ms = now_ms_from_state(state)

        academies = sorted(
            [b for b in (city.get("buildings") or []) if b.get("type") == "academy" and int(b.get("level") or 0) > 0],
            key=lambda b: (-int(b.get("level") or 0), int(b.get("copy") or 1)),
        )
        if not academies:
            self.notify(f"Thành {city.get('title') or self.city_id} chưa có Đại Học Điện.")
            self._next_wait_s = 60.0
            return "no_academy"

        tech_map = services.get("technology") or {}
        learned_map = services.get("learned") or {}
        research_list = list(services.get("research") or [])
        research_slots = int(services.get("researchSlots") or 1)
        is_main_city = city.get("main") is not False
        gold_have = float(resources.get("gold") or 0)
        city_label = str(city.get("title") or city.get("id") or self.city_id)

        # Thời gian đề tài đang chạy sớm nhất
        soonest_due_s: Optional[float] = None
        for item in research_list:
            due = item.get("due")
            if due is not None and not item.get("queued"):
                rem = max(0.0, (int(due) - now_ms) / 1000.0)
                soonest_due_s = rem if soonest_due_s is None else min(soonest_due_s, rem)

        if self._resource_cooldown_until > time.time():
            rem_cd = self._resource_cooldown_until - time.time()
            self._next_wait_s = min(rem_cd, soonest_due_s + 2.0) if soonest_due_s is not None else rem_cd
            return "waiting_gold"

        active_non_queued = sum(1 for r in research_list if not r.get("queued"))

        # Kiểm tra xem có đề tài nào chưa đạt target_level không
        incomplete: list[tuple[int, int, TechPlan]] = []
        for idx, plan in enumerate(enabled_plans):
            if plan.subject == "encampment" and not is_main_city:
                continue
            cur_lv = int(learned_map.get(plan.subject, tech_map.get(plan.subject, 0)) or 0)
            queued_levels = [
                int(r.get("level") or 0) for r in research_list if r.get("subject") == plan.subject
            ]
            effective_lv = max([cur_lv, *queued_levels])
            if effective_lv >= min(plan.target_level, MAX_TECH_LEVEL):
                continue
            incomplete.append((effective_lv, idx, plan))

        if not incomplete:
            self.notify(f"[{city_label}] Đã hoàn tất toàn bộ quy hoạch nghiên cứu.")
            return "all_tech_completed"

        if self.even_research:
            incomplete.sort(key=lambda item: (item[0], item[1]))
        else:
            incomplete.sort(key=lambda item: item[1])

        saw_gold_shortage = False
        saw_waiting_prereq = False

        # Duyệt từng Đại Học Điện (ưu tiên cấp cao trước)
        for academy in academies:
            ac_copy = int(academy.get("copy") or 1)
            ac_level = int(academy.get("level") or 0)
            ac_research = sorted(
                [r for r in research_list if not r.get("cityId") and int(r.get("academy") or 0) == ac_copy],
                key=lambda r: int(r.get("due") or 0),
            )
            has_active_here = any(not r.get("queued") for r in ac_research)
            # Khi has_active_here: tối đa 1 active + MAX_RESEARCH_QUEUE queued = 4 mục
            if has_active_here:
                if not self.use_queue:
                    continue
                if len(ac_research) > MAX_RESEARCH_QUEUE:
                    continue
                queue_mode = True
                last_due = ac_research[-1].get("due")
                if last_due is None:
                    continue
            else:
                if active_non_queued >= research_slots:
                    continue
                queue_mode = False
                last_due = None

            for _, _, plan in incomplete:
                subject = plan.subject
                if subject == "encampment" and not is_main_city:
                    continue

                # Đề tài đang được nghiên cứu ở điện/thành khác -> bỏ qua
                other = next(
                    (
                        r for r in research_list
                        if r.get("subject") == subject and (r.get("cityId") or int(r.get("academy") or 0) != ac_copy)
                    ),
                    None,
                )
                if other is not None:
                    saw_waiting_prereq = True
                    continue

                local_lv = int(tech_map.get(subject, 0) or 0)
                learned_lv = int(learned_map.get(subject, local_lv) or 0)
                if local_lv < learned_lv:
                    saw_waiting_prereq = True
                    continue

                same_ac_levels = [int(r.get("level") or 0) for r in ac_research if r.get("subject") == subject]
                next_lv = max([learned_lv, *same_ac_levels]) + 1
                if next_lv > min(plan.target_level, MAX_TECH_LEVEL):
                    continue
                if next_lv > ac_level:
                    saw_waiting_prereq = True
                    continue

                try:
                    gold_cost = calc_research_gold(subject, next_lv)
                except ValueError:
                    continue

                if gold_have < gold_cost:
                    saw_gold_shortage = True
                    continue

                prefix = f"{ac_copy}~queue~{last_due}" if queue_mode else str(ac_copy)
                option = f"{prefix}~v2~{next_lv}~{gold_cost}"
                label = TECH_LABELS.get(subject, subject)

                try:
                    self.gateway.district_action(
                        "research",
                        target=subject,
                        option=option,
                        city_id=self.city_id or str(city.get("id") or ""),
                    )
                    verb = "Xếp hàng nghiên cứu" if queue_mode else "Bắt đầu nghiên cứu"
                    self.notify(
                        f"[{city_label}] {verb} {label} Lv.{next_lv} (ĐHĐ #{ac_copy}, {gold_cost:,} Vàng)."
                    )
                    self._next_wait_s = 3.0
                    return "queued" if queue_mode else "researching"
                except SessionExpiredError:
                    raise
                except GatewayError as exc:
                    self.notify(f"Lỗi nghiên cứu {label} Lv.{next_lv}: {exc}")
                    saw_waiting_prereq = True
                    continue

        if saw_gold_shortage:
            self._resource_cooldown_until = time.time() + self.resource_cooldown
            self._next_wait_s = (
                min(self.resource_cooldown, soonest_due_s + 2.0)
                if soonest_due_s is not None
                else self.resource_cooldown
            )
            return "waiting_gold"

        if soonest_due_s is not None:
            self._next_wait_s = max(3.0, soonest_due_s + 2.0)
        elif saw_waiting_prereq:
            self._next_wait_s = 30.0
        else:
            self._next_wait_s = 25.0
        return "waiting"
