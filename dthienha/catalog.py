"""Danh mục tĩnh & công thức chính xác trích xuất từ bundle production play.dgamethienha.xyz."""

import math
from typing import Any, Optional

DEFAULT_BASE_URL = "https://play.dgamethienha.xyz"
MAX_TECH_LEVEL = 35
MAX_RESEARCH_QUEUE = 3
MAX_CAMPAIGN_STAGE = 500
MAX_CAMPAIGN_ARMIES = 10

# 18 loại công trình (At catalog)
BUILDING_CATALOG: dict[str, dict[str, str]] = {
    "court": {"label": "Quan Phủ", "district": "core"},
    "homes": {"label": "Nhà Dân", "district": "civil"},
    "census": {"label": "Dân Chính Sở", "district": "civil"},
    "clinic": {"label": "Y Quán", "district": "civil"},
    "works": {"label": "Võ Tướng Phủ", "district": "government"},
    "recruitment": {"label": "Văn Tướng Phủ", "district": "government"},
    "search": {"label": "Tầm Hiền Các", "district": "government"},
    "academy": {"label": "Đại Học Điện", "district": "government"},
    "chronicle": {"label": "Sử Quán", "district": "government"},
    "barracks": {"label": "Binh Trường", "district": "military"},
    "armory": {"label": "Xưởng Khôi Giáp", "district": "military"},
    "weapons": {"label": "Xưởng Vũ Khí", "district": "military"},
    "stables": {"label": "Xưởng Mã xa", "district": "military"},
    "granary": {"label": "Chợ", "district": "trade"},
    "depot": {"label": "Vật Tư Khố", "district": "trade"},
    "transport": {"label": "Trạm Vận Tải", "district": "trade"},
    "wall": {"label": "Tường Thành", "district": "defense"},
    "watch": {"label": "Vọng Lâu", "district": "defense"},
}

BUILDING_LABELS: dict[str, str] = {k: v["label"] for k, v in BUILDING_CATALOG.items()}

# 21 khoa kỹ nghiên cứu được tại Đại Học Điện (ao & vc catalog)
TECH_CATALOG: dict[str, dict[str, str]] = {
    # Kinh tế
    "construction": {"label": "Kiến thiết", "category": "economy"},
    "farming": {"label": "Canh tác", "category": "economy"},
    "logging": {"label": "Đốn gỗ", "category": "economy"},
    "quarrying": {"label": "Khai thác đá", "category": "economy"},
    "metalworking": {"label": "Khai thác kim loại", "category": "economy"},
    "housing": {"label": "Cư trú", "category": "economy"},
    "storage": {"label": "Tích trữ", "category": "economy"},
    # Binh chủng
    "infantryMovement": {"label": "Hành quân Bộ", "category": "troops"},
    "infantryResistance": {"label": "Bộ kháng Cung", "category": "troops"},
    "infantryExpertise": {"label": "Chuyên Giáp", "category": "troops"},
    "cavalryMovement": {"label": "Hành quân Kỵ", "category": "troops"},
    "cavalryResistance": {"label": "Kỵ kháng Bộ", "category": "troops"},
    "cavalryExpertise": {"label": "Chuyên Ngựa", "category": "troops"},
    "archeryMovement": {"label": "Hành quân Cung", "category": "troops"},
    "archeryResistance": {"label": "Cung kháng Kỵ", "category": "troops"},
    "archeryExpertise": {"label": "Chuyên Vũ khí", "category": "troops"},
    # Chỉ huy
    "leadership": {"label": "Thống lĩnh", "category": "command"},
    # Hậu cần
    "armorForge": {"label": "Chế tạo Giáp", "category": "logistics"},
    "mountForge": {"label": "Chế tạo Ngựa", "category": "logistics"},
    "weaponForge": {"label": "Chế tạo Vũ khí", "category": "logistics"},
    "encampment": {"label": "Doanh trại", "category": "logistics"},
}

TECH_LABELS: dict[str, str] = {k: v["label"] for k, v in TECH_CATALOG.items()}

TROOP_SPECIALTY_TECHS: frozenset[str] = frozenset(
    {
        "infantryMovement",
        "infantryResistance",
        "infantryExpertise",
        "cavalryMovement",
        "cavalryResistance",
        "cavalryExpertise",
        "archeryMovement",
        "archeryResistance",
        "archeryExpertise",
    }
)

_KF_CONSTRUCTION = (
    11, 11, 22, 28, 36, 46, 60, 76, 98, 126,
    179, 256, 411, 653, 1023, 1593, 2462, 3784, 5783, 8800,
    16253, 29182, 51331, 88880, 152000, 240038, 368547, 554304, 820656, 1200000,
    1653325, 2246785, 3019829, 4022411, 5317521,
)
_KF_RESOURCE = (
    11, 11, 20, 26, 33, 43, 54, 70, 89, 114,
    162, 231, 371, 588, 923, 1434, 2217, 3406, 5205, 7920,
    14628, 26267, 46202, 79996, 136800, 216038, 331694, 498874, 738598, 1080000,
    1488001, 2022110, 2717848, 3620182, 4785924,
)
_KF_CIVIC = (
    8, 8, 14, 18, 22, 29, 36, 47, 60, 76,
    108, 154, 248, 393, 615, 957, 1479, 2272, 3471, 5280,
    9754, 17511, 30803, 53330, 91200, 144029, 221133, 332582, 492401, 720000,
    992000, 1348077, 1811906, 2413459, 3190690,
)
_KF_TROOP_SPEC = (
    6, 6, 12, 15, 19, 24, 30, 39, 50, 63,
    90, 129, 206, 326, 513, 798, 1232, 1892, 2893, 4400,
    8126, 14594, 25667, 44442, 76000, 120024, 184279, 277152, 410335, 600000,
    826667, 1123403, 1509914, 2011218, 2658896,
)
_KF_LEADERSHIP = (
    9, 9, 17, 22, 28, 36, 45, 58, 74, 95,
    135, 193, 309, 490, 769, 1196, 1848, 2839, 4339, 6600,
    12190, 21890, 38502, 66665, 114000, 180034, 276416, 415731, 615499, 900000,
    1240005, 1685099, 2264872, 3016815, 3988311,
)
_KF_FORGE = (
    10, 10, 18, 23, 30, 38, 48, 62, 79, 101,
    144, 206, 330, 523, 820, 1275, 1971, 3028, 4628, 7040,
    13003, 23349, 41069, 71107, 121600, 192034, 294840, 443443, 656532, 960000,
    1322667, 1797436, 2415868, 3217941, 4254177,
)
_KF_ENCAMPMENT = (
    5, 5, 9, 12, 15, 19, 24, 31, 40, 51,
    72, 103, 165, 261, 410, 638, 986, 1514, 2314, 3520,
    6502, 11676, 20534, 35554, 60800, 96019, 147420, 221722, 328270, 480000,
    661334, 898718, 1207934, 1608977, 2127116,
)

KF_TABLE: dict[str, tuple[int, ...]] = {
    "construction": _KF_CONSTRUCTION,
    "farming": _KF_RESOURCE,
    "logging": _KF_RESOURCE,
    "quarrying": _KF_RESOURCE,
    "metalworking": _KF_RESOURCE,
    "housing": _KF_CIVIC,
    "storage": _KF_CIVIC,
    "infantryMovement": _KF_TROOP_SPEC,
    "infantryResistance": _KF_TROOP_SPEC,
    "infantryExpertise": _KF_TROOP_SPEC,
    "cavalryMovement": _KF_TROOP_SPEC,
    "cavalryResistance": _KF_TROOP_SPEC,
    "cavalryExpertise": _KF_TROOP_SPEC,
    "archeryMovement": _KF_TROOP_SPEC,
    "archeryResistance": _KF_TROOP_SPEC,
    "archeryExpertise": _KF_TROOP_SPEC,
    "leadership": _KF_LEADERSHIP,
    "armorForge": _KF_FORGE,
    "mountForge": _KF_FORGE,
    "weaponForge": _KF_FORGE,
    "encampment": _KF_ENCAMPMENT,
}

RESEARCH_GOLD_SCALE = 20


def calc_research_gold(subject: str, next_level: int) -> int:
    """Tính chính xác chi phí Vàng nghiên cứu (hàm k1 trong play-ANGR2TOV.js)."""
    if subject not in KF_TABLE:
        raise ValueError(f"Khoa kỹ không được hỗ trợ: {subject}")
    if not isinstance(next_level, int) or next_level < 1 or next_level > MAX_TECH_LEVEL:
        raise ValueError(f"Cấp nghiên cứu không hợp lệ: {next_level} (1..{MAX_TECH_LEVEL})")
    base = KF_TABLE[subject][next_level - 1]
    multiplier = 6 if subject in TROOP_SPECIALTY_TECHS else 3
    return base * multiplier * RESEARCH_GOLD_SCALE


# 3 chiến dịch Thảo Phạt (Yn catalog)
CAMPAIGN_CATALOG: dict[str, dict[str, Any]] = {
    "grass-bandits": {"title": "Sơn tặc", "chapter": 0, "max_stage": MAX_CAMPAIGN_STAGE},
    "raiders": {"title": "Đổng Trác", "chapter": 1, "max_stage": MAX_CAMPAIGN_STAGE},
    "mountain-bandits": {"title": "Quan Độ", "chapter": 2, "max_stage": MAX_CAMPAIGN_STAGE},
}
CAMPAIGN_LABELS: dict[str, str] = {k: v["title"] for k, v in CAMPAIGN_CATALOG.items()}

STAGE_MODES: dict[str, str] = {
    "auto_next": "Tự tiến ải mới nhất",
    "repeat_cleared": "Đánh lại ải đã qua",
    "fixed": "Cố định số ải",
}


def allowed_campaign_stages(cleared: int) -> list[int]:
    """Trả về danh sách ải hợp lệ theo số ải đã vượt (hàm hc trong play-ANGR2TOV.js)."""
    if not isinstance(cleared, int) or isinstance(cleared, bool) or cleared < 0 or cleared > MAX_CAMPAIGN_STAGE:
        return []
    return [lvl for lvl in (cleared - 1, cleared, cleared + 1) if 1 <= lvl <= MAX_CAMPAIGN_STAGE]


FORMATIONS: dict[str, str] = {
    "auto": "Từng đội",
    "truy": "Trùy hình",
    "cau": "Câu hình",
    "co": "Cơ hình",
    "hac-duc": "Hạc Dực",
    "ngu-lan": "Ngư Lân",
}

# Khắc chế trận hình (theo mô tả `tn` trong play-ANGR2TOV.js):
# truy > co, cau > hac-duc, co > ngu-lan, hac-duc > truy, ngu-lan > cau
FORMATION_CYCLE: tuple[str, ...] = ("truy", "co", "ngu-lan", "cau", "hac-duc")
_FORMATION_INDEX: dict[str, int] = {fmt: idx for idx, fmt in enumerate(FORMATION_CYCLE)}

FORMATION_COUNTER: dict[str, str] = {
    "co": "truy",
    "hac-duc": "cau",
    "ngu-lan": "co",
    "truy": "hac-duc",
    "cau": "ngu-lan",
}

TARGET_MODES: dict[str, str] = {
    "spread": "Phân bổ đồng đều",
    "focus_weakest": "Dồn địch ít quân nhất",
    "focus_strongest": "Dồn địch đông quân nhất",
}

BATTLE_PHASE_LABELS: dict[str, str] = {
    "march": "Đang hành quân",
    "orders": "Chờ ra lệnh",
    "play": "Đang giao chiến",
    "wait": "Đang xử lý hiệp",
    "return": "Đang rút về",
    "done": "Đã kết thúc",
}


def counter_formation(foe_formation: str, fallback: str = "truy") -> str:
    """Trả về trận hình khắc chế trận hình của địch."""
    return FORMATION_COUNTER.get(str(foe_formation or ""), fallback)


def formation_score(ally_fmt: str, foe_fmt: str) -> float:
    """Trả hệ số tương khắc 5x5 giữa `ally_fmt` và `foe_fmt` (1.2 khắc -> 0.8 bị khắc)."""
    a = _FORMATION_INDEX.get(str(ally_fmt or ""))
    f = _FORMATION_INDEX.get(str(foe_fmt or ""))
    if a is None or f is None:
        return 1.0
    dist = (f - a) % 5
    return {0: 1.0, 1: 1.2, 2: 0.9, 3: 1.1, 4: 0.8}[dist]


def formation_matchup_label(ally_fmt: str, foe_fmt: str) -> str:
    """Trả nhãn ưu thế tiếng Việt giữa trận hình ta và địch."""
    if str(ally_fmt or "") not in _FORMATION_INDEX or str(foe_fmt or "") not in _FORMATION_INDEX:
        return "—"
    score = formation_score(ally_fmt, foe_fmt)
    if score >= 1.2:
        return "✅ Khắc chế"
    if score >= 1.1:
        return "↗️ Ưu thế"
    if score <= 0.8:
        return "⚠️ Bị khắc"
    if score <= 0.9:
        return "↘️ Hơi yếu"
    return "➖ Hòa"


def best_formation_against_pool(
    weighted_foes: list[tuple[str, float]],
    fallback: str = "truy",
) -> str:
    """Chọn trận hình có tổng điểm tương khắc 5x5 cao nhất trước tập hợp đội địch."""
    valid = [
        (str(fmt), max(1.0, float(weight or 0.0)))
        for fmt, weight in (weighted_foes or [])
        if str(fmt or "") in _FORMATION_INDEX
    ]
    if not valid:
        return fallback
    best_fmt = fallback if fallback in _FORMATION_INDEX else FORMATION_CYCLE[0]
    best_score = -1.0
    candidates = [best_fmt] + [fmt for fmt in FORMATION_CYCLE if fmt != best_fmt]
    for cand in candidates:
        score = sum(formation_score(cand, f_fmt) * w for f_fmt, w in valid)
        if score > best_score + 1e-9:
            best_score = score
            best_fmt = cand
    return best_fmt


ADVISOR_PLANS: dict[str, str] = {
    "ambush": "Đột kích",
    "onslaught": "Mãnh công",
    "flood": "Thủy công",
    "fire": "Hỏa tiễn",
    "counter": "Phản kế",
}
ADVISOR_PLAN_OPTIONS: dict[str, str] = {
    "": "Tắt",
    "auto": "Tự động",
    **ADVISOR_PLANS,
}
ADVISOR_PLAN_HP_COST = 200

TACTICS: dict[str, str] = {
    "auto": "Từng đội",
    "balanced": "Đánh thường",
    "assault": "Mãnh kích",
    "guard": "Cố thủ",
    "duel": "Đơn đấu",
}

SPEED_BUILD_MODES: dict[str, str] = {
    "half": "Giảm 50% thời gian còn lại",
    "hour": "Giảm 1 giờ xây dựng",
}

TRAIN_MORALE_GOALS: dict[str, str] = {
    "0": "1 lượt (mặc định)",
    "60": "60 sĩ khí",
    "80": "80 sĩ khí",
    "100": "100 sĩ khí",
}

CIVIC_AID_CATALOG: dict[str, dict[str, Any]] = {
    "alms": {"label": "Phát chẩn", "relief": 5, "gold": 0.5, "grain": 0.0},
    "prayer": {"label": "Cầu phúc", "relief": 10, "gold": 1.0, "grain": 1.0},
    "ceremony": {"label": "Tế thiên", "relief": 20, "gold": 2.5, "grain": 2.5},
}
CIVIC_AID_LABELS: dict[str, str] = {k: v["label"] for k, v in CIVIC_AID_CATALOG.items()}

ARENA_MAX_TROOPS = 10000
ARENA_MAX_PLAYERS = 32
ARENA_MAX_ROUNDS = 10
ARENA_DUEL_HP_COST = 500
ARENA_CORE_GEAR_ID = "gear:core:1"

ARENA_TROOP_KINDS: dict[str, str] = {
    "infantry": "Bộ binh",
    "archery": "Cung thủ",
    "cavalry": "Kỵ binh",
    "siege": "Công thành xa",
}

ARENA_MAIN_GEAR_TYPE: dict[str, str] = {
    "infantry": "armor",
    "archery": "weapon",
    "cavalry": "mount",
    "siege": "core",
}

ARENA_GEARS: dict[str, dict[str, str]] = {
    "gear:armor:5": {"id": "gear:armor:5", "type": "armor", "label": "Kim Lân Trọng Giáp"},
    "gear:weapon:5": {"id": "gear:weapon:5", "type": "weapon", "label": "Bộ Binh Khí Kim Long"},
    "gear:mount:5": {"id": "gear:mount:5", "type": "mount", "label": "Xích Thố"},
}

ARENA_FORMATIONS: dict[str, str] = {k: FORMATIONS[k] for k in FORMATION_CYCLE}

ARENA_TACTICS: dict[str, str] = {
    "balanced": "Đánh thường",
    "assault": "Mãnh kích",
    "guard": "Cố thủ",
    "duel": "Đơn đấu",
}

ARENA_DEFAULT_PLAN_OPTIONS: dict[str, str] = {
    "": "Không dùng",
    **ADVISOR_PLANS,
}

ARENA_ADVISOR_PLANS: dict[str, str] = {
    "": "Không dùng",
    "auto": "Tự động (Hiệp 1 Thủy công → Đột kích/Mãnh công)",
    **ADVISOR_PLANS,
}

ARENA_SESSIONS: dict[str, str] = {
    "all": "Tất cả (11:00 & 20:00)",
    "morning": "Chỉ giải sáng (11:00)",
    "evening": "Chỉ giải tối (20:00)",
}

ARENA_PHASE_LABELS: dict[str, str] = {
    "waiting": "Chờ mở đăng ký",
    "open": "Đang mở đăng ký",
    "locked": "Đã chốt sổ / Sắp đấu",
}

ARENA_LIVE_STATUS_LABELS: dict[str, str] = {
    "fight": "Đang thi đấu",
    "bye": "Miễn đấu vòng này",
    "win": "Thắng trận",
    "bronze": "Chờ tranh hạng ba",
    "loss": "Đã dừng bước",
    "out": "Đã dừng bước",
    "watch": "Giải đang diễn ra",
}

TASK_LABELS: dict[str, str] = {
    "building": "Xây dựng",
    "research": "Nghiên cứu",
    "thaophat": "Thảo phạt",
    "battle": "Chiến trường",
    "arena": "Lôi đài",
}

LOG_CHANNEL_LABELS: dict[str, str] = {
    "": "Tất cả kênh",
    "building": "Xây dựng",
    "research": "Nghiên cứu",
    "thaophat": "Thảo phạt",
    "battle": "Chiến trường",
    "arena": "Lôi đài",
    "system": "Hệ thống",
}


def calc_civic_aid(aid_id: str, city_id: str, people_cap: int, anger: float) -> Optional[dict[str, Any]]:
    """Tính chi phí và chuỗi option cho hành động civic-aid (hàm f1 trong play-ANGR2TOV.js)."""
    spec = CIVIC_AID_CATALOG.get(aid_id)
    if not spec or not isinstance(people_cap, int) or people_cap < 1 or anger < 0:
        return None
    charges: dict[str, int] = {"gold": math.ceil(people_cap * spec["gold"])}
    if spec["grain"]:
        charges["grain"] = math.ceil(people_cap * spec["grain"])
    anger_str = str(int(anger)) if float(anger).is_integer() else str(anger)
    return {
        "id": aid_id,
        "label": spec["label"],
        "relief": spec["relief"],
        "charges": charges,
        "after": max(0, anger - spec["relief"]),
        "option": f"{city_id}:{people_cap}:{anger_str}",
    }


def calc_morale_gain(barracks_level: int) -> int:
    """Sĩ khí tăng mỗi lượt huấn luyện (hàm Yr trong play-ANGR2TOV.js)."""
    return 10 + (max(1, int(barracks_level)) - 1) // 3


def barracks_slots_for_level(level: int) -> int:
    """Số suất huấn luyện của 1 Binh Trường (hàm Ch trong play-ANGR2TOV.js)."""
    lv = int(level or 0)
    return min(4, 1 + lv // 10) if lv > 0 else 0


def barracks_training_slots(buildings: list[dict[str, Any]], jobs: list[dict[str, Any]]) -> dict[str, Any]:
    """Tính tổng suất, số suất trống và suất kế tiếp (hàm wf trong play-ANGR2TOV.js)."""
    schools = sorted(
        [
            b for b in (buildings or [])
            if b.get("type") == "barracks" and int(b.get("copy") or 0) in (1, 2) and int(b.get("level") or 0) > 0
        ],
        key=lambda b: (-int(b.get("level") or 0), int(b.get("copy") or 1)),
    )
    slots: list[dict[str, int]] = []
    for s in schools:
        copy_num = int(s.get("copy") or 1)
        lv = int(s.get("level") or 0)
        for idx in range(barracks_slots_for_level(lv)):
            slots.append({"slot": copy_num + 2 * idx, "school": copy_num, "level": lv})
    busy_copies = {
        int(j.get("copy") or 0) for j in (jobs or []) if j.get("workshop") == "barracks"
    }
    free_slots = [sl for sl in slots if sl["slot"] not in busy_copies]
    return {
        "total": len(slots),
        "free": len(free_slots),
        "next": free_slots[0] if free_slots else None,
    }


def effective_train_goal(barracks_level: int, current_morale: int, desired_goal: int) -> int:
    """Chọn `goal` hợp lệ cho `train-army` (khớp `h = [0,60,80,100].filter(w => !w || w > l + Yr(e))`)."""
    goal = int(desired_goal or 0)
    if goal > 0 and (int(current_morale) + calc_morale_gain(barracks_level)) >= goal:
        return 0
    return goal


def resolve_auto_train_goal(train_morale_goal: int, min_morale: int) -> int:
    """Chọn gói luyện hợp lệ cho auto-train để không kẹt khi `train_morale_goal < min_morale`."""
    goal = int(train_morale_goal or 0)
    if goal == 0:
        return 0
    floor = max(20, min(100, int(min_morale)))
    if goal >= floor:
        return goal
    for milestone in (60, 80, 100):
        if milestone >= floor:
            return milestone
    return 100


def calc_train_morale(
    barracks_level: int,
    people: int,
    current_morale: int,
    goal: int,
    quick_remaining: int = 0,
) -> dict[str, int]:
    """Tính số lượt, quick, lượng sĩ khí tăng và Lương tiêu hao (hàm Tf trong play-ANGR2TOV.js)."""
    gain = calc_morale_gain(barracks_level)
    target = goal if goal else current_morale + gain
    rounds = max(0, math.ceil((min(100, target) - current_morale) / gain))
    if people <= 150 and current_morale < 60:
        quick = min(max(0, int(quick_remaining)), rounds, math.ceil((60 - current_morale) / gain))
    else:
        quick = 0
    grain = math.ceil(max(0, people) / 2) * rounds
    return {
        "rounds": rounds,
        "quick": quick,
        "amount": gain * rounds,
        "grain": grain,
        "goal": goal,
    }
