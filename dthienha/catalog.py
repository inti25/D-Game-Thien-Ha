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
    "craft": "Quân giới",
    "thaophat": "Thảo phạt",
    "binhman": "Bình Man",
    "goiman": "Gọi Man",
    "battle": "Chiến trường",
    "arena": "Lôi đài",
    "welfare": "Phúc lợi",
    "tutorial": "Tân thủ",
}

ONLINE_GIFT_STEPS: tuple[int, ...] = (1, 5, 10, 20, 30, 45, 60)

RESOURCE_LABELS: dict[str, str] = {
    "grain": "Lương",
    "wood": "Gỗ",
    "stone": "Đá",
    "iron": "KL",
    "gold": "Vàng",
}

LOG_CHANNEL_LABELS: dict[str, str] = {
    "": "Tất cả kênh",
    "building": "Xây dựng",
    "research": "Nghiên cứu",
    "craft": "Quân giới",
    "thaophat": "Thảo phạt",
    "binhman": "Bình Man",
    "goiman": "Gọi Man",
    "battle": "Chiến trường",
    "arena": "Lôi đài",
    "welfare": "Phúc lợi",
    "tutorial": "Tân thủ",
    "system": "Hệ thống",
}


# ---------------------------------------------------------------------------
# Xưởng Quân giới & 16 loại Quân giới (khớp bundle play.dgamethienha.xyz)
# ---------------------------------------------------------------------------

WORKSHOP_CATALOG: dict[str, dict[str, Any]] = {
    "armory": {"label": "Xưởng Khôi Giáp", "gear_types": ("armor",)},
    "weapons": {"label": "Xưởng Vũ Khí", "gear_types": ("weapon",)},
    "stables": {"label": "Xưởng Mã xa", "gear_types": ("mount", "core")},
}
WORKSHOP_LABELS: dict[str, str] = {k: v["label"] for k, v in WORKSHOP_CATALOG.items()}

GEAR_TYPE_TO_WORKSHOP: dict[str, str] = {
    "armor": "armory",
    "weapon": "weapons",
    "mount": "stables",
    "core": "stables",
}

GEAR_FORGE_TECH: dict[str, str] = {
    "armor": "armorForge",
    "weapon": "weaponForge",
    "mount": "mountForge",
    "core": "",
}

GEAR_TIER_ROMAN: tuple[str, ...] = ("I", "II", "III", "IV", "V")


def _js_round(value: float) -> int:
    """Làm tròn kiểu JavaScript Math.round() cho số không âm (tránh banker's rounding)."""
    if value >= 0:
        return int(math.floor(value + 0.5))
    return -int(math.floor(-value + 0.5))


def _build_gear_catalog() -> dict[str, dict[str, Any]]:
    base_costs: dict[str, dict[str, int]] = {
        "armor": {"wood": 7, "stone": 5, "iron": 12, "gold": 2},
        "weapon": {"wood": 10, "stone": 5, "iron": 16, "gold": 2},
        "mount": {"grain": 30, "wood": 10, "stone": 3, "iron": 3, "gold": 2},
    }
    names: dict[str, tuple[str, ...]] = {
        "armor": (
            "Bì Giáp",
            "Huyền Thiết Giáp",
            "Long Lân Giáp",
            "Ô Kim Sơn Văn Giáp",
            "Kim Lân Trọng Giáp",
        ),
        "weapon": (
            "Bộ Binh Khí Tinh Thiết",
            "Bộ Binh Khí Bạch Ngân",
            "Bộ Binh Khí Xích Diễm",
            "Bộ Binh Khí Bích Ngọc",
            "Bộ Binh Khí Kim Long",
        ),
        "mount": (
            "Chiến Mã",
            "Hãn Huyết Mã",
            "Ô Chuy",
            "Bạch Long Mã",
            "Xích Thố",
        ),
    }
    required_levels = (1, 8, 16, 24, 32)
    catalog: dict[str, dict[str, Any]] = {}
    for gtype in ("armor", "weapon", "mount"):
        workshop = GEAR_TYPE_TO_WORKSHOP[gtype]
        bcost = base_costs[gtype]
        for idx, label in enumerate(names[gtype]):
            tier = idx + 1
            factor = 1.8 ** idx
            gid = f"gear:{gtype}:{tier}"
            catalog[gid] = {
                "id": gid,
                "type": gtype,
                "tier": tier,
                "workshop": workshop,
                "label": label,
                "required": required_levels[idx],
                "research_required": idx * 8,
                "batch_seconds": _js_round(30 * factor),
                "cost": {k: _js_round(v * factor) for k, v in bcost.items() if v > 0},
            }
    catalog[ARENA_CORE_GEAR_ID] = {
        "id": ARENA_CORE_GEAR_ID,
        "type": "core",
        "tier": 1,
        "workshop": "stables",
        "label": "Lõi Công thành xa",
        "required": 1,
        "research_required": 0,
        "batch_seconds": 300,
        "cost": {"grain": 100, "wood": 100, "stone": 100, "iron": 100, "gold": 100},
    }
    return catalog


GEAR_CATALOG: dict[str, dict[str, Any]] = _build_gear_catalog()
GEAR_LABELS: dict[str, str] = {gid: g["label"] for gid, g in GEAR_CATALOG.items()}
GEAR_ORDER: tuple[str, ...] = tuple(GEAR_CATALOG.keys())


def workshop_max_batch(workshop_level: int) -> int:
    """Số lượng tối đa mỗi mẻ chế tạo theo cấp xưởng (hàm Ll trong bundle)."""
    return 1000 * max(0, int(workshop_level or 0))


def workshop_speed_bonus(workshop_level: int) -> int:
    """Phần trăm tăng tốc chế tạo theo cấp xưởng (hàm Is trong bundle)."""
    return 10 * max(0, int(workshop_level or 0) - 1)


def forge_tech_level_for_gear(tech_map: Optional[dict[str, Any]], gear_type: str) -> int:
    """Đọc cấp khoa kỹ chế tạo tương ứng loại quân giới (hàm Es trong bundle)."""
    gtype = str(gear_type or "")
    if gtype == "core":
        return 0
    tmap = tech_map if isinstance(tech_map, dict) else {}
    tech_key = GEAR_FORGE_TECH.get(gtype, f"{gtype}Forge")
    raw = tmap.get(tech_key)
    if raw is None:
        raw = tmap.get("forge", 0)
    try:
        lv = int(raw or 0)
    except (TypeError, ValueError):
        lv = 0
    return max(0, min(MAX_TECH_LEVEL, lv))


def is_gear_unlocked(gear_id: str, workshop_level: int, forge_tech_level: int) -> bool:
    """Kiểm tra điều kiện mở khóa chế tạo theo cấp xưởng & khoa kỹ (hàm qh trong bundle)."""
    spec = GEAR_CATALOG.get(str(gear_id or ""))
    if not spec:
        return False
    return int(workshop_level or 0) >= int(spec["required"]) and int(forge_tech_level or 0) >= int(
        spec["research_required"]
    )


def calc_craft_quote(
    gear_id: str,
    quantity: int,
    workshop_level: int,
    forge_tech_level: int = 0,
    *,
    cost_override: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Tính chi phí và thời gian chế tạo (hàm Ih trong bundle)."""
    spec = GEAR_CATALOG.get(str(gear_id or ""))
    if not spec:
        raise ValueError(f"Quân giới không hợp lệ: {gear_id}")
    qty = max(0, int(quantity))
    discount_pct = (
        100
        if spec["type"] == "core"
        else 100 - 2 * max(0, min(MAX_TECH_LEVEL, int(forge_tech_level or 0)))
    )
    base_cost = cost_override if isinstance(cost_override, dict) and cost_override else spec["cost"]
    unit_cost: dict[str, int] = {}
    for k, v in base_cost.items():
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if fv > 0:
            unit_cost[str(k)] = math.ceil(fv * discount_pct / 100.0)
    total_cost = {k: v * qty for k, v in unit_cost.items()}
    unit_ms = math.ceil(int(spec["batch_seconds"]) * 100000 / (100 + workshop_speed_bonus(workshop_level)))
    return {
        "cost": total_cost,
        "unit_cost": unit_cost,
        "duration_ms": qty * unit_ms,
        "unit_ms": unit_ms,
    }


def calc_craft_max_affordable(
    gear_id: str,
    workshop_level: int,
    forge_tech_level: int,
    resources: Optional[dict[str, Any]],
    reserve: Optional[dict[str, Any]] = None,
    *,
    cost_override: Optional[dict[str, Any]] = None,
) -> int:
    """Tính số lượng tối đa có thể chế với tài nguyên khả dụng (đã trừ dự trữ) & sức chứa xưởng."""
    cap = workshop_max_batch(workshop_level)
    if cap <= 0:
        return 0
    quote = calc_craft_quote(
        gear_id,
        1,
        workshop_level,
        forge_tech_level,
        cost_override=cost_override,
    )
    res_map = resources if isinstance(resources, dict) else {}
    rsv_map = reserve if isinstance(reserve, dict) else {}
    max_qty = cap
    for k, unit_amt in quote["unit_cost"].items():
        if unit_amt <= 0:
            continue
        try:
            have = float(res_map.get(k) or 0)
        except (TypeError, ValueError):
            have = 0.0
        try:
            keep = max(0, int(rsv_map.get(k) or 0))
        except (TypeError, ValueError):
            keep = 0
        avail = max(0.0, have - keep)
        max_qty = min(max_qty, int(avail // unit_amt))
    return max(0, max_qty)


def format_craft_option(
    gear_type: str,
    tier: int,
    quantity: int,
    copy_num: int,
    *,
    version: Optional[int] = None,
    instance: Optional[str] = None,
) -> str:
    """Tạo chuỗi option gửi `POST /api/city/district` (`action='craft'`)."""
    copy_i = int(copy_num)
    base = f"{str(gear_type)}~{int(tier)}~{int(quantity)}~{copy_i}"
    if copy_i >= 101:
        inst = str(instance or "").strip()
        if version is None or not inst:
            raise ValueError("Xưởng lô đất phụ (copy >= 101) cần version và instance.")
        return f"{base}~{int(version)}~{inst}"
    return base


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
    """Sĩ khí tăng mỗi lượt huấn luyện (hàm Yr/oo trong play-UDOGVGUW.js)."""
    return 10 + (max(1, int(barracks_level)) - 1) // 3


def calc_morale_round_seconds(barracks_level: int) -> int:
    """Thời gian một lượt luyện sĩ khí theo giây (hàm K$ trong play-UDOGVGUW.js)."""
    lv = max(1, int(barracks_level or 1))
    return math.ceil(1800.0 / (1.0 + 0.055 * (lv - 1)))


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
    seconds = quick * 10 + (rounds - quick) * calc_morale_round_seconds(barracks_level)
    return {
        "rounds": rounds,
        "quick": quick,
        "amount": gain * rounds,
        "grain": grain,
        "goal": goal,
        "seconds": seconds,
    }


# ---------------------------------------------------------------------------
# Biên chế Quân đội & Binh Trường (khớp bundle play-OH7S4XXW.js)
# ---------------------------------------------------------------------------

TROOP_KINDS: dict[str, str] = dict(ARENA_TROOP_KINDS)
TROOP_ORDER: tuple[str, ...] = ("infantry", "archery", "cavalry", "siege")
SHARED_TROOP_ORDER: tuple[str, ...] = ("infantry", "cavalry", "archery")
REFILL_MODES: dict[str, str] = {
    "per_squad": "Theo từng đội",
    "shared": "Biên chế chung",
}
TROOP_LOAD_WEIGHT: dict[str, int] = {
    "infantry": 1,
    "archery": 1,
    "cavalry": 1,
    "siege": 5,
}
TROOP_MAIN_GEAR_TYPE: dict[str, str] = dict(ARENA_MAIN_GEAR_TYPE)

ARMY_FORMATIONS: dict[str, str] = dict(ARENA_FORMATIONS)
ARMY_TACTICS: dict[str, str] = dict(ARENA_TACTICS)
ARMY_DEFAULT_PLAN_OPTIONS: dict[str, str] = dict(ARENA_DEFAULT_PLAN_OPTIONS)
ARMY_RETREAT_OPTIONS: tuple[int, ...] = (0, 10, 20, 30, 40, 50, 60, 70, 80, 90)


def calc_officer_capacity(level: int, leadership_tech: int = 0) -> int:
    """Tính sức chứa quân tối đa của Võ tướng (hàm Us trong play-OH7S4XXW.js)."""
    lv = max(1, int(level or 1))
    lead = max(0, int(leadership_tech or 0))
    base = 1000.0 + 90.0 * lv + (210.0 * (lv ** 2) - 270.0) / (100.0 + lv)
    return 10 * _js_round(base * (1.0 + 5.0 * lead / 100.0) / 10.0)


def calc_troop_load(counts_by_kind: Optional[dict[str, Any]]) -> int:
    """Tính tổng số chỗ chiếm dụng (Công thành xa = 5 chỗ/xe, còn lại = 1)."""
    if not isinstance(counts_by_kind, dict):
        return 0
    total = 0
    for kind, raw_cnt in counts_by_kind.items():
        try:
            cnt = max(0, int(raw_cnt or 0))
        except (TypeError, ValueError):
            cnt = 0
        total += cnt * TROOP_LOAD_WEIGHT.get(str(kind), 1)
    return total


def normalize_gear_signature(
    gear: Optional[list[Optional[str]]],
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Chuẩn hóa chữ ký bộ Quân giới để so sánh tương thích `transfer-troops` (hàm Cf)."""
    raw = list(gear or [])[:3]
    while len(raw) < 3:
        raw.append(None)
    cleaned = [str(g).strip() if g else None for g in raw]
    main_slot = cleaned[0]
    sub_slots = sorted(cleaned[1:3], key=lambda x: ("" if x is None else x))
    return (main_slot, sub_slots[0], sub_slots[1])


def calc_recruit_max(
    unit_spec: dict[str, Any],
    available_pop: int,
    gold: float,
    *,
    reserve_pop: int = 0,
    reserve_gold: int = 0,
) -> int:
    """Tính số quân tối đa có thể chiêu (hàm ry), có trừ ngưỡng dự trữ Dân và Vàng."""
    pop_cost = max(1, int(unit_spec.get("population") or 1))
    price = unit_spec.get("price") or {}
    gold_cost = max(0.0, float(price.get("gold") if isinstance(price, dict) else 0))
    eff_pop = max(0, int(available_pop or 0) - max(0, int(reserve_pop or 0)))
    by_pop = eff_pop // pop_cost
    if gold_cost <= 0:
        return max(0, by_pop)
    eff_gold = max(0.0, float(gold or 0) - max(0, int(reserve_gold or 0)))
    by_gold = int(eff_gold // gold_cost)
    return max(0, min(by_pop, by_gold))


# ---------------------------------------------------------------------------
# Bình Man, Sơn Hà Đồ & Doanh trại (khớp bundle play-AKNVZD3N.js)
# ---------------------------------------------------------------------------

WORLD_MAP_SIZE = 512
MAP_SECTOR_SIZE = 32
DEFAULT_MARCH_SPEED = 60.0

CAPTURE_RULES_MAN_ELITE = "man-elite-v1"
CAPTURE_COIN_COST = 5
MIN_COMBAT_MORALE = 20
DEFAULT_CAPTURE_MIN_COIN = 100
DEFAULT_CAPTURE_MAX_HP_PCT = 35
DEFAULT_CAPTURE_MAX_ATTEMPTS = 5

MAN_CATALOG: dict[str, dict[str, Any]] = {
    "uy-quoc": {
        "id": "uy-quoc",
        "title": "Uy Quốc",
        "kind": "tribe",
        "level": 1,
        "code": 91,
        "troops_min": 3600,
        "troops_max": 4950,
        "emblem_goal": 10,
        "token_tier": "basic",
    },
    "tien-ti": {
        "id": "tien-ti",
        "title": "Tiên Ti",
        "kind": "tribe",
        "level": 2,
        "code": 92,
        "troops_min": 9000,
        "troops_max": 12600,
        "emblem_goal": 10,
        "token_tier": "basic",
    },
    "o-hoan": {
        "id": "o-hoan",
        "title": "Ô Hoàn",
        "kind": "tribe",
        "level": 3,
        "code": 93,
        "troops_min": 24300,
        "troops_max": 34200,
        "emblem_goal": 10,
        "token_tier": "basic",
    },
    "son-viet": {
        "id": "son-viet",
        "title": "Sơn Việt",
        "kind": "tribe",
        "level": 4,
        "code": 94,
        "troops_min": 49500,
        "troops_max": 72000,
        "emblem_goal": 10,
        "token_tier": "medium",
    },
    "khuong-de": {
        "id": "khuong-de",
        "title": "Khương Để",
        "kind": "tribe",
        "level": 5,
        "code": 95,
        "troops_min": 108000,
        "troops_max": 153000,
        "emblem_goal": 10,
        "token_tier": "medium",
    },
    "nam-man": {
        "id": "nam-man",
        "title": "Nữ Chân",
        "kind": "tribe",
        "level": 6,
        "code": 96,
        "troops_min": 198000,
        "troops_max": 288000,
        "emblem_goal": 15,
        "token_tier": "advanced",
    },
    "hung-no": {
        "id": "hung-no",
        "title": "Hung Nô",
        "kind": "tribe",
        "level": 7,
        "code": 97,
        "troops_min": 405000,
        "troops_max": 585000,
        "emblem_goal": 15,
        "token_tier": "advanced",
    },
    "vd27-snow": {
        "id": "vd27-snow",
        "title": "Tuyết Khấu",
        "kind": "festival",
        "festival_index": 0,
        "level": 8,
        "code": 92,
        "troops_min": 19600,
        "troops_max": 19600,
        "emblem_goal": 0,
        "token_tier": "basic",
        "seals": 2,
    },
    "vd27-wind": {
        "id": "vd27-wind",
        "title": "Hắc Phong Kỵ",
        "kind": "festival",
        "festival_index": 1,
        "level": 9,
        "code": 94,
        "troops_min": 94600,
        "troops_max": 94600,
        "emblem_goal": 0,
        "token_tier": "medium",
        "seals": 3,
    },
}

MAN_ORDER: tuple[str, ...] = tuple(MAN_CATALOG.keys())
MAN_LABELS: dict[str, str] = {k: v["title"] for k, v in MAN_CATALOG.items()}
MAN_LEVEL_TO_ID: dict[int, str] = {int(v["level"]): k for k, v in MAN_CATALOG.items()}
MAN_ID_TO_LEVEL: dict[str, int] = {k: int(v["level"]) for k, v in MAN_CATALOG.items()}
FESTIVAL_MAN_ORDER: tuple[str, ...] = tuple(
    k for k, v in MAN_CATALOG.items() if v.get("kind") == "festival"
)
FESTIVAL_MAN_IDS: frozenset[str] = frozenset(FESTIVAL_MAN_ORDER)

# Hành trình Đèn Sao (Vạn Đăng Khai Xuân — vd27)
FESTIVAL_DICE_BOARD_SIZE: int = 36
FESTIVAL_DICE_MAX_ROLLS: int = 10
FESTIVAL_DICE_TILE_LABELS: dict[int, str] = {
    0: "Đường tuyết",
    1: "Chuông bạc",
    2: "Quà thông",
    3: "Đèn sao",
    4: "Đỉnh sao",
}

# Man tộc lệnh (khớp `MAN_TOKENS` trong man-rules.js của play.dgamethienha.xyz)
DEFAULT_GOI_MAN_NEAR_RADIUS = 6
MIN_GOI_MAN_NEAR_RADIUS = 1
MAX_GOI_MAN_NEAR_RADIUS = 20
MAX_GOI_MAN_QUOTE_CANDIDATES = 12
DEFAULT_GOI_MAN_AVOID_OTHER_RADIUS = 2
MIN_GOI_MAN_AVOID_OTHER_RADIUS = 0
MAX_GOI_MAN_AVOID_OTHER_RADIUS = 20
GOI_MAN_AVOID_MIN_CITY_LEVEL = 3

MAN_TOKEN_ORDER: tuple[str, ...] = ("basic", "medium", "advanced")
MAN_TOKENS: dict[str, dict[str, Any]] = {
    "basic": {
        "id": "man-token:basic",
        "tier": "basic",
        "label": "Man tộc lệnh sơ cấp",
        "short_label": "Sơ cấp",
        "price": 22,
    },
    "medium": {
        "id": "man-token:medium",
        "tier": "medium",
        "label": "Man tộc lệnh trung cấp",
        "short_label": "Trung cấp",
        "price": 44,
    },
    "advanced": {
        "id": "man-token:advanced",
        "tier": "advanced",
        "label": "Man tộc lệnh cao cấp",
        "short_label": "Cao cấp",
        "price": 66,
    },
}


def man_token_for_camp(camp_id: str) -> Optional[dict[str, Any]]:
    """Trả thông tin bậc Man tộc lệnh tương ứng loại Trại Man / Quân hội."""
    spec = MAN_CATALOG.get(str(camp_id or "").strip())
    if not spec:
        return None
    tier = str(spec.get("token_tier") or "").strip()
    return MAN_TOKENS.get(tier)


def read_man_token_stock(state: Optional[dict[str, Any]]) -> dict[str, int]:
    """Đọc tồn kho 3 bậc Man tộc lệnh từ `state.services.bagStock`."""
    bag = ((state or {}).get("services") or {}).get("bagStock")
    if not isinstance(bag, dict):
        bag = {}
    stock: dict[str, int] = {}
    for tier in MAN_TOKEN_ORDER:
        item_id = str(MAN_TOKENS[tier]["id"])
        try:
            stock[tier] = max(0, int(bag.get(item_id) or 0))
        except (TypeError, ValueError):
            stock[tier] = 0
    return stock


def is_festival_man(camp_id: str) -> bool:
    """Trả True nếu `camp_id` thuộc nhóm Quân hội sự kiện."""
    return str(camp_id or "") in FESTIVAL_MAN_IDS


def _fmt_vi_int(num: int) -> str:
    return f"{int(num):,}".replace(",", ".")


def format_man_target_label(camp_id: str, *, include_troops: bool = False) -> str:
    """Định dạng nhãn chuẩn cho Trại Man (`Lv.X Tên`) và Quân hội (`Hội · Tên`)."""
    cid = str(camp_id or "").strip()
    spec = MAN_CATALOG.get(cid)
    if not spec:
        return cid
    title = str(spec.get("title") or cid)
    if spec.get("kind") == "festival":
        label = f"Hội · {title}"
        if include_troops:
            troops = int(spec.get("troops_min") or 0)
            label = f"{label} ({_fmt_vi_int(troops)})"
        return label
    label = f"Lv.{int(spec.get('level') or 0)} {title}"
    if include_troops:
        t_min = int(spec.get("troops_min") or 0)
        t_max = int(spec.get("troops_max") or 0)
        label = f"{label} ({_fmt_vi_int(t_min)}–{_fmt_vi_int(t_max)})"
    return label


def calc_outpost_move_range(encampment_tech: int) -> int:
    """Tầm di chuyển tối đa mỗi lượt của Doanh trại (hàm im trong play-AKNVZD3N.js)."""
    tech = max(0, min(MAX_TECH_LEVEL, int(encampment_tech or 0)))
    return min(10, 5 + tech // 5)


def outpost_hall_slots(hall_level: int) -> int:
    """Số suất huấn luyện tại Tướng phủ Doanh trại (hàm _f: 1 suất cấp 1, mỗi 8 cấp thêm 1)."""
    lv = int(hall_level or 0)
    return (1 + lv // 8) if lv > 0 else 0


def calc_works_capacity(works_level: int) -> int:
    """Sức chứa Võ tướng tại Võ Tướng Phủ (cấp 1 có 5 vị trí, mỗi cấp thêm 1)."""
    lv = int(works_level or 0)
    return (4 + lv) if lv > 0 else 0


def calc_march_speed(armies: list[dict[str, Any]]) -> float:
    """Tốc độ hành quân trung bình gia quyền theo quân số (hàm Ee trong play-UDOGVGUW.js)."""
    weighted_sum = 0.0
    total_units = 0.0
    for army in armies or []:
        if not isinstance(army, dict):
            continue
        used_groups = False
        for grp in army.get("groups") or []:
            if not isinstance(grp, dict):
                continue
            try:
                cnt = float(grp.get("count") or 0)
                spd = float(grp.get("speed") or 0)
            except (TypeError, ValueError):
                continue
            if cnt > 0 and spd > 0:
                weighted_sum += cnt * spd
                total_units += cnt
                used_groups = True
        if not used_groups:
            try:
                spd = float(army.get("marchSpeed") or 0)
                cnt = float(army.get("units") or army.get("people") or 0)
            except (TypeError, ValueError):
                continue
            if cnt > 0 and spd > 0:
                weighted_sum += cnt * spd
                total_units += cnt
    return (weighted_sum / total_units) if total_units > 0 else DEFAULT_MARCH_SPEED


def calc_march_seconds(distance_cells: float, speed: float = DEFAULT_MARCH_SPEED) -> int:
    """Thời gian hành quân một chiều theo giây (hàm op trong play-UDOGVGUW.js)."""
    dist = max(0.0, float(distance_cells or 0.0))
    spd = float(speed) if speed and float(speed) > 0 else DEFAULT_MARCH_SPEED
    return max(1, math.ceil(3600.0 * dist / spd - 1e-9))


def calc_route_march_seconds(
    origin_x: int,
    origin_y: int,
    target_x: int,
    target_y: int,
    speed: float = DEFAULT_MARCH_SPEED,
) -> tuple[float, int]:
    """Tính khoảng cách (ô) và Thời gian Hành quân một chiều (giây) (hàm Zi trong play-UDOGVGUW.js)."""
    cells = math.hypot(target_x - origin_x, target_y - origin_y)
    return cells, calc_march_seconds(cells, speed)


# ---------------------------------------------------------------------------
# Hành trình Tân thủ (61 bước tuần tự & 4 Mốc Phồn vinh Tân thủ)
# ---------------------------------------------------------------------------

TUTORIAL_CONFLICT_TASKS: tuple[str, ...] = ("building", "research", "craft", "thaophat")
TUTORIAL_CHAPTER_LABELS: tuple[str, ...] = ("I", "II", "III", "IV", "V", "VI")
MINE_RESOURCE_TYPES: tuple[str, ...] = ("grain", "wood", "stone", "iron")

BEGINNER_MILESTONES: tuple[dict[str, Any], ...] = (
    {"id": "beginner-court", "building": "court", "level": 10, "label": "Quan Phủ", "prosperity": 400},
    {"id": "beginner-homes", "building": "homes", "level": 7, "label": "Nhà Dân", "prosperity": 400},
    {"id": "beginner-depot", "building": "depot", "level": 7, "label": "Vật Tư Khố", "prosperity": 400},
    {"id": "beginner-transport", "building": "transport", "level": 7, "label": "Trạm Vận Tải", "prosperity": 400},
)

_TUTORIAL_STEPS_RAW: tuple[tuple[str, int, str, str], ...] = (
    ("01", 1, "Hai thư đầu triều", "Xây thành"),
    ("01A", 1, "Mua gói 3 suất xây dựng", "Thực hành"),
    ("02", 1, "Dựng mái nhà đầu tiên", "Xây thành"),
    ("03", 1, "Nâng Vật Tư Khố", "Xây thành"),
    ("04", 1, "Chọn rừng gần thành", "Xây thành"),
    ("05", 1, "Có lương nuôi dân", "Xây thành"),
    ("06", 1, "Điều lại dân công", "Thực hành"),
    ("07", 1, "Đặt thuế suất cho Thành Chính", "Xây thành"),
    ("08", 1, "Điều chỉnh thuế suất", "Xây thành"),
    ("09", 1, "Đón thêm dân", "Xây thành"),
    ("10", 1, "Giữ vững nội thành", "Xây thành"),
    ("11", 2, "Mời Quan văn", "Thực hành"),
    ("12", 2, "Trao ấn Thái thú", "Thực hành"),
    ("13", 2, "Tìm người cầm quân", "Thực hành"),
    ("14", 2, "Lần theo tin tức", "Thực hành"),
    ("15", 2, "Cử đúng người đi mời", "Thực hành"),
    ("16", 2, "Khai thác đủ bốn loại", "Xây thành"),
    ("17", 2, "Lập hộ tịch", "Xây thành"),
    ("18", 2, "Mở đường vận tải", "Xây thành"),
    ("19", 2, "Kho chứa vạn vật", "Xây thành"),
    ("20", 2, "Củng cố Quan Phủ", "Xây thành"),
    ("21", 3, "Kho đủ dùng", "Xây thành"),
    ("22", 3, "Đường thông bốn phía", "Xây thành"),
    ("23", 3, "Đất ở cho muôn dân", "Xây thành"),
    ("24", 3, "Hoàn thiện kho và trạm", "Xây thành"),
    ("25", 3, "Quan Phủ đứng đầu", "Xây thành"),
    ("26", 3, "Đủ quyền mở đất", "Xây thành"),
    ("27", 3, "Đủ 1.250 dân", "Xây thành"),
    ("28", 3, "Chọn hướng mở thành", "Xây thành"),
    ("29", 3, "Chừa sáu giờ lương", "Xây thành"),
    ("30", 3, "Khởi công thành cấp 2", "Xây thành"),
    ("31", 4, "Đón ngày thành rộng", "Xây thành"),
    ("32", 4, "Hai suất xây song song", "Thực hành"),
    ("33", 4, "Mở khoa Đốn gỗ", "Thực hành"),
    ("34", 4, "Chọn hướng phát triển", "Thực hành"),
    ("35", 4, "Tính trước khi giao dịch", "Thực hành"),
    ("36", 4, "Kho đón vật tư", "Xây thành"),
    ("37", 4, "Dân đông, mỏ đủ người", "Xây thành"),
    ("38", 4, "Tăng sức chuyển", "Xây thành"),
    ("39", 4, "Mở rộng học cung", "Xây thành"),
    ("40", 4, "Vượt trần cũ", "Xây thành"),
    ("41", 5, "Ba xưởng quân giới", "Thực hành"),
    ("42", 5, "Mẻ giáp đầu tiên", "Thực hành"),
    ("43", 5, "Chiêu binh", "Thực hành"),
    ("44", 5, "Giao quân cho tướng", "Thực hành"),
    ("45", 5, "Cấp đúng quân giới", "Thực hành"),
    ("46", 5, "Luyện sĩ khí", "Thực hành"),
    ("47", 5, "Xuất quân lần đầu", "Thực hành"),
    ("48", 5, "Đọc chiến báo", "Thực hành"),
    ("49", 5, "Nhận mặt Man tộc", "Thực hành"),
    ("50", 5, "Kho đủ cho đại công trình", "Xây thành"),
    ("51", 6, "An dân, thông vận", "Xây thành"),
    ("52", 6, "Học cung đủ cấp", "Xây thành"),
    ("53", 6, "Dựng nền đại thành", "Xây thành"),
    ("54", 6, "Ba trụ cột cấp 17", "Xây thành"),
    ("55", 6, "Quan Phủ cấp 17", "Xây thành"),
    ("56", 6, "Hoàn tất ba trụ cột", "Xây thành"),
    ("57", 6, "Tích gỗ cho cấp 19", "Xây thành"),
    ("58", 6, "Đại tu Quan Phủ", "Xây thành"),
    ("59", 6, "Sẵn sàng mở đại thành", "Xây thành"),
    ("60", 6, "Đại thành đầu tiên", "Xây thành"),
)

TUTORIAL_STEP_ORDER: tuple[str, ...] = tuple(item[0] for item in _TUTORIAL_STEPS_RAW)
TUTORIAL_STEPS: dict[str, dict[str, Any]] = {
    sid: {"id": sid, "chapter": ch, "title": title, "group": grp}
    for sid, ch, title, grp in _TUTORIAL_STEPS_RAW
}

TUTORIAL_QUIZ_ANSWERS: dict[str, tuple[str, ...]] = {
    "15": ("civil",),
    "32": ("2",),
    "35": ("200",),
    "41": ("armor,weapon,mount",),
    "48": ("foe",),
    "49": ("independent", "first", "all"),
}

TUTORIAL_BUILDING_ROADMAP: tuple[tuple[str, str, int], ...] = (
    # Chương I
    ("02", "homes", 2),
    ("03", "depot", 2),
    ("09", "homes", 5),
    ("10", "court", 3),
    ("10", "depot", 3),
    # Chương II
    ("17", "homes", 7),
    ("18", "transport", 3),
    ("19", "depot", 5),
    ("20", "court", 6),
    # Chương III
    ("21", "depot", 7),
    ("22", "transport", 7),
    ("23", "homes", 10),
    ("24", "depot", 8),
    ("24", "transport", 8),
    ("25", "court", 10),
    # Chương IV
    ("36", "depot", 12),
    ("37", "homes", 12),
    ("38", "transport", 12),
    ("39", "academy", 6),
    ("40", "court", 12),
    # Chương V
    ("50", "depot", 15),
    # Chương VI
    ("51", "homes", 15),
    ("51", "transport", 15),
    ("52", "academy", 12),
    ("53", "court", 15),
    ("54", "depot", 17),
    ("54", "homes", 17),
    ("54", "transport", 17),
    ("55", "court", 17),
    ("56", "homes", 18),
    ("56", "depot", 18),
    ("56", "transport", 18),
    ("57", "court", 18),
    ("58", "court", 19),
    ("59", "court", 20),
)
