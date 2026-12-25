"""Tiện ích Biên chế Quân đội, chiêu binh, trang bị Quân giới, chuyển quân và luyện sĩ khí tại Binh Trường.

Khớp chính xác payload `POST /api/city/district` trong `play-OH7S4XXW.js`:
- `recruit-troops`: `target=unit_id`, `option=f"{barracks_copy}~{qty}"`
- `save-army`: `target=army_id` (rỗng `""` khi lập đội mới),
  `option=json.dumps([officer_id, advisor_id_or_None, [[fam, count], ...], defaultFormation, defaultTactic, retreatBelow, defaultPlan])`
- `equip`: `target=army_id`,
  `option=json.dumps([[unit_id, [slot0_or_None, slot1_or_None, slot2_or_None]], ...])`
- `release-army`: `target=army_id`, `option=""`
- `transfer-troops`: `target=from_army_id`,
  `option=json.dumps([to_army_id, family, qty, release_bool])`
- `train-army`: `target=army_id`, `option=f"{school_copy}~{goal}~{barracks_level}~{quick}"`
"""

import json
from typing import Any, Callable, Optional

from .catalog import (
    ARENA_CORE_GEAR_ID,
    ARMY_DEFAULT_PLAN_OPTIONS,
    ARMY_FORMATIONS,
    ARMY_TACTICS,
    GEAR_LABELS,
    SHARED_TROOP_ORDER,
    TROOP_KINDS,
    TROOP_LOAD_WEIGHT,
    TROOP_ORDER,
    barracks_training_slots,
    calc_officer_capacity,
    calc_recruit_max,
    calc_train_morale,
    calc_troop_load,
    effective_train_goal,
    normalize_gear_signature,
)
from .gateway import DThienHaGateway, GatewayError


MAX_SAFE_INJURED_TS = 10**15


def parse_officer_injury(officer: Optional[dict[str, Any]]) -> tuple[bool, bool, Optional[int]]:
    """Phân tích trường `injured` trên bản ghi `state.officers[]` từ server.

    Trả về `(is_wounded, is_healing, healing_until_ms)`.
    - `injured` falsy (`None`/`0`/`False`/`""`) -> khỏe mạnh.
    - `0 < injured < 10**15` -> trọng thương & đang chữa trị đến epoch ms `injured`.
    - `injured >= 10**15` (vd `Number.MAX_SAFE_INTEGER`) hoặc `True` -> trọng thương, chưa chữa trị.
    """
    if not isinstance(officer, dict):
        return False, False, None
    raw = officer.get("injured")
    if raw is None or raw is False or raw == "" or raw == 0:
        return False, False, None
    if raw is True:
        return True, False, None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return True, False, None
    if val <= 0:
        return False, False, None
    if val < MAX_SAFE_INJURED_TS:
        return True, True, val
    return True, False, None


def resolve_officer_status(
    officer: dict[str, Any],
    services: dict[str, Any],
    assigned_role: str = "",
) -> tuple[str, str]:
    """Ánh xạ trạng thái tướng theo thứ tự ưu tiên của hàm `o2()` trong `play-UDOGVGUW.js`."""
    wounded, healing, _ = parse_officer_injury(officer)
    if wounded:
        return ("healing", "Đang chữa trị") if healing else ("wounded", "Trọng thương")
    oid = str(officer.get("id") or "")
    if officer.get("arena"):
        return ("arena", "Lôi đài")
    if officer.get("trading"):
        return ("trading", "Đang giao dịch")
    if oid and str(services.get("governor") or "") == oid:
        return ("governor", "Thái thú")
    candidate = services.get("candidate")
    if isinstance(candidate, dict) and candidate.get("state") == "inviting" and oid and str(candidate.get("candidate") or "") == oid:
        return ("inviting", "Đang chiêu hiền")
    if assigned_role == "officer":
        return ("commander", "Chỉ huy đội quân")
    if oid:
        armies = ((services.get("military") or {}).get("armies")) or []
        if any(isinstance(a, dict) and str(a.get("officer") or "") == oid for a in armies):
            return ("commander", "Chỉ huy đội quân")
    if officer.get("assignedAdvisor") or assigned_role == "advisor":
        return ("advisor", "Mưu sĩ của đội quân")
    if "idle" in officer:
        return ("idle", "Nhàn rỗi") if officer.get("idle") else ("busy", "Đang làm nhiệm vụ")
    if not officer.get("unavailable"):
        return ("idle", "Nhàn rỗi")
    return ("busy", "Đang làm nhiệm vụ")


def _best_barracks_copy(city: dict[str, Any]) -> int:
    bars = sorted(
        [b for b in (city.get("buildings") or []) if b.get("type") == "barracks" and int(b.get("level") or 0) > 0],
        key=lambda b: (-int(b.get("level") or 0), int(b.get("copy") or 1)),
    )
    return int(bars[0].get("copy") or 1) if bars else 1


def _unit_kind_from_group(group: dict[str, Any]) -> str:
    kind = str(group.get("kind") or "").strip()
    if kind in TROOP_LOAD_WEIGHT:
        return kind
    unit = str(group.get("unit") or "").strip()
    if "_" in unit:
        prefix = unit.split("_", 1)[0]
        if prefix in TROOP_LOAD_WEIGHT:
            return prefix
    return kind


def _normalize_slot_list(gear: Any, *, kind: str = "") -> list[Optional[str]]:
    raw = list(gear or [])[:3] if isinstance(gear, (list, tuple)) else []
    while len(raw) < 3:
        raw.append(None)
    cleaned = [str(g).strip() if g else None for g in raw]
    if kind == "siege":
        return [cleaned[0], None, None]
    return cleaned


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
        target=str(unit_id),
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
    default_tactic: str = "balanced",
    retreat_below: int = 0,
    default_plan: str = "",
) -> dict[str, Any]:
    """Lưu biên chế đội quân (tạo mới khi `army_id == ""`, cập nhật khi có `army_id`)."""
    ordered_families = list(TROOP_ORDER) + [k for k in units_by_family if k not in TROOP_ORDER]
    units_list = [
        [fam, int(units_by_family[fam])]
        for fam in ordered_families
        if fam in units_by_family and int(units_by_family[fam] or 0) > 0
    ]
    if not officer_id:
        raise ValueError("Thiếu Võ tướng khi biên chế đội quân.")
    if not units_list:
        raise ValueError("Đội quân phải có ít nhất 1 binh chủng > 0.")

    eff_fmt = str(default_formation or "truy")
    if eff_fmt not in ARMY_FORMATIONS:
        eff_fmt = "truy"
    eff_tac = str(default_tactic or "assault")
    if eff_tac not in ARMY_TACTICS:
        eff_tac = "balanced"
    eff_adv = str(advisor_id) if advisor_id else None
    eff_plan = str(default_plan or "").strip() if eff_adv else ""
    if eff_plan not in ARMY_DEFAULT_PLAN_OPTIONS:
        eff_plan = ""

    option = json.dumps(
        [
            str(officer_id),
            eff_adv,
            units_list,
            eff_fmt,
            eff_tac,
            int(retreat_below or 0),
            eff_plan,
        ],
        separators=(",", ":"),
    )
    return gateway.district_action(
        "save-army",
        target=str(army_id or ""),
        option=option,
        city_id=city_id or None,
    )


def equip_army_gear(
    gateway: DThienHaGateway,
    city_id: str,
    army_id: str,
    unit_gears: list[tuple[str, list[Optional[str]]]],
) -> dict[str, Any]:
    """Trang bị Quân giới (3 ô/binh chủng) cho một Đội quân (`action='equip'`)."""
    aid = str(army_id or "").strip()
    if not aid:
        raise ValueError("Thiếu mã đội quân khi trang bị Quân giới.")
    if not unit_gears:
        raise ValueError("Thiếu cấu hình ô Quân giới.")
    payload: list[list[Any]] = []
    for unit_id, gear in unit_gears:
        uid = str(unit_id or "").strip()
        if not uid:
            continue
        kind = uid.split("_", 1)[0] if "_" in uid else ""
        slots = _normalize_slot_list(gear, kind=kind)
        if kind == "siege" and slots[0] is not None and slots[0] != ARENA_CORE_GEAR_ID:
            raise ValueError(f"Công thành xa chỉ chấp nhận {ARENA_CORE_GEAR_ID} ở ô chính.")
        payload.append([uid, slots])
    if not payload:
        raise ValueError("Danh sách binh chủng trang bị không hợp lệ.")
    return gateway.district_action(
        "equip",
        target=aid,
        option=json.dumps(payload, separators=(",", ":")),
        city_id=city_id or None,
    )


def release_army(
    gateway: DThienHaGateway,
    city_id: str,
    army_id: str,
) -> dict[str, Any]:
    """Giải thể một Đội quân (`action='release-army'`)."""
    aid = str(army_id or "").strip()
    if not aid:
        raise ValueError("Thiếu mã đội quân để giải thể.")
    return gateway.district_action(
        "release-army",
        target=aid,
        option="",
        city_id=city_id or None,
    )


def transfer_troops(
    gateway: DThienHaGateway,
    city_id: str,
    from_army_id: str,
    to_army_id: str,
    family: str,
    quantity: int,
    *,
    release: bool = False,
) -> dict[str, Any]:
    """Điều chuyển quân giữa hai Đội quân cùng thành (`action='transfer-troops'`)."""
    src = str(from_army_id or "").strip()
    dst = str(to_army_id or "").strip()
    fam = str(family or "").strip()
    qty = int(quantity)
    if not src or not dst:
        raise ValueError("Thiếu đội chuyển hoặc đội nhận.")
    if src == dst:
        raise ValueError("Đội chuyển và đội nhận phải khác nhau.")
    if fam not in TROOP_LOAD_WEIGHT:
        raise ValueError(f"Binh chủng không hợp lệ: {fam}")
    if qty <= 0:
        raise ValueError("Số lượng chuyển phải > 0.")
    option = json.dumps([dst, fam, qty, bool(release)], separators=(",", ":"))
    return gateway.district_action(
        "transfer-troops",
        target=src,
        option=option,
        city_id=city_id or None,
    )


def is_army_locked_for_edit(army: dict[str, Any], jobs: Optional[list[dict[str, Any]]] = None) -> bool:
    """Khớp khóa `a0` + `!stationed` trong `play-OH7S4XXW.js`: chặn `save-army` / `release-army`."""
    if not bool(army.get("stationed", True)):
        return True
    status = str(army.get("status") or "")
    if status in ("fighting", "training"):
        return True
    aid = str(army.get("id") or "")
    if aid and any(
        str(j.get("army") or "") == aid and (not j.get("workshop") or j.get("workshop") == "barracks")
        for j in (jobs or [])
    ):
        return True
    return False


def is_army_locked_for_equip(army: dict[str, Any]) -> bool:
    """Khớp khóa `h0` trong `play-OH7S4XXW.js`: chặn `equip`."""
    if army.get("wounded"):
        return True
    if not bool(army.get("stationed", True)):
        return True
    if str(army.get("status") or "") == "fighting":
        return True
    return False


def is_army_eligible_for_transfer(army: dict[str, Any]) -> bool:
    """Điều kiện đội quân hợp lệ để chuyển/nhận quân (`transfer-troops`)."""
    if str(army.get("status") or "") != "idle":
        return False
    if not bool(army.get("stationed", True)):
        return False
    if army.get("wounded"):
        return False
    if not (army.get("officer") or army.get("officerTitle")):
        return False
    return True


def collect_gear_stock(military: dict[str, Any]) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Gom tồn kho Quân giới trong kho thành (khớp hàm `sy` trong `play-OH7S4XXW.js`)."""
    pieces: list[dict[str, Any]] = []
    workshops = military.get("workshops") or {}
    if isinstance(workshops, dict):
        for items in workshops.values():
            if isinstance(items, list):
                for it in items:
                    if isinstance(it, dict) and it.get("id"):
                        pieces.append(it)
    for it in military.get("relics") or []:
        if isinstance(it, dict) and it.get("id"):
            pieces.append(it)

    stock: dict[str, int] = {}
    for it in pieces:
        gid = str(it.get("id") or "")
        if gid:
            stock[gid] = stock.get(gid, 0) + max(0, int(it.get("count") or 0))
    return stock, pieces


def _army_family_counts(army: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for g in army.get("groups") or []:
        kind = _unit_kind_from_group(g)
        if kind:
            counts[kind] = counts.get(kind, 0) + max(0, int(g.get("count") or 0))
    return counts


def army_counts_by_kind(army: dict[str, Any]) -> dict[str, int]:
    """Trả map `{infantry, archery, cavalry, siege}` của một Đội quân."""
    raw = _army_family_counts(army)
    return {k: int(raw.get(k, 0)) for k in TROOP_ORDER}


def army_gear_by_kind(army: dict[str, Any]) -> dict[str, list[Optional[str]]]:
    """Trả bộ 3 ô Quân giới đồng nhất của từng binh chủng trong một Đội quân."""
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for g in army.get("groups") or []:
        kind = _unit_kind_from_group(g)
        if kind:
            by_kind.setdefault(kind, []).append(g)
    out: dict[str, list[Optional[str]]] = {}
    for kind, groups in by_kind.items():
        base = _normalize_slot_list(groups[0].get("gear"), kind=kind)
        merged: list[Optional[str]] = []
        for idx in range(3):
            val = base[idx]
            if all(_normalize_slot_list(g.get("gear"), kind=kind)[idx] == val for g in groups):
                merged.append(val)
            else:
                merged.append(None)
        out[kind] = merged
    return out


def calc_gear_limited_troop_cap(
    army_groups: list[dict[str, Any]],
    warehouse_stock: dict[str, int],
    target_kind: str,
    other_kind_counts: Optional[dict[str, int]] = None,
) -> tuple[Optional[int], list[str]]:
    """Tính trần quân theo tồn kho Quân giới đang trang bị (khớp hàm `Ah` trong `play-OH7S4XXW.js`).

    Trả về `(cap, bottleneck_gear_ids)`. Nếu binh chủng không mặc Quân giới nào thì trả `(None, [])`.
    """
    avail: dict[str, int] = {str(k): max(0, int(v or 0)) for k, v in (warehouse_stock or {}).items()}
    common_gear: dict[str, list[Optional[str]]] = {}

    for g in army_groups or []:
        kind = _unit_kind_from_group(g)
        if not kind:
            continue
        cnt = max(0, int(g.get("count") or 0))
        slots = _normalize_slot_list(g.get("gear"), kind=kind)
        for gid in slots:
            if gid:
                avail[gid] = avail.get(gid, 0) + cnt
        if kind not in common_gear:
            common_gear[kind] = list(slots)
        else:
            common_gear[kind] = [
                common_gear[kind][i] if slots[i] == common_gear[kind][i] else None
                for i in range(3)
            ]

    for kind, cnt in (other_kind_counts or {}).items():
        if kind == target_kind:
            continue
        need_cnt = max(0, int(cnt or 0))
        if need_cnt <= 0:
            continue
        for gid in common_gear.get(kind) or []:
            if gid:
                avail[gid] = avail.get(gid, 0) - need_cnt

    target_slots = [gid for gid in (common_gear.get(target_kind) or []) if gid]
    if not target_slots:
        return None, []

    slot_freq: dict[str, int] = {}
    for gid in target_slots:
        slot_freq[gid] = slot_freq.get(gid, 0) + 1

    min_cap: Optional[int] = None
    cap_per_gear: dict[str, int] = {}
    for gid, freq in slot_freq.items():
        cap = max(0, avail.get(gid, 0) // freq)
        cap_per_gear[gid] = cap
        if min_cap is None or cap < min_cap:
            min_cap = cap

    bottlenecks = [gid for gid, cap in cap_per_gear.items() if min_cap is not None and cap == min_cap]
    return min_cap, bottlenecks


def _army_load_and_capacity(army: dict[str, Any]) -> tuple[int, int]:
    counts = _army_family_counts(army)
    load = int(army.get("load")) if army.get("load") is not None else calc_troop_load(counts)
    capacity = int(army.get("capacity")) if army.get("capacity") is not None else load
    return load, max(0, capacity)


def evaluate_transfer(from_army: dict[str, Any], to_army: dict[str, Any], family: str) -> dict[str, Any]:
    """Kiểm tra tính hợp lệ và số lượng tối đa có thể chuyển giữa hai đội (khớp hàm `Il`)."""
    fam = str(family or "").strip()
    if fam not in TROOP_LOAD_WEIGHT:
        return {"max": 0, "error": f"Binh chủng không hợp lệ: {fam}", "gear": [None, None, None]}
    if not is_army_eligible_for_transfer(from_army):
        return {"max": 0, "error": "Đội chuyển chưa nhàn rỗi tại thành.", "gear": [None, None, None]}
    if not is_army_eligible_for_transfer(to_army):
        return {"max": 0, "error": "Đội nhận chưa nhàn rỗi tại thành.", "gear": [None, None, None]}
    if str(from_army.get("id") or "") == str(to_army.get("id") or ""):
        return {"max": 0, "error": "Đội chuyển và đội nhận phải khác nhau.", "gear": [None, None, None]}

    src_groups = [
        g for g in (from_army.get("groups") or [])
        if _unit_kind_from_group(g) == fam and int(g.get("count") or 0) > 0
    ]
    if not src_groups:
        return {"max": 0, "error": f"Đội chuyển không còn {TROOP_KINDS.get(fam, fam)}.", "gear": [None, None, None]}

    dst_groups = [
        g for g in (to_army.get("groups") or [])
        if _unit_kind_from_group(g) == fam and int(g.get("count") or 0) > 0
    ]
    src_sig = normalize_gear_signature(src_groups[0].get("gear"))
    for g in src_groups + dst_groups:
        if normalize_gear_signature(g.get("gear")) != src_sig:
            return {"max": 0, "error": "Hai đội dùng Quân giới khác nhau.", "gear": [None, None, None]}

    to_load, to_cap = _army_load_and_capacity(to_army)
    weight = TROOP_LOAD_WEIGHT[fam]
    cap_room = (to_cap - to_load) // weight
    if cap_room <= 0:
        return {"max": 0, "error": "Đội nhận đã đủ sức dẫn quân.", "gear": _normalize_slot_list(src_groups[0].get("gear"), kind=fam)}

    src_cnt = sum(max(0, int(g.get("count") or 0)) for g in src_groups)
    return {
        "max": min(cap_room, src_cnt),
        "gear": _normalize_slot_list(src_groups[0].get("gear"), kind=fam),
        "error": "",
    }


def _extract_available_units_for_city(military: dict[str, Any], barracks_copy: int) -> list[dict[str, Any]]:
    avail_by_copy = military.get("availableUnits") or []
    unit_catalog = {str(u.get("id") or ""): u for u in (military.get("unitCatalog") or []) if isinstance(u, dict)}
    unlocked_ids: set[str] = set()
    chosen_entry = next(
        (e for e in avail_by_copy if isinstance(e, dict) and int(e.get("copy") or 0) == int(barracks_copy)),
        None,
    )
    if chosen_entry is None and avail_by_copy:
        chosen_entry = max(
            (e for e in avail_by_copy if isinstance(e, dict)),
            key=lambda e: len(e.get("units") or []),
            default=None,
        )
    if chosen_entry:
        for u in chosen_entry.get("units") or []:
            if isinstance(u, dict) and u.get("id"):
                uid = str(u["id"])
                unlocked_ids.add(uid)
                if uid not in unit_catalog:
                    unit_catalog[uid] = u
    out: list[dict[str, Any]] = []
    for fam in TROOP_ORDER:
        uid = f"{fam}_1"
        spec = unit_catalog.get(uid)
        if spec is None:
            continue
        out.append(
            {
                "id": uid,
                "type": fam,
                "label": str(spec.get("name") or spec.get("label") or TROOP_KINDS.get(fam, fam)),
                "tier": int(spec.get("tier") or 1),
                "required": int(spec.get("required") or 1),
                "population": int(spec.get("population") or 1),
                "price": dict(spec.get("price") or {}) if isinstance(spec.get("price"), dict) else {},
                "unlocked": uid in unlocked_ids,
            }
        )
    return out


def summarize_military_state(state: dict[str, Any]) -> dict[str, Any]:
    """Tổng hợp đầy đủ trạng thái Binh Trường phục vụ UI, API và CLI."""
    city = state.get("city") or {}
    resources = state.get("resources") or {}
    services = state.get("services") or {}
    military = services.get("military") or {}
    tech_map = services.get("technology") or {}
    leadership_tech = int(tech_map.get("leadership") or 0)
    jobs = list(military.get("jobs") or [])
    raw_armies = [a for a in (military.get("armies") or []) if isinstance(a, dict)]
    raw_officers = [o for o in (military.get("officers") or []) if isinstance(o, dict)]
    available_pop = max(0, int(city.get("available") or 0))
    gold = max(0.0, float(resources.get("gold") or 0))
    b_copy = _best_barracks_copy(city)

    stock_map, raw_pieces = collect_gear_stock(military)
    gear_labels: dict[str, str] = dict(GEAR_LABELS)
    for p in raw_pieces:
        gid = str(p.get("id") or "")
        if gid and p.get("label"):
            gear_labels[gid] = str(p["label"])

    state_officers_by_id: dict[str, dict[str, Any]] = {}
    state_officers_by_title: dict[str, dict[str, Any]] = {}
    raw_state_officers = [o for o in (state.get("officers") or []) if isinstance(o, dict)]
    for so in raw_state_officers:
        so_id = str(so.get("id") or "")
        if so_id:
            state_officers_by_id[so_id] = so
        so_title = str(so.get("title") or "").strip()
        if so_title:
            state_officers_by_title[so_title] = so

    assigned_officer_to_army: dict[str, str] = {}
    assigned_role_by_officer: dict[str, str] = {}
    for a in raw_armies:
        aid = str(a.get("id") or "")
        if a.get("officer"):
            oid_a = str(a["officer"])
            assigned_officer_to_army[oid_a] = aid
            assigned_role_by_officer[oid_a] = "officer"
        if a.get("advisor"):
            adv_a = str(a["advisor"])
            assigned_officer_to_army[adv_a] = aid
            assigned_role_by_officer.setdefault(adv_a, "advisor")

    def _build_officer_entry(o: dict[str, Any], matched: Optional[dict[str, Any]]) -> dict[str, Any]:
        merged = {**(matched or {}), **o}
        if matched is not None and "injured" in matched:
            merged["injured"] = matched.get("injured")
        if matched is not None and "idle" in matched and "idle" not in o:
            merged["idle"] = matched.get("idle")
        if matched is not None and "arena" in matched and "arena" not in o:
            merged["arena"] = matched.get("arena")
        if matched is not None and "trading" in matched and "trading" not in o:
            merged["trading"] = matched.get("trading")
        if matched is not None and "assignedAdvisor" in matched and "assignedAdvisor" not in o:
            merged["assignedAdvisor"] = matched.get("assignedAdvisor")
        oid = str(merged.get("id") or "")
        lv = max(1, int(merged.get("level") or 1))
        kind = str(merged.get("kind") or "")
        cap = calc_officer_capacity(lv, leadership_tech) if kind == "Võ" else 0
        is_wounded, is_healing, healing_until = parse_officer_injury(merged)
        st_code, st_label = resolve_officer_status(
            merged,
            services,
            assigned_role=assigned_role_by_officer.get(oid, ""),
        )
        return {
            "id": oid,
            "title": str(merged.get("title") or oid),
            "kind": kind,
            "quality": int(merged.get("quality") or 0),
            "level": lv,
            "leadership": int(merged.get("leadership") or merged.get("c") or 0),
            "might": int(merged.get("might") or merged.get("a") or 0),
            "agility": int(merged.get("agility") or merged.get("b") or 0),
            "capacity": cap,
            "injured": merged.get("injured"),
            "wounded": is_wounded,
            "healing": is_healing,
            "healing_until": healing_until,
            "status": st_code,
            "status_label": st_label,
            "unavailable": bool(o.get("unavailable") or is_wounded),
            "assigned_army_id": assigned_officer_to_army.get(oid, ""),
        }

    officers_out: list[dict[str, Any]] = []
    seen_officer_ids: set[str] = set()
    for o in raw_officers:
        oid = str(o.get("id") or "")
        title = str(o.get("title") or "").strip()
        matched = state_officers_by_id.get(oid) or state_officers_by_title.get(title)
        if oid:
            seen_officer_ids.add(oid)
        officers_out.append(_build_officer_entry(o, matched))
    for so in raw_state_officers:
        so_id = str(so.get("id") or "")
        if so_id and so_id not in seen_officer_ids:
            seen_officer_ids.add(so_id)
            officers_out.append(_build_officer_entry(so, so))

    recruits_out: list[dict[str, Any]] = []
    for r in military.get("recruits") or []:
        if isinstance(r, dict) and r.get("id"):
            rid = str(r["id"])
            recruits_out.append(
                {
                    "id": rid,
                    "name": str(r.get("name") or TROOP_KINDS.get(rid, rid)),
                    "count": max(0, int(r.get("count") or 0)),
                }
            )

    recruitable_units = _extract_available_units_for_city(military, b_copy)
    for u in recruitable_units:
        u["max_affordable"] = calc_recruit_max(u, available_pop, gold) if u["unlocked"] else 0

    gear_pieces_out: list[dict[str, Any]] = []
    seen_gear: set[str] = set()
    for p in raw_pieces:
        gid = str(p.get("id") or "")
        if not gid or gid in seen_gear:
            continue
        seen_gear.add(gid)
        gear_pieces_out.append(
            {
                "id": gid,
                "type": str(p.get("type") or ""),
                "tier": int(p.get("tier") or 1),
                "label": str(p.get("label") or gear_labels.get(gid, gid)),
                "count": stock_map.get(gid, 0),
            }
        )

    from .tasks.base import is_army_combat_ready

    armies_out: list[dict[str, Any]] = []
    for a in raw_armies:
        aid = str(a.get("id") or "")
        counts = army_counts_by_kind(a)
        load, capacity = _army_load_and_capacity(a)
        gear_by_kind = army_gear_by_kind(a)
        groups_out: list[dict[str, Any]] = []
        gear_summary_parts: list[str] = []
        for g in a.get("groups") or []:
            if not isinstance(g, dict):
                continue
            kind = _unit_kind_from_group(g)
            cnt = max(0, int(g.get("count") or 0))
            slots = _normalize_slot_list(g.get("gear"), kind=kind)
            uid = str(g.get("unit") or f"{kind}_1")
            groups_out.append({"unit": uid, "kind": kind, "count": cnt, "gear": slots})
        for kind in TROOP_ORDER:
            if counts.get(kind, 0) > 0:
                slots = gear_by_kind.get(kind) or [None, None, None]
                worn = [gear_labels.get(gid, gid) for gid in slots if gid]
                if worn:
                    gear_summary_parts.append(f"{TROOP_KINDS.get(kind, kind)}: {', '.join(worn)}")
        cmd_id = str(a.get("officer") or (a.get("marshal") or {}).get("id") or "")
        cmd_title = str(a.get("officerTitle") or "").strip()
        cmd_off = state_officers_by_id.get(cmd_id) or state_officers_by_title.get(cmd_title)
        cmd_wounded, cmd_healing, cmd_healing_until = parse_officer_injury(cmd_off)

        adv_id = str(a.get("advisor") or "")
        adv_title = str(a.get("advisorTitle") or "").strip()
        adv_off = state_officers_by_id.get(adv_id) or state_officers_by_title.get(adv_title)
        adv_wounded, adv_healing, adv_healing_until = parse_officer_injury(adv_off)

        is_wounded = bool(a.get("wounded") or cmd_wounded or adv_wounded)
        if cmd_wounded:
            is_healing, healing_until = cmd_healing, cmd_healing_until
        elif adv_wounded:
            is_healing, healing_until = adv_healing, adv_healing_until
        else:
            is_healing, healing_until = False, None

        edit_locked = is_army_locked_for_edit(a, jobs)
        equip_locked = True if is_wounded else is_army_locked_for_equip(a)
        transfer_eligible = False if is_wounded else is_army_eligible_for_transfer(a)
        ready = False if is_wounded else is_army_combat_ready(a)
        armies_out.append(
            {
                "id": aid,
                "officer": str(a.get("officer") or ""),
                "officerTitle": str(a.get("officerTitle") or ""),
                "advisor": str(a.get("advisor") or ""),
                "advisorTitle": str(a.get("advisorTitle") or ""),
                "units": int(a.get("units") or sum(counts.values())),
                "people": int(a.get("people") or a.get("units") or sum(counts.values())),
                "load": load,
                "capacity": capacity,
                "morale": round(float(a.get("morale") or 0)),
                "status": str(a.get("status") or ""),
                "stationed": bool(a.get("stationed", True)),
                "wounded": is_wounded,
                "healing": is_healing,
                "healing_until": healing_until,
                "missingCore": bool(a.get("missingCore")),
                "trainingUntil": a.get("trainingUntil"),
                "defaultFormation": str(a.get("defaultFormation") or "truy"),
                "defaultTactic": str(a.get("defaultTactic") or "balanced"),
                "defaultPlan": str(a.get("defaultPlan") or ""),
                "retreatBelow": int(a.get("retreatBelow") or 0),
                "counts": counts,
                "groups": groups_out,
                "gear_by_kind": gear_by_kind,
                "gear_summary": " | ".join(gear_summary_parts),
                "ready": ready,
                "edit_locked": edit_locked,
                "equip_locked": equip_locked,
                "transfer_eligible": transfer_eligible,
            }
        )

    return {
        "city_id": str(city.get("id") or ""),
        "city_title": str(city.get("title") or ""),
        "barracks_copy": b_copy,
        "army_limit": int(military.get("armyLimit") or 0),
        "leadership_tech": leadership_tech,
        "available_pop": available_pop,
        "gold": gold,
        "armies": armies_out,
        "officers": officers_out,
        "recruits": recruits_out,
        "recruitable_units": recruitable_units,
        "gear_pieces": gear_pieces_out,
    }


def _recruit_reserve_counts(recruits: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in recruits or []:
        rid = str(r.get("id") or "")
        if rid:
            out[rid] = out.get(rid, 0) + max(0, int(r.get("count") or 0))
    return out


def _training_due_for_army(army: dict[str, Any], jobs: list[dict[str, Any]]) -> Optional[int]:
    due = army.get("trainingUntil")
    if due is None:
        aid = str(army.get("id") or "")
        job = next(
            (
                j for j in jobs
                if str(j.get("army") or "") == aid and (not j.get("workshop") or j.get("workshop") == "barracks")
            ),
            None,
        )
        due = job.get("due") if job else None
    if due is None:
        return None
    try:
        return int(due)
    except (TypeError, ValueError):
        return None


def _gear_label(gid: str, stock_pieces: list[dict[str, Any]]) -> str:
    for p in stock_pieces:
        if str(p.get("id") or "") == gid and p.get("label"):
            return str(p["label"])
    return GEAR_LABELS.get(gid, gid)


def scale_counts_proportionally(
    weights: dict[str, int],
    max_total: int,
    keys: tuple[str, ...] = SHARED_TROOP_ORDER,
) -> dict[str, int]:
    """Co tỷ lệ `weights` về đúng tổng `max_total` (Hamilton largest-remainder, số nguyên chính xác)."""
    cap = max(0, int(max_total or 0))
    clean = {k: max(0, int((weights or {}).get(k) or 0)) for k in keys}
    total = sum(clean.values())
    if cap <= 0 or total <= 0:
        return {k: 0 for k in keys}
    if total <= cap:
        return dict(clean)

    floored: dict[str, int] = {}
    remainders: dict[str, int] = {}
    for k in keys:
        q, r = divmod(clean[k] * cap, total)
        floored[k] = q
        remainders[k] = r
    rem = cap - sum(floored.values())
    if rem > 0:
        order = sorted(
            keys,
            key=lambda k: (-remainders[k], -clean[k], keys.index(k)),
        )
        for k in order:
            if rem <= 0:
                break
            if clean[k] > 0:
                floored[k] += 1
                rem -= 1
    return floored


def resolve_shared_squad_plan(
    army: dict[str, Any],
    shared_targets: dict[str, int],
) -> dict[str, Any]:
    """Tính mục tiêu & phần thiếu không phá hủy của 1 đội theo **Biên chế Chung** (Bộ/Kỵ/Cung).

    - Không giảm quân thừa và không động đến Công thành xa (`siege`).
    - Nếu tổng `shared_targets` > sức chứa Võ tướng: co theo tỷ lệ vừa `capacity`.
    - Nếu tổng phần thiếu vẫn > chỗ trống còn lại (`spare_load`, do quân thừa/Công thành xa chiếm chỗ):
      co tiếp phần bù theo tỷ lệ vừa `spare_load` và coi là đã hoàn tất định mức cho đội này.
    """
    cur = army_counts_by_kind(army)
    load, capacity = _army_load_and_capacity(army)
    spare_load = max(0, capacity - load)
    raw_shared = {k: max(0, int((shared_targets or {}).get(k) or 0)) for k in SHARED_TROOP_ORDER}
    shared_total = sum(raw_shared.values())

    scaled_by_capacity = False
    if capacity > 0 and shared_total > capacity:
        eff_target = scale_counts_proportionally(raw_shared, capacity, SHARED_TROOP_ORDER)
        scaled_by_capacity = True
    else:
        eff_target = dict(raw_shared)

    raw_deficit = {
        k: max(0, eff_target[k] - cur.get(k, 0))
        for k in SHARED_TROOP_ORDER
        if eff_target[k] > cur.get(k, 0)
    }

    scaled_by_spare = False
    deficit_total = sum(raw_deficit.values())
    if deficit_total > spare_load:
        scaled_def = scale_counts_proportionally(raw_deficit, spare_load, SHARED_TROOP_ORDER)
        deficit = {k: v for k, v in scaled_def.items() if v > 0}
        scaled_by_spare = True
    else:
        deficit = raw_deficit

    return {
        "effective_target": eff_target,
        "deficit": deficit,
        "scaled_by_capacity": scaled_by_capacity,
        "scaled_by_spare": scaled_by_spare,
        "capacity": capacity,
        "spare_load": spare_load,
    }


def refill_selected_squads(
    gateway: DThienHaGateway,
    city_id: str,
    state: dict[str, Any],
    army_ids: list[str],
    squad_targets: dict[str, dict[str, int]],
    *,
    refill_mode: str = "per_squad",
    shared_targets: Optional[dict[str, int]] = None,
    auto_recruit: bool = False,
    reserve_pop: int = 0,
    reserve_gold: int = 0,
    notify: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Tự động bù quân theo Định mức Biên chế từng đội hoặc Biên chế Chung (chỉ bù phần thiếu, không tháo/đổi Quân giới)."""
    city = state.get("city") or {}
    resolved_city = str(city_id or city.get("id") or "")
    mil = (state.get("services") or {}).get("military") or {}
    jobs = list(mil.get("jobs") or [])
    armies = [a for a in (mil.get("armies") or []) if isinstance(a, dict)]
    by_id = {str(a.get("id") or ""): a for a in armies}
    resources = state.get("resources") or {}
    available_pop = max(0, int(city.get("available") or 0))
    gold = max(0.0, float(resources.get("gold") or 0))
    b_copy = _best_barracks_copy(city)
    is_shared = str(refill_mode or "per_squad") == "shared"
    clean_shared = {k: max(0, int((shared_targets or {}).get(k) or 0)) for k in SHARED_TROOP_ORDER}

    if is_shared and sum(clean_shared.values()) <= 0:
        return {
            "refilled": [],
            "recruited": {},
            "complete": True,
            "unmet_reasons": [],
            "waiting_training_dues": [],
        }

    stock_map, stock_pieces = collect_gear_stock(mil)
    reserve_counts = _recruit_reserve_counts(mil.get("recruits") or [])
    recruitable = {u["type"]: u for u in _extract_available_units_for_city(mil, b_copy)}

    unmet_reasons: list[str] = []
    waiting_training_dues: list[int] = []
    editable_plans: list[dict[str, Any]] = []

    for aid in army_ids or []:
        aid_s = str(aid).strip()
        if not aid_s:
            continue

        target_raw: Optional[dict[str, int]] = None
        if not is_shared:
            target_raw = (squad_targets or {}).get(aid_s)
            if not isinstance(target_raw, dict):
                continue
            target = {k: max(0, int(target_raw.get(k) or 0)) for k in TROOP_ORDER}
            if sum(target.values()) <= 0:
                continue

        army = by_id.get(aid_s)
        if army is None:
            unmet_reasons.append(f"không tìm thấy đội {aid_s}")
            continue
        name = str(army.get("officerTitle") or aid_s)
        cur = army_counts_by_kind(army)
        scale_note = ""

        if is_shared:
            # Kiểm tra thiếu Võ tướng trước khi co theo sức chứa (capacity == 0 sẽ cho deficit rỗng)
            if not army.get("officer"):
                unmet_reasons.append(f"{name}: chưa có Võ tướng")
                continue
            shared_plan = resolve_shared_squad_plan(army, clean_shared)
            target = {k: shared_plan["effective_target"].get(k, 0) for k in TROOP_ORDER}
            deficit = dict(shared_plan["deficit"])
            if shared_plan["scaled_by_spare"]:
                scale_note = f"co phần bù theo chỗ trống {shared_plan['spare_load']:,}"
            elif shared_plan["scaled_by_capacity"]:
                scale_note = f"co tỷ lệ theo sức chứa {shared_plan['capacity']:,}"
        else:
            deficit = {k: max(0, target[k] - cur[k]) for k in TROOP_ORDER if target[k] > cur[k]}

        if not deficit:
            continue

        if army.get("wounded"):
            unmet_reasons.append(f"{name}: tướng trọng thương")
            continue
        if army.get("missingCore"):
            unmet_reasons.append(f"{name}: thiếu Lõi Công thành xa")
            continue
        if not bool(army.get("stationed", True)):
            unmet_reasons.append(f"{name}: đang ở ngoài thành")
            continue
        if str(army.get("status") or "") == "fighting":
            unmet_reasons.append(f"{name}: đang giao chiến")
            continue
        if is_army_locked_for_edit(army, jobs) or str(army.get("status") or "") == "training":
            due = _training_due_for_army(army, jobs)
            if due is not None:
                waiting_training_dues.append(due)
            unmet_reasons.append(f"{name}: đang luyện sĩ khí")
            continue
        if not army.get("officer"):
            unmet_reasons.append(f"{name}: chưa có Võ tướng")
            continue

        editable_plans.append(
            {
                "army": army,
                "army_id": aid_s,
                "name": name,
                "cur": cur,
                "target": target,
                "deficit": deficit,
                "scale_note": scale_note,
            }
        )

    if not editable_plans:
        return {
            "refilled": [],
            "recruited": {},
            "complete": len(unmet_reasons) == 0,
            "unmet_reasons": unmet_reasons,
            "waiting_training_dues": waiting_training_dues,
        }

    # Bước 1: tính nhu cầu bổ sung đã qua giới hạn sức chứa & tồn kho Quân giới đang mặc
    sim_stock = dict(stock_map)
    total_need_by_kind: dict[str, int] = {}
    planned_adds: list[dict[str, Any]] = []
    capacity_blocked: set[str] = set()
    gear_blocked: dict[str, set[str]] = {}

    for item in editable_plans:
        army = item["army"]
        cur = item["cur"]
        deficit = item["deficit"]
        load, capacity = _army_load_and_capacity(army)
        spare_load = max(0, capacity - load)
        groups = list(army.get("groups") or [])
        add_by_kind: dict[str, int] = {}
        final_counts = dict(cur)

        # Kiểm tra giới hạn sức chứa & quân giới theo từng binh chủng thiếu.
        # Không trừ sim_stock bên trong vòng lặp cùng 1 đội vì final_counts đã tích lũy
        # phần quân bổ sung của các binh chủng trước đó (tránh trừ đúp khi mặc chung Quân giới).
        gear_map = army_gear_by_kind(army)
        for fam in TROOP_ORDER:
            want = deficit.get(fam, 0)
            if want <= 0:
                continue
            weight = TROOP_LOAD_WEIGHT[fam]
            cap_allow = spare_load // weight
            allow = min(want, cap_allow)
            if cap_allow < want:
                if not is_shared:
                    capacity_blocked.add(item["name"])

            g_cap, bottlenecks = calc_gear_limited_troop_cap(groups, sim_stock, fam, final_counts)
            if g_cap is not None:
                # g_cap là tổng số quân tối đa binh chủng này được mang theo kho hiện có
                g_add = max(0, g_cap - cur[fam])
                if g_add < allow:
                    allow = g_add
                if g_add < want and bottlenecks:
                    gear_blocked.setdefault(item["name"], set()).update(
                        _gear_label(gid, stock_pieces) for gid in bottlenecks
                    )
            if allow > 0:
                add_by_kind[fam] = allow
                final_counts[fam] += allow
                spare_load -= allow * weight
                total_need_by_kind[fam] = total_need_by_kind.get(fam, 0) + allow

        # Sau khi tính xong toàn bộ binh chủng cho đội này, mới trừ phần Quân giới giữ chỗ khỏi sim_stock
        for fam, added_cnt in add_by_kind.items():
            for gid in (gear_map.get(fam) or []):
                if gid:
                    sim_stock[gid] = max(0, sim_stock.get(gid, 0) - added_cnt)

        planned_adds.append({**item, "add_by_kind": add_by_kind})

    # Bước 2: nếu bật auto_recruit và kho dự bị chưa đủ -> chiêu binh tôn trọng dự trữ Dân & Vàng
    recruited: dict[str, int] = {}
    if auto_recruit and total_need_by_kind:
        rem_pop = available_pop
        rem_gold = gold
        for fam in TROOP_ORDER:
            need_total = total_need_by_kind.get(fam, 0)
            have_res = reserve_counts.get(fam, 0)
            short = max(0, need_total - have_res)
            if short <= 0:
                continue
            spec = recruitable.get(fam)
            if spec is None or not spec.get("unlocked"):
                unmet_reasons.append(f"{TROOP_KINDS.get(fam, fam)}: Binh Trường chưa mở khóa chiêu binh")
                continue
            max_aff = calc_recruit_max(
                spec,
                rem_pop,
                rem_gold,
                reserve_pop=reserve_pop,
                reserve_gold=reserve_gold,
            )
            qty = min(short, max_aff)
            if qty > 0:
                uid = spec["id"]
                recruit_troops(gateway, resolved_city, uid, qty, barracks_copy=b_copy)
                recruited[fam] = qty
                reserve_counts[fam] = have_res + qty
                pop_cost = max(1, int(spec.get("population") or 1))
                gold_cost = max(0.0, float((spec.get("price") or {}).get("gold") or 0))
                rem_pop = max(0, rem_pop - qty * pop_cost)
                rem_gold = max(0.0, rem_gold - qty * gold_cost)
                notify(f"🪖 Tự chiêu binh bổ sung {qty:,} {TROOP_KINDS.get(fam, fam)} (Binh Trường #{b_copy}).")
            if qty < short:
                eff_pop = max(0, rem_pop - max(0, int(reserve_pop or 0)))
                pop_cost = max(1, int(spec.get("population") or 1))
                eff_gold = max(0.0, rem_gold - max(0, int(reserve_gold or 0)))
                gold_cost = max(0.0, float((spec.get("price") or {}).get("gold") or 0))
                lack_parts: list[str] = []
                if eff_pop // pop_cost < (short - qty):
                    lack_parts.append("Dân nhàn rỗi")
                if gold_cost > 0 and int(eff_gold // gold_cost) < (short - qty):
                    lack_parts.append("Vàng")
                lack_txt = "/".join(lack_parts) if lack_parts else "tài nguyên"
                unmet_reasons.append(f"{TROOP_KINDS.get(fam, fam)}: thiếu {lack_txt} để chiêu thêm {short - qty:,}")

        if recruited:
            # Đồng bộ lại kho dự bị thực tế trước khi save-army
            refreshed = gateway.get_state(city_id=resolved_city, full_sync=True)
            r_mil = (refreshed.get("services") or {}).get("military") or {}
            reserve_counts = _recruit_reserve_counts(r_mil.get("recruits") or [])

    # Bước 3: gửi save-army cho từng đội có thể bù >= 1 quân (giữ nguyên toàn bộ thiết lập & Quân giới)
    refilled: list[dict[str, Any]] = []
    avail_reserve = dict(reserve_counts)
    still_missing_any = False

    for item in planned_adds:
        army = item["army"]
        cur = item["cur"]
        deficit = item["deficit"]
        final_counts = dict(cur)
        actually_added: dict[str, int] = {}

        for fam in TROOP_ORDER:
            want = deficit.get(fam, 0)
            if want <= 0:
                continue
            planned = item["add_by_kind"].get(fam, 0)
            take = min(planned, avail_reserve.get(fam, 0))
            if take > 0:
                final_counts[fam] += take
                actually_added[fam] = take
                avail_reserve[fam] -= take
            if take < want:
                still_missing_any = True
                if avail_reserve.get(fam, 0) <= 0 and planned > take:
                    unmet_reasons.append(
                        f"{item['name']}: thiếu {want - take:,} {TROOP_KINDS.get(fam, fam)} dự bị"
                    )

        if actually_added:
            save_army(
                gateway,
                resolved_city,
                str(army.get("officer")),
                str(army.get("advisor")) if army.get("advisor") else None,
                final_counts,
                army_id=item["army_id"],
                default_formation=str(army.get("defaultFormation") or "truy"),
                default_tactic=str(army.get("defaultTactic") or "balanced"),
                retreat_below=int(army.get("retreatBelow") or 0),
                default_plan=str(army.get("defaultPlan") or ""),
            )
            detail = ", ".join(f"+{v:,} {TROOP_KINDS.get(k, k)}" for k, v in actually_added.items())
            note_suffix = f" ({item['scale_note']})" if item.get("scale_note") else ""
            notify(f"🔄 Tự bù quân đội {item['name']}: {detail}{note_suffix}.")
            refilled.append({"army_id": item["army_id"], "officer": item["name"], "added": actually_added})

    for name in sorted(capacity_blocked):
        unmet_reasons.append(f"{name}: chạm sức chứa Võ tướng")
    for name, labels in sorted(gear_blocked.items()):
        unmet_reasons.append(f"{name}: thiếu Quân giới ({', '.join(sorted(labels))})")

    # Loại bỏ trùng lặp nhưng giữ thứ tự
    dedup_reasons: list[str] = []
    seen_r: set[str] = set()
    for r in unmet_reasons:
        if r not in seen_r:
            seen_r.add(r)
            dedup_reasons.append(r)

    complete = (not still_missing_any) and (len(dedup_reasons) == 0)
    return {
        "refilled": refilled,
        "recruited": recruited,
        "complete": complete,
        "unmet_reasons": dedup_reasons,
        "waiting_training_dues": waiting_training_dues,
    }


def _waterfill_targets(
    counts: list[int],
    lows: list[int],
    highs: list[int],
) -> list[int]:
    """Tính mức quân cân bằng theo sức chứa (`lows[i] <= target[i] <= highs[i]`, tổng bảo toàn)."""
    total = sum(counts)
    lo_lv = min(lows)
    hi_lv = max(highs)
    best_lv = lo_lv
    while lo_lv <= hi_lv:
        mid = (lo_lv + hi_lv) // 2
        s = sum(min(hi, max(lo, mid)) for lo, hi in zip(lows, highs))
        if s <= total:
            best_lv = mid
            lo_lv = mid + 1
        else:
            hi_lv = mid - 1

    targets = [min(hi, max(lo, best_lv)) for lo, hi in zip(lows, highs)]
    rem = total - sum(targets)
    # Phân bổ phần dư (+1) ưu tiên đội đang nhiều quân hơn để giảm giao dịch không cần thiết
    order = sorted(range(len(counts)), key=lambda i: (-counts[i], i))
    for idx in order:
        if rem <= 0:
            break
        if targets[idx] < highs[idx]:
            targets[idx] += 1
            rem -= 1
    return targets


def plan_balance_transfers(
    armies: list[dict[str, Any]],
    selected_ids: list[str],
    jobs: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Lập kế hoạch San đều Quân (`transfer-troops`) giữa các đội đã tick.

    - Xử lý độc lập từng binh chủng (`TROOP_ORDER`).
    - Gom các đội có cùng chữ ký Quân giới (`normalize_gear_signature`); đội đang có 0 quân
      của binh chủng đó và còn sức chứa sẽ ghép vào nhóm tương thích có tổng quân lớn nhất.
    - Tôn trọng sức chứa Võ tướng và luôn để lại ít nhất 1 quân tổng trên đội chuyển (`release=False`).
    - Chỉ chuyển khi tồn tại cặp có thể chuyển làm giảm lệch từ `>= 2`.
    """
    sel_set = [str(a).strip() for a in (selected_ids or []) if str(a).strip()]
    by_id = {str(a.get("id") or ""): a for a in (armies or []) if isinstance(a, dict)}
    chosen: list[dict[str, Any]] = []
    seen: set[str] = set()
    for aid in sel_set:
        if aid in seen or aid not in by_id:
            continue
        seen.add(aid)
        chosen.append(by_id[aid])

    if len(chosen) < 2:
        return {"transfers": [], "waiting_training_dues": [], "skipped_reasons": []}

    job_list = list(jobs or [])
    waiting_training_dues: list[int] = []
    skipped_reasons: list[str] = []

    sim: dict[str, dict[str, Any]] = {}
    for a in chosen:
        aid = str(a.get("id") or "")
        counts = army_counts_by_kind(a)
        load, capacity = _army_load_and_capacity(a)
        sigs: dict[str, tuple[Optional[str], Optional[str], Optional[str]]] = {}
        mixed_kinds: set[str] = set()
        for fam in TROOP_ORDER:
            fam_groups = [
                g for g in (a.get("groups") or [])
                if _unit_kind_from_group(g) == fam and int(g.get("count") or 0) > 0
            ]
            if not fam_groups:
                continue
            s0 = normalize_gear_signature(fam_groups[0].get("gear"))
            if any(normalize_gear_signature(g.get("gear")) != s0 for g in fam_groups):
                mixed_kinds.add(fam)
            else:
                sigs[fam] = s0
        sim[aid] = {
            "id": aid,
            "name": str(a.get("officerTitle") or aid),
            "raw": a,
            "counts": counts,
            "units": sum(counts.values()),
            "load": load,
            "capacity": capacity,
            "sigs": sigs,
            "mixed_kinds": mixed_kinds,
            "eligible": is_army_eligible_for_transfer(a),
            "training": str(a.get("status") or "") == "training",
        }

    # Kiểm tra đội đang luyện sĩ khí có thực sự lệch quân >= 2 so với nhóm tương thích không
    for entry in sim.values():
        if not entry["training"]:
            continue
        has_imbalance = False
        for fam in TROOP_ORDER:
            if fam in entry["mixed_kinds"]:
                continue
            w = TROOP_LOAD_WEIGHT[fam]
            c_me = entry["counts"][fam]
            my_sig = entry["sigs"].get(fam)
            for other in sim.values():
                if other["id"] == entry["id"] or fam in other["mixed_kinds"]:
                    continue
                if not (other["eligible"] or other["training"]):
                    continue
                if other["counts"][fam] == 0 and c_me == 0:
                    continue
                o_sig = other["sigs"].get(fam)
                if my_sig is not None and o_sig is not None and my_sig != o_sig:
                    continue
                if abs(c_me - other["counts"][fam]) >= 2:
                    # Kiểm tra đội ít hơn có còn chỗ nhận (hoặc đang training)
                    low_e = entry if c_me < other["counts"][fam] else other
                    if (low_e["capacity"] - low_e["load"]) >= w:
                        has_imbalance = True
                        break
            if has_imbalance:
                break
        if has_imbalance:
            due = _training_due_for_army(entry["raw"], job_list)
            if due is not None:
                waiting_training_dues.append(due)
            skipped_reasons.append(f"{entry['name']}: đang luyện sĩ khí (chờ xong để san đều quân)")

    eligible = [e for e in sim.values() if e["eligible"]]
    if len(eligible) < 2:
        return {
            "transfers": [],
            "waiting_training_dues": waiting_training_dues,
            "skipped_reasons": skipped_reasons,
        }

    transfers: list[dict[str, Any]] = []
    for fam in TROOP_ORDER:
        weight = TROOP_LOAD_WEIGHT[fam]
        # Gom các đội có quân > 0 và không bị trộn bộ Quân giới theo chữ ký
        sig_groups: dict[tuple[Optional[str], Optional[str], Optional[str]], list[dict[str, Any]]] = {}
        zero_candidates: list[dict[str, Any]] = []
        for e in eligible:
            if fam in e["mixed_kinds"]:
                skipped_reasons.append(f"{e['name']}: {TROOP_KINDS[fam]} có nhiều bộ Quân giới khác nhau")
                continue
            cnt = e["counts"][fam]
            if cnt > 0:
                sig = e["sigs"][fam]
                sig_groups.setdefault(sig, []).append(e)
            elif (e["capacity"] - e["load"]) >= weight:
                zero_candidates.append(e)

        if not sig_groups:
            continue

        # Đội có 0 quân binh chủng này sẽ gia nhập nhóm tương thích có tổng quân lớn nhất
        if zero_candidates:
            largest_sig = max(
                sig_groups.keys(),
                key=lambda s: (sum(x["counts"][fam] for x in sig_groups[s]), len(sig_groups[s])),
            )
            if sum(x["counts"][fam] for x in sig_groups[largest_sig]) >= 2:
                sig_groups[largest_sig].extend(zero_candidates)

        for sig, group in sig_groups.items():
            if len(group) < 2:
                continue
            counts = [e["counts"][fam] for e in group]
            lows = [
                1 if (e["units"] - e["counts"][fam]) <= 0 else 0
                for e in group
            ]
            highs = [
                e["counts"][fam] + max(0, (e["capacity"] - e["load"]) // weight)
                for e in group
            ]
            # Phải có ít nhất một cặp donor->recv lệch >= 2 và chuyển được >= 1 quân
            can_improve = False
            for i in range(len(group)):
                if counts[i] <= lows[i]:
                    continue
                for j in range(len(group)):
                    if i == j or counts[j] >= highs[j]:
                        continue
                    if counts[i] - counts[j] >= 2:
                        can_improve = True
                        break
                if can_improve:
                    break
            if not can_improve:
                continue

            targets = _waterfill_targets(counts, lows, highs)
            donors = [(i, counts[i] - targets[i]) for i in range(len(group)) if counts[i] > targets[i]]
            recvs = [(i, targets[i] - counts[i]) for i in range(len(group)) if targets[i] > counts[i]]
            donors.sort(key=lambda x: (-x[1], x[0]))
            recvs.sort(key=lambda x: (-x[1], x[0]))

            di = 0
            ri = 0
            while di < len(donors) and ri < len(recvs):
                d_idx, d_surp = donors[di]
                r_idx, r_def = recvs[ri]
                qty = min(d_surp, r_def)
                if qty > 0:
                    src = group[d_idx]
                    dst = group[r_idx]
                    transfers.append(
                        {
                            "from_army_id": src["id"],
                            "from_name": src["name"],
                            "to_army_id": dst["id"],
                            "to_name": dst["name"],
                            "family": fam,
                            "quantity": int(qty),
                        }
                    )
                    src["counts"][fam] -= qty
                    src["units"] -= qty
                    src["load"] -= qty * weight
                    dst["counts"][fam] += qty
                    dst["units"] += qty
                    dst["load"] += qty * weight
                    if dst["counts"][fam] > 0 and fam not in dst["sigs"]:
                        dst["sigs"][fam] = sig
                d_surp -= qty
                r_def -= qty
                donors[di] = (d_idx, d_surp)
                recvs[ri] = (r_idx, r_def)
                if d_surp <= 0:
                    di += 1
                if r_def <= 0:
                    ri += 1

    return {
        "transfers": transfers,
        "waiting_training_dues": waiting_training_dues,
        "skipped_reasons": skipped_reasons,
    }


def balance_selected_squads(
    gateway: DThienHaGateway,
    city_id: str,
    state: dict[str, Any],
    army_ids: list[str],
    *,
    notify: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Thực thi San đều Quân (`transfer-troops`) giữa các đội đã tick."""
    city = state.get("city") or {}
    resolved_city = str(city_id or city.get("id") or "")
    mil = (state.get("services") or {}).get("military") or {}
    plan = plan_balance_transfers(
        mil.get("armies") or [],
        army_ids,
        jobs=mil.get("jobs") or [],
    )
    executed: list[dict[str, Any]] = []
    for move in plan["transfers"]:
        transfer_troops(
            gateway,
            resolved_city,
            move["from_army_id"],
            move["to_army_id"],
            move["family"],
            move["quantity"],
            release=False,
        )
        notify(
            f"⚖️ San đều quân: {move['from_name']} → {move['to_name']} "
            f"({move['quantity']:,} {TROOP_KINDS.get(move['family'], move['family'])})."
        )
        executed.append(move)

    return {
        "transfers": executed,
        "waiting_training_dues": plan["waiting_training_dues"],
        "skipped_reasons": plan["skipped_reasons"],
    }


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


def provision_squads(
    gateway: DThienHaGateway,
    city_id: str,
    *,
    num_armies: int = 3,
    infantry_per_army: int = 1000,
    archery_per_army: int = 1000,
    cavalry_per_army: int = 0,
    siege_per_army: int = 0,
    require_advisor: bool = True,
    default_formation: str = "truy",
    default_tactic: str = "assault",
    retreat_below: int = 0,
    default_plan: str = "",
    notify: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Biên chế đủ `num_armies` đội quân (mỗi đội gồm số Bộ/Cung/Kỵ/Công thành xa chỉ định, kèm Võ tướng & Mưu sĩ)."""
    if num_armies < 1:
        raise ValueError("num_armies phải >= 1.")

    target_units: dict[str, int] = {}
    if infantry_per_army > 0:
        target_units["infantry"] = int(infantry_per_army)
    if archery_per_army > 0:
        target_units["archery"] = int(archery_per_army)
    if cavalry_per_army > 0:
        target_units["cavalry"] = int(cavalry_per_army)
    if siege_per_army > 0:
        target_units["siege"] = int(siege_per_army)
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
                for k in [k for k, v in current_holders.items() if v == item["army_id"] and item["army_id"]]:
                    del current_holders[k]
                if item["army_id"]:
                    current_holders[oid] = item["army_id"]
                    if adv_id:
                        current_holders[adv_id] = item["army_id"]
                progressed = True
                break
        if not progressed:
            pending.sort(key=lambda x: (0 if x["army_id"] else 1))
            ordered.append(pending.pop(0))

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
                default_plan=default_plan,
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
