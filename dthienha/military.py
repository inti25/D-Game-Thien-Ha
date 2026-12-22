"""Tiện ích biên chế quân đội, chiêu binh và luyện sĩ khí tại Binh Trường.

Khớp chính xác payload `POST /api/city/district` trong `play-ANGR2TOV.js`:
- `recruit-troops`: `target=unit_id`, `option=f"{barracks_copy}~{qty}"`
- `save-army`: `target=army_id` (rỗng `""` khi lập đội mới),
  `option=json.dumps([officer_id, advisor_id_or_None, [[fam, count], ...], defaultFormation, defaultTactic, retreatBelow])`
- `train-army`: `target=army_id`, `option=f"{school_copy}~{goal}~{barracks_level}~{quick}"`
"""

import json
from typing import Any, Callable, Optional

from .catalog import barracks_training_slots, calc_train_morale, effective_train_goal
from .gateway import DThienHaGateway, GatewayError


def _best_barracks_copy(city: dict[str, Any]) -> int:
    bars = sorted(
        [b for b in (city.get("buildings") or []) if b.get("type") == "barracks" and int(b.get("level") or 0) > 0],
        key=lambda b: (-int(b.get("level") or 0), int(b.get("copy") or 1)),
    )
    return int(bars[0].get("copy") or 1) if bars else 1


def recruit_troops(
    gateway: DThienHaGateway,
    city_id: str,
    unit_id: str,
    quantity: int,
    *,
    barracks_copy: int = 1,
) -> dict[str, Any]:
    """Chiêu mộ tân binh vào kho dự bị."""
    qty = int(quantity)
    if qty <= 0:
        raise ValueError("Số lượng chiêu binh phải > 0.")
    return gateway.district_action(
        "recruit-troops",
        target=unit_id,
        option=f"{int(barracks_copy)}~{qty}",
        city_id=city_id or None,
    )


def save_army(
    gateway: DThienHaGateway,
    city_id: str,
    officer_id: str,
    advisor_id: Optional[str],
    units_by_family: dict[str, int],
    *,
    army_id: str = "",
    default_formation: str = "truy",
    default_tactic: str = "assault",
    retreat_below: int = 0,
) -> dict[str, Any]:
    """Lưu biên chế đội quân (tạo mới khi `army_id == ""`, cập nhật khi có `army_id`)."""
    units_list = [[fam, int(cnt)] for fam, cnt in units_by_family.items() if int(cnt) > 0]
    if not officer_id:
        raise ValueError("Thiếu Võ tướng khi biên chế đội quân.")
    if not units_list:
        raise ValueError("Đội quân phải có ít nhất 1 binh chủng > 0.")
    option = json.dumps(
        [
            str(officer_id),
            str(advisor_id) if advisor_id else None,
            units_list,
            str(default_formation or "truy"),
            str(default_tactic or "assault"),
            int(retreat_below or 0),
        ],
        separators=(",", ":"),
    )
    return gateway.district_action(
        "save-army",
        target=str(army_id or ""),
        option=option,
        city_id=city_id or None,
    )


def train_army_morale(
    gateway: DThienHaGateway,
    city_id: str,
    state: dict[str, Any],
    army_id: str,
    *,
    target_morale: int = 100,
) -> dict[str, Any]:
    """Gửi lệnh luyện sĩ khí cho 1 đội quân nếu còn suất Binh Trường và đủ Lương."""
    city = state.get("city") or {}
    mil = (state.get("services") or {}).get("military") or {}
    slots = barracks_training_slots(city.get("buildings") or [], mil.get("jobs") or [])
    nxt = slots["next"]
    if not nxt:
        return {"started": False, "reason": "no_slot"}

    army = next((a for a in (mil.get("armies") or []) if str(a.get("id") or "") == str(army_id)), None)
    if not army:
        return {"started": False, "reason": "army_not_found"}
    if army.get("wounded"):
        return {"started": False, "reason": "wounded"}
    if army.get("status") != "idle":
        return {"started": False, "reason": str(army.get("status") or "busy")}
    if not army.get("officerTitle"):
        return {"started": False, "reason": "no_officer"}

    morale = int(round(float(army.get("morale") or 0)))
    target_m = int(target_morale or 0)
    if morale >= 100 or (target_m > 0 and morale >= target_m):
        return {"started": False, "reason": "already_at_goal", "morale": morale}

    people = int(army.get("people") or army.get("units") or 0)
    if people <= 0:
        return {"started": False, "reason": "no_troops"}

    goal = effective_train_goal(nxt["level"], morale, target_m)
    quick_rem = int(army.get("quickTraining") or 0)
    calc = calc_train_morale(nxt["level"], people, morale, goal, quick_rem)
    if calc["rounds"] <= 0:
        return {"started": False, "reason": "already_at_goal", "morale": morale}

    grain = float(((state.get("resources") or {}).get("grain")) or 0)
    if grain < calc["grain"]:
        return {"started": False, "reason": "low_grain", "needed": calc["grain"], "have": grain}

    option = f"{nxt['school']}~{goal}~{nxt['level']}~{calc['quick']}"
    gateway.district_action(
        "train-army",
        target=str(army_id),
        option=option,
        city_id=city_id or str(city.get("id") or ""),
    )
    return {
        "started": True,
        "army_id": str(army_id),
        "officer": str(army.get("officerTitle") or ""),
        "morale_before": morale,
        "goal": goal,
        "rounds": calc["rounds"],
        "grain": calc["grain"],
        "level": nxt["level"],
        "school": nxt["school"],
        "slot": nxt["slot"],
    }


def _army_family_counts(army: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for g in army.get("groups") or []:
        kind = str(g.get("kind") or "")
        if kind:
            counts[kind] = counts.get(kind, 0) + int(g.get("count") or 0)
    return counts


def _recruit_reserve_counts(recruits: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in recruits or []:
        rid = str(r.get("id") or "")
        if rid:
            out[rid] = out.get(rid, 0) + int(r.get("count") or 0)
    return out


def provision_squads(
    gateway: DThienHaGateway,
    city_id: str,
    *,
    num_armies: int = 3,
    infantry_per_army: int = 1000,
    archery_per_army: int = 1000,
    cavalry_per_army: int = 0,
    require_advisor: bool = True,
    default_formation: str = "truy",
    default_tactic: str = "assault",
    retreat_below: int = 0,
    notify: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Biên chế đủ `num_armies` đội quân (mỗi đội gồm số Bộ/Cung/Kỵ chỉ định, kèm Võ tướng & Mưu sĩ)."""
    if num_armies < 1:
        raise ValueError("num_armies phải >= 1.")

    target_units: dict[str, int] = {}
    if infantry_per_army > 0:
        target_units["infantry"] = int(infantry_per_army)
    if archery_per_army > 0:
        target_units["archery"] = int(archery_per_army)
    if cavalry_per_army > 0:
        target_units["cavalry"] = int(cavalry_per_army)
    if not target_units:
        raise ValueError("Cần ít nhất 1 binh chủng > 0.")

    state = gateway.get_state(city_id=city_id or None, full_sync=True)
    city = state.get("city") or {}
    resolved_city = str(city.get("id") or city_id)
    mil = (state.get("services") or {}).get("military") or {}
    officers = list(mil.get("officers") or [])
    armies = list(mil.get("armies") or [])
    army_limit = int(mil.get("armyLimit") or num_armies)

    if num_armies > army_limit:
        raise ValueError(f"Thành chỉ cho phép tối đa {army_limit} đội quân (yêu cầu {num_armies}).")

    idle_armies = [a for a in armies if a.get("status") == "idle" and not a.get("wounded") and a.get("stationed", True)]
    busy_armies = [a for a in armies if a not in idle_armies]
    if len(busy_armies) > 0 and (len(busy_armies) + max(0, num_armies - len(armies))) > army_limit:
        raise ValueError("Có đội quân đang bận ngoài thành / huấn luyện, không thể biên chế thêm.")

    busy_officer_ids = set()
    for a in busy_armies:
        if a.get("officer"):
            busy_officer_ids.add(str(a["officer"]))
        if a.get("advisor"):
            busy_officer_ids.add(str(a["advisor"]))

    avail_vo = sorted(
        [
            o for o in officers
            if o.get("kind") == "Võ" and not o.get("unavailable") and str(o.get("id")) not in busy_officer_ids
        ],
        key=lambda o: (int(o.get("quality") or 0), int(o.get("level") or 0), int(o.get("leadership") or o.get("c") or 0)),
        reverse=True,
    )
    avail_van = sorted(
        [
            o for o in officers
            if o.get("kind") == "Văn" and not o.get("unavailable") and str(o.get("id")) not in busy_officer_ids
        ],
        key=lambda o: (int(o.get("quality") or 0), int(o.get("level") or 0)),
        reverse=True,
    )

    need_vo = max(0, num_armies - len(busy_armies))
    if len(avail_vo) < need_vo:
        raise ValueError(f"Không đủ Võ tướng rảnh (cần {need_vo}, có {len(avail_vo)}).")
    if require_advisor and len(avail_van) < need_vo:
        raise ValueError(f"Không đủ Quan văn làm Mưu sĩ (cần {need_vo}, có {len(avail_van)}).")

    selected_vo = avail_vo[:need_vo]
    selected_van = avail_van[:need_vo] if require_advisor else [None] * need_vo

    # Tính tổng quân đang có trong các đội sẽ cập nhật + kho dự bị
    existing_counts: dict[str, int] = _recruit_reserve_counts(mil.get("recruits") or [])
    reused_armies = idle_armies[:need_vo]
    for a in reused_armies:
        for fam, cnt in _army_family_counts(a).items():
            existing_counts[fam] = existing_counts.get(fam, 0) + cnt

    b_copy = _best_barracks_copy(city)
    recruited: dict[str, int] = {}
    for fam, per_army in target_units.items():
        total_need = per_army * need_vo
        deficit = total_need - existing_counts.get(fam, 0)
        if deficit > 0:
            unit_id = f"{fam}_1"
            notify(f"Chiêu binh bổ sung {deficit:,} {unit_id} (Binh Trường #{b_copy})...")
            recruit_troops(gateway, resolved_city, unit_id, deficit, barracks_copy=b_copy)
            recruited[fam] = deficit

    if recruited:
        state = gateway.get_state(city_id=resolved_city, full_sync=True)
        mil = (state.get("services") or {}).get("military") or {}
        armies = list(mil.get("armies") or [])
        idle_armies = [a for a in armies if a.get("status") == "idle" and not a.get("wounded") and a.get("stationed", True)]
        reused_armies = idle_armies[:need_vo]

    # Xếp lịch cập nhật các đội sẵn có trước để giải phóng tướng cũ, tránh xung đột "tướng đang dùng"
    assignments: list[dict[str, Any]] = []
    for idx in range(need_vo):
        existing_id = str(reused_armies[idx]["id"]) if idx < len(reused_armies) else ""
        assignments.append(
            {
                "army_id": existing_id,
                "officer": selected_vo[idx],
                "advisor": selected_van[idx],
            }
        )

    # Sắp xếp sao cho đội có tướng/mưu sĩ đang rảnh (không nằm trong đội khác chưa cập nhật) chạy trước
    pending = list(assignments)
    ordered: list[dict[str, Any]] = []
    current_holders: dict[str, str] = {}
    for a in reused_armies:
        aid = str(a["id"])
        if a.get("officer"):
            current_holders[str(a["officer"])] = aid
        if a.get("advisor"):
            current_holders[str(a["advisor"])] = aid

    while pending:
        progressed = False
        for i, item in enumerate(pending):
            oid = str(item["officer"]["id"])
            adv_id = str(item["advisor"]["id"]) if item["advisor"] else ""
            holder_o = current_holders.get(oid)
            holder_a = current_holders.get(adv_id) if adv_id else None
            blocked_o = holder_o is not None and holder_o != item["army_id"]
            blocked_a = holder_a is not None and holder_a != item["army_id"]
            if not blocked_o and not blocked_a:
                ordered.append(item)
                pending.pop(i)
                # Giải phóng holder cũ của army_id này
                for k in [k for k, v in current_holders.items() if v == item["army_id"] and item["army_id"]]:
                    del current_holders[k]
                if item["army_id"]:
                    current_holders[oid] = item["army_id"]
                    if adv_id:
                        current_holders[adv_id] = item["army_id"]
                progressed = True
                break
        if not progressed:
            # Fallback: lấy phần tử tiếp theo (ưu tiên cập nhật đội cũ trước đội mới)
            pending.sort(key=lambda x: (0 if x["army_id"] else 1))
            ordered.append(pending.pop(0))

    # Đảm bảo cập nhật đội cũ trước khi tạo đội mới để không bị vượt quân dự bị do giảm tạm thời
    # Khi tất cả đội cũ được lưu đủ quân, lượng dư sẽ quay về kho dự bị cho đội mới.
    for item in ordered:
        oid = str(item["officer"]["id"])
        adv_id = str(item["advisor"]["id"]) if item["advisor"] else None
        vo_name = item["officer"].get("title") or oid
        van_name = item["advisor"].get("title") if item["advisor"] else "Không"
        verb = "Cập nhật đội" if item["army_id"] else "Lập đội mới"
        try:
            save_army(
                gateway,
                resolved_city,
                oid,
                adv_id,
                target_units,
                army_id=item["army_id"],
                default_formation=default_formation,
                default_tactic=default_tactic,
                retreat_below=retreat_below,
            )
            notify(f"{verb}: {vo_name} + {van_name} | quân={target_units}.")
        except GatewayError as exc:
            notify(f"Lỗi {verb} ({vo_name} + {van_name}): {exc}")
            raise

    final_state = gateway.get_state(city_id=resolved_city, full_sync=True)
    final_armies = list(((final_state.get("services") or {}).get("military") or {}).get("armies") or [])
    return {
        "city_id": resolved_city,
        "recruited": recruited,
        "armies": final_armies,
    }
