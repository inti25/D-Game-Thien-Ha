"""Tác vụ tự động Chế tạo Quân giới (CraftTask) và các helper dùng chung.

Khớp chính xác cơ chế bundle production `play.dgamethienha.xyz`:
- Endpoint: `POST /api/city/district` với `action: "craft"`, `target: workshop_type` (`armory` | `weapons` | `stables`).
- Format `option`:
  - Xưởng chính (`copy < 101`): `f"{gear_type}~{tier}~{quantity}~{copy}"`
  - Xưởng lô đất phụ (`copy >= 101`): `f"{gear_type}~{tier}~{quantity}~{copy}~{version}~{instance}"`
- Hủy mẻ đang chế: `action: "cancel-military"`, `target: command`, `option: "craft"` (không hoàn tài nguyên).
- Không có hàng đợi chế tạo và không có tăng tốc bằng Coin: mỗi xưởng chạy tối đa 1 mẻ tại một thời điểm.
"""

import logging
import time
from typing import Any, Callable, Optional

from ..catalog import (
    GEAR_CATALOG,
    GEAR_ORDER,
    RESOURCE_LABELS,
    WORKSHOP_CATALOG,
    WORKSHOP_LABELS,
    calc_craft_max_affordable,
    calc_craft_quote,
    forge_tech_level_for_gear,
    format_craft_option,
    is_gear_unlocked,
    workshop_max_batch,
    workshop_speed_bonus,
)
from ..gateway import DThienHaGateway, GatewayError, SessionExpiredError
from ..profile import CraftPlan
from .base import now_ms_from_state

logger = logging.getLogger("dthienha.tasks.craft")


def _extract_quarter_plot_meta(plots: list[dict[str, Any]], copy_num: int) -> Optional[dict[str, Any]]:
    plot_id = int(copy_num) - 100
    for p in plots or []:
        if not isinstance(p, dict):
            continue
        p_copy = p.get("copy")
        if p_copy is not None and int(p_copy) == int(copy_num):
            return p
        p_id = p.get("id")
        if p_id is not None and int(p_id) == plot_id:
            return p
    return None


def collect_city_workshops(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Thu thập toàn bộ xưởng quân giới (chính + lô phụ `copy = 101..106`) cùng trạng thái khóa & job đang chạy."""
    city = state.get("city") or {}
    city_level = int(city.get("level") or 0)
    plots = ((city.get("quarter") or {}).get("plots")) or []
    works = list(city.get("works") or [])
    queued = list(city.get("queued") or [])
    busy_build_copies = {
        int(item.get("copy") or 0)
        for item in (*works, *queued)
        if isinstance(item, dict) and item.get("copy") is not None
    }

    mil = (state.get("services") or {}).get("military") or {}
    craft_jobs = [
        j for j in (mil.get("jobs") or []) if isinstance(j, dict) and str(j.get("workshop") or "") in WORKSHOP_CATALOG
    ]
    job_by_key: dict[tuple[str, int], dict[str, Any]] = {}
    for j in craft_jobs:
        job_by_key[(str(j.get("workshop") or ""), int(j.get("copy") or 1))] = j

    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()

    for b in city.get("buildings") or []:
        if not isinstance(b, dict):
            continue
        wtype = str(b.get("type") or "").strip()
        if wtype not in WORKSHOP_CATALOG:
            continue
        copy_num = int(b.get("copy") or 1)
        seen.add((wtype, copy_num))
        level = int(b.get("level") or 0)
        instance = b.get("instance")
        version = b.get("version")
        if copy_num >= 101:
            pmeta = _extract_quarter_plot_meta(plots, copy_num)
            if pmeta is not None:
                if not instance:
                    instance = pmeta.get("instance")
                if version is None:
                    version = pmeta.get("version")
                if level <= 0:
                    level = int(pmeta.get("level") or 0)
        entries.append(
            {
                "type": wtype,
                "copy": copy_num,
                "level": level,
                "instance": str(instance) if instance else "",
                "version": int(version) if version is not None and not isinstance(version, bool) else None,
            }
        )

    for plot in plots:
        if not isinstance(plot, dict):
            continue
        wtype = str(plot.get("type") or "").strip()
        if wtype not in WORKSHOP_CATALOG:
            continue
        raw_copy = plot.get("copy")
        raw_id = plot.get("id")
        if raw_copy is not None:
            copy_num = int(raw_copy)
        elif raw_id is not None:
            copy_num = 100 + int(raw_id)
        else:
            continue
        if (wtype, copy_num) in seen:
            continue
        seen.add((wtype, copy_num))
        instance = plot.get("instance")
        version = plot.get("version")
        entries.append(
            {
                "type": wtype,
                "copy": copy_num,
                "level": int(plot.get("level") or 0),
                "instance": str(instance) if instance else "",
                "version": int(version) if version is not None and not isinstance(version, bool) else None,
            }
        )

    workshops: list[dict[str, Any]] = []
    for item in entries:
        wtype = item["type"]
        copy_num = item["copy"]
        level = item["level"]
        version = item["version"]
        instance = item["instance"]
        blocked_reason = ""
        if level <= 0:
            blocked_reason = "Chưa xây xưởng"
        elif 101 <= copy_num <= 106:
            if city_level != 3:
                blocked_reason = "Xưởng lô phụ chỉ hoạt động khi thành đạt cấp 3."
            elif version is None or not instance:
                blocked_reason = "Thiếu dữ liệu phiên bản lô đất phụ."
            elif copy_num in busy_build_copies:
                blocked_reason = "Ô này đang thi công hoặc đã xếp hàng xây dựng."

        active_job = job_by_key.get((wtype, copy_num))
        workshops.append(
            {
                "type": wtype,
                "label": WORKSHOP_LABELS.get(wtype, wtype),
                "copy": copy_num,
                "level": level,
                "version": version,
                "instance": instance,
                "blocked_reason": blocked_reason,
                "max_batch": workshop_max_batch(level),
                "speed_bonus": workshop_speed_bonus(level),
                "active_job": active_job,
                "idle": bool(not blocked_reason and active_job is None and level > 0),
            }
        )

    workshops.sort(key=lambda w: (list(WORKSHOP_CATALOG).index(w["type"]), -w["level"], w["copy"]))
    return workshops


def collect_city_gear_state(state: dict[str, Any]) -> dict[str, Any]:
    """Tổng hợp xưởng, tồn kho, mẻ đang chế và thông số mở khóa cho đủ 16 loại Quân giới."""
    services = state.get("services") or {}
    mil = services.get("military") or {}
    tech_map = services.get("technology") or {}
    now_ms = now_ms_from_state(state)

    workshops = collect_city_workshops(state)
    max_level_by_workshop: dict[str, int] = {ws: 0 for ws in WORKSHOP_CATALOG}
    for w in workshops:
        if not w["blocked_reason"] and w["level"] > max_level_by_workshop[w["type"]]:
            max_level_by_workshop[w["type"]] = w["level"]

    raw_jobs = [
        j for j in (mil.get("jobs") or []) if isinstance(j, dict) and str(j.get("workshop") or "") in WORKSHOP_CATALOG
    ]
    craft_jobs: list[dict[str, Any]] = []
    crafting_by_gear: dict[str, int] = {gid: 0 for gid in GEAR_ORDER}
    for j in raw_jobs:
        wtype = str(j.get("workshop") or "")
        item_id = str(j.get("item") or "")
        amount = int(j.get("amount") or 0)
        due = j.get("due")
        rem_s = max(0.0, (int(due) - now_ms) / 1000.0) if due is not None else None
        if item_id in crafting_by_gear and amount > 0:
            spec = GEAR_CATALOG.get(item_id)
            if spec and spec["workshop"] == wtype:
                crafting_by_gear[item_id] += amount
        craft_jobs.append(
            {
                "workshop": wtype,
                "workshop_label": WORKSHOP_LABELS.get(wtype, wtype),
                "copy": int(j.get("copy") or 1),
                "item": item_id,
                "label": str(j.get("label") or (GEAR_CATALOG.get(item_id) or {}).get("label") or item_id),
                "amount": amount,
                "due": int(due) if due is not None else None,
                "remaining_s": round(rem_s, 1) if rem_s is not None else None,
                "command": str(j.get("command") or ""),
            }
        )

    stock_by_gear: dict[str, int] = {gid: 0 for gid in GEAR_ORDER}
    cost_override_by_gear: dict[str, dict[str, Any]] = {}
    ws_data = mil.get("workshops") or {}
    if isinstance(ws_data, dict):
        for items in ws_data.values():
            if not isinstance(items, list):
                continue
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                gid = str(entry.get("id") or "")
                if gid in stock_by_gear:
                    stock_by_gear[gid] = int(entry.get("count") or 0)
                    if isinstance(entry.get("cost"), dict) and entry.get("cost"):
                        cost_override_by_gear[gid] = dict(entry["cost"])

    forge_tech: dict[str, int] = {
        gtype: forge_tech_level_for_gear(tech_map, gtype) for gtype in ("armor", "weapon", "mount", "core")
    }

    return {
        "workshops": workshops,
        "jobs": craft_jobs,
        "stock_by_gear": stock_by_gear,
        "crafting_by_gear": crafting_by_gear,
        "cost_override_by_gear": cost_override_by_gear,
        "max_level_by_workshop": max_level_by_workshop,
        "forge_tech": forge_tech,
    }


def start_craft_order(
    gateway: DThienHaGateway,
    city_id: str,
    state: dict[str, Any],
    gear_id: str,
    quantity: int,
    *,
    copy_num: Optional[int] = None,
    reserve: Optional[dict[str, int]] = None,
) -> dict[str, Any]:
    """Gửi lệnh chế tạo quân giới thủ công hoặc từ tác vụ nền."""
    gid = str(gear_id or "").strip()
    spec = GEAR_CATALOG.get(gid)
    if not spec:
        raise ValueError(f"Quân giới không hợp lệ: {gid}")
    qty = int(quantity or 0)
    if qty <= 0:
        raise ValueError("Số lượng chế tạo phải lớn hơn 0.")

    city = state.get("city") or {}
    resolved_city = str(city.get("id") or city_id)
    resources = state.get("resources") or {}
    info = collect_city_gear_state(state)
    wtype = spec["workshop"]
    gtype = spec["type"]
    forge_lv = int(info["forge_tech"].get(gtype, 0))
    cost_override = info["cost_override_by_gear"].get(gid)

    candidates = [w for w in info["workshops"] if w["type"] == wtype]
    if copy_num is not None:
        target_ws = next((w for w in candidates if w["copy"] == int(copy_num)), None)
        if target_ws is None:
            raise ValueError(f"Không tìm thấy {WORKSHOP_LABELS[wtype]} #{copy_num} tại thành này.")
        if target_ws["blocked_reason"]:
            raise ValueError(target_ws["blocked_reason"])
        if target_ws["active_job"] is not None:
            raise ValueError(f"{target_ws['label']} #{target_ws['copy']} đang bận chế tạo.")
        if not is_gear_unlocked(gid, target_ws["level"], forge_lv):
            raise ValueError(
                f"Cần {target_ws['label']} Lv.{spec['required']}"
                + (f" và khoa kỹ chế tạo Lv.{spec['research_required']}." if spec["research_required"] else ".")
            )
        chosen = target_ws
    else:
        idle_ws = [
            w for w in candidates if w["idle"] and is_gear_unlocked(gid, w["level"], forge_lv)
        ]
        if not idle_ws:
            if not any(not w["blocked_reason"] and is_gear_unlocked(gid, w["level"], forge_lv) for w in candidates):
                raise ValueError(
                    f"Chưa mở khóa {spec['label']} (cần {WORKSHOP_LABELS[wtype]} Lv.{spec['required']}"
                    + (f" · Khoa kỹ Lv.{spec['research_required']})." if spec["research_required"] else ").")
                )
            raise ValueError(f"Tất cả {WORKSHOP_LABELS[wtype]} đủ cấp đang bận hoặc bị khóa.")
        idle_ws.sort(key=lambda w: (-w["level"], w["copy"]))
        chosen = idle_ws[0]

    cap = workshop_max_batch(chosen["level"])
    if qty > cap:
        raise ValueError(
            f"Vượt quá sức chứa mỗi mẻ của {chosen['label']} #{chosen['copy']} Lv.{chosen['level']} (tối đa {cap:,})."
        )

    affordable = calc_craft_max_affordable(
        gid,
        chosen["level"],
        forge_lv,
        resources,
        reserve,
        cost_override=cost_override,
    )
    if qty > affordable:
        quote = calc_craft_quote(
            gid,
            qty,
            chosen["level"],
            forge_lv,
            cost_override=cost_override,
        )
        cost_str = ", ".join(
            f"{int(amt):,} {RESOURCE_LABELS.get(k, k)}" for k, amt in (quote["cost"] or {}).items()
        )
        raise ValueError(
            f"Không đủ tài nguyên để chế tạo {qty:,} × {spec['label']} "
            f"(tối đa {affordable:,}, cần {cost_str})."
        )

    option = format_craft_option(
        gtype,
        int(spec["tier"]),
        qty,
        chosen["copy"],
        version=chosen["version"],
        instance=chosen["instance"] or None,
    )
    gateway.district_action(
        "craft",
        target=wtype,
        option=option,
        city_id=resolved_city or None,
    )
    return {
        "gear_id": gid,
        "label": spec["label"],
        "quantity": qty,
        "workshop": wtype,
        "workshop_label": chosen["label"],
        "copy": chosen["copy"],
        "level": chosen["level"],
        "city_id": resolved_city,
    }


def cancel_craft_job(
    gateway: DThienHaGateway,
    city_id: str,
    job_command: str,
) -> dict[str, Any]:
    """Hủy một mẻ chế tạo quân giới đang chạy (không hoàn tài nguyên)."""
    cmd = str(job_command or "").strip()
    if not cmd:
        raise ValueError("Thiếu mã lệnh mẻ chế tạo cần hủy.")
    return gateway.district_action(
        "cancel-military",
        target=cmd,
        option="craft",
        city_id=city_id or None,
    )


class CraftTask:
    """Tác vụ nền tự động chế tạo Quân giới cho một thành trì (chạy đa thành qua AutomationEngine)."""

    def __init__(
        self,
        gateway: DThienHaGateway,
        city_id: str,
        plans: list[CraftPlan],
        *,
        even_craft: bool = False,
        keep_monitoring: bool = False,
        min_batch_size: int = 10,
        max_batch_size: int = 0,
        reserve: Optional[dict[str, int]] = None,
        notify: Callable[[str], None] = print,
        resource_cooldown: float = 60.0,
    ):
        self.gateway = gateway
        self.city_id = str(city_id or "")
        self.plans = list(plans)
        self.even_craft = bool(even_craft)
        self.keep_monitoring = bool(keep_monitoring)
        self.min_batch_size = max(1, int(min_batch_size or 1))
        raw_max = max(0, int(max_batch_size or 0))
        self.max_batch_size = max(self.min_batch_size, raw_max) if raw_max > 0 else 0
        self.reserve = dict(reserve or {})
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
        enabled_plans = [p for p in self.plans if p.enabled and p.gear_id in GEAR_CATALOG]
        if not enabled_plans:
            return "all_craft_completed"

        state = self.gateway.get_state(city_id=self.city_id or None)
        city = state.get("city") or {}
        resolved_city_id = str(city.get("id") or self.city_id)
        city_label = str(city.get("title") or resolved_city_id)
        resources = state.get("resources") or {}
        info = collect_city_gear_state(state)

        soonest_due_s: Optional[float] = None
        for job in info["jobs"]:
            rem = job.get("remaining_s")
            if rem is not None:
                rem_f = max(0.0, float(rem))
                soonest_due_s = rem_f if soonest_due_s is None else min(soonest_due_s, rem_f)

        if self._resource_cooldown_until > time.time():
            rem_cd = self._resource_cooldown_until - time.time()
            self._next_wait_s = (
                min(rem_cd, soonest_due_s + 2.0) if soonest_due_s is not None else rem_cd
            )
            return "waiting_resources"

        stock_by_gear = info["stock_by_gear"]
        crafting_by_gear = info["crafting_by_gear"]
        incomplete: list[tuple[int, int, CraftPlan, Optional[int]]] = []
        for idx, plan in enumerate(enabled_plans):
            effective = int(stock_by_gear.get(plan.gear_id, 0)) + int(crafting_by_gear.get(plan.gear_id, 0))
            if plan.target_count > 0:
                if effective >= plan.target_count:
                    continue
                remaining: Optional[int] = plan.target_count - effective
            else:
                remaining = None
            incomplete.append((effective, idx, plan, remaining))

        if not incomplete:
            if self.keep_monitoring:
                self._next_wait_s = (soonest_due_s + 2.0) if soonest_due_s is not None else None
                return "monitoring"
            self.notify(f"[{city_label}] Đã hoàn tất toàn bộ quy hoạch chế tạo quân giới.")
            return "all_craft_completed"

        if self.even_craft:
            incomplete.sort(key=lambda item: (item[0], item[1]))
        else:
            incomplete.sort(key=lambda item: item[1])

        idle_workshops = sorted(
            [w for w in info["workshops"] if w["idle"]],
            key=lambda w: (-w["level"], w["copy"]),
        )
        incomplete_by_ws: dict[str, list[tuple[CraftPlan, Optional[int]]]] = {ws: [] for ws in WORKSHOP_CATALOG}
        for _, _, plan, remaining in incomplete:
            ws_type = GEAR_CATALOG[plan.gear_id]["workshop"]
            incomplete_by_ws[ws_type].append((plan, remaining))

        saw_resource_shortage = False
        saw_busy = False
        saw_unlock_wait = False
        saw_error = False

        # Đúng quy tắc Q7: duyệt từng xưởng rảnh (ưu tiên xưởng cấp cao trước),
        # rồi chọn món phù hợp cấp mở khóa tại đúng xưởng đó.
        for ws in idle_workshops:
            ws_plans = incomplete_by_ws.get(ws["type"]) or []
            if not ws_plans:
                continue
            for plan, remaining in ws_plans:
                gid = plan.gear_id
                spec = GEAR_CATALOG[gid]
                gtype = spec["type"]
                forge_lv = int(info["forge_tech"].get(gtype, 0))
                if not is_gear_unlocked(gid, ws["level"], forge_lv):
                    saw_unlock_wait = True
                    continue
                cap = workshop_max_batch(ws["level"])
                if self.max_batch_size > 0:
                    cap = min(cap, self.max_batch_size)
                desired = cap if remaining is None else min(remaining, cap)
                if desired <= 0:
                    continue

                cost_override = info["cost_override_by_gear"].get(gid)
                affordable = calc_craft_max_affordable(
                    gid,
                    ws["level"],
                    forge_lv,
                    resources,
                    self.reserve,
                    cost_override=cost_override,
                )
                qty = min(desired, affordable)
                if qty <= 0:
                    saw_resource_shortage = True
                    continue
                if affordable < self.min_batch_size and (remaining is None or affordable < remaining):
                    saw_resource_shortage = True
                    continue

                try:
                    option = format_craft_option(
                        gtype,
                        int(spec["tier"]),
                        qty,
                        ws["copy"],
                        version=ws["version"],
                        instance=ws["instance"] or None,
                    )
                    self.gateway.district_action(
                        "craft",
                        target=ws["type"],
                        option=option,
                        city_id=resolved_city_id or None,
                    )
                    goal_note = "liên tục" if remaining is None else f"còn thiếu {remaining:,}"
                    self.notify(
                        f"[{city_label}] Khởi tạo chế tạo {qty:,} × {spec['label']} "
                        f"({ws['label']} #{ws['copy']} Lv.{ws['level']}, {goal_note})."
                    )
                    self._next_wait_s = 3.0
                    return "crafting"
                except SessionExpiredError:
                    raise
                except GatewayError as exc:
                    self.notify(f"[{city_label}] Lỗi chế tạo {spec['label']} ({ws['label']} #{ws['copy']}): {exc}")
                    saw_error = True
                    continue

        for ws_type, ws_plans in incomplete_by_ws.items():
            if not ws_plans:
                continue
            if any(w["type"] == ws_type and w["active_job"] is not None for w in info["workshops"]):
                saw_busy = True
            elif not any(w["type"] == ws_type and w["idle"] for w in info["workshops"]):
                saw_unlock_wait = True

        if saw_resource_shortage:
            self._resource_cooldown_until = time.time() + self.resource_cooldown
            self._next_wait_s = (
                min(self.resource_cooldown, soonest_due_s + 2.0)
                if soonest_due_s is not None
                else self.resource_cooldown
            )
            return "waiting_resources"

        if saw_busy:
            self._next_wait_s = max(3.0, soonest_due_s + 2.0) if soonest_due_s is not None else 20.0
            return "busy"

        if saw_error:
            self._next_wait_s = 20.0
            return "waiting"

        if saw_unlock_wait:
            self._next_wait_s = 30.0
            return "waiting_unlock"

        return "waiting"


def build_craft_tasks(
    gateway: DThienHaGateway,
    craft_profile: Any,
    *,
    city_filter: str = "",
    notify: Callable[[str], None] = print,
    even_craft_override: Optional[bool] = None,
    keep_monitoring_override: Optional[bool] = None,
    min_batch_override: Optional[int] = None,
    max_batch_override: Optional[int] = None,
) -> list[CraftTask]:
    """Tạo danh sách CraftTask theo các thành đã bật trong CraftProfile."""
    even_craft = craft_profile.even_craft if even_craft_override is None else bool(even_craft_override)
    keep_monitoring = (
        craft_profile.keep_monitoring if keep_monitoring_override is None else bool(keep_monitoring_override)
    )
    min_batch = craft_profile.min_batch_size if min_batch_override is None else int(min_batch_override)
    max_batch = craft_profile.max_batch_size if max_batch_override is None else int(max_batch_override)
    reserve = craft_profile.reserve_map()
    tasks: list[CraftTask] = []
    for cid, cfg in craft_profile.cities.items():
        if city_filter and cid != city_filter:
            continue
        if cfg.enabled and any(p.enabled for p in cfg.plans):
            tasks.append(
                CraftTask(
                    gateway,
                    cid,
                    cfg.plans,
                    even_craft=even_craft,
                    keep_monitoring=keep_monitoring,
                    min_batch_size=min_batch,
                    max_batch_size=max_batch,
                    reserve=reserve,
                    notify=notify,
                )
            )
    return tasks
