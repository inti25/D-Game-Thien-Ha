"""Kho lưu trữ hồ sơ cấu hình riêng cho từng tài khoản (`auto_profile_{username}_{server}.json`)."""

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
from typing import Any, Optional

from .catalog import (
    ARENA_ADVISOR_PLANS,
    ARENA_CORE_GEAR_ID,
    ARENA_DEFAULT_PLAN_OPTIONS,
    ARENA_FORMATIONS,
    ARENA_GEARS,
    ARENA_MAIN_GEAR_TYPE,
    ARENA_MAX_TROOPS,
    ARENA_SESSIONS,
    ARENA_TACTICS,
    ARENA_TROOP_KINDS,
    BUILDING_LABELS,
    DEFAULT_CAPTURE_MAX_ATTEMPTS,
    DEFAULT_CAPTURE_MAX_HP_PCT,
    DEFAULT_CAPTURE_MIN_COIN,
    DEFAULT_GOI_MAN_NEAR_RADIUS,
    GEAR_CATALOG,
    GEAR_ORDER,
    MAN_CATALOG,
    MAN_ORDER,
    MAX_CAMPAIGN_STAGE,
    MAX_GOI_MAN_NEAR_RADIUS,
    MAX_TECH_LEVEL,
    MIN_GOI_MAN_NEAR_RADIUS,
    REFILL_MODES,
    SHARED_TROOP_ORDER,
    TECH_LABELS,
    TROOP_ORDER,
    WORKSHOP_CATALOG,
    WORLD_MAP_SIZE,
)
from .paths import atomic_write_text, profile_path

PROFILE_SCHEMA_VERSION = 1


def dedupe_army_ids(values: Any) -> list[str]:
    """Chuẩn hóa và khử trùng lặp danh sách ID đội quân, giữ nguyên Thứ tự Xuất quân."""
    seen: set[str] = set()
    clean: list[str] = []
    for a in values or []:
        as_ = str(a or "").strip()
        if as_ and as_ not in seen:
            seen.add(as_)
            clean.append(as_)
    return clean


def filter_army_order_by_present(order_ids: Any, present_ids: Any) -> list[str]:
    """Lọc bỏ ID vắng mặt khi danh sách đội hiện có không rỗng; nếu rỗng thì giữ nguyên."""
    clean = dedupe_army_ids(order_ids)
    present = {str(x or "").strip() for x in (present_ids or []) if str(x or "").strip()}
    if not present:
        return clean
    return [aid for aid in clean if aid in present]


def sort_armies_by_order(armies: list[dict[str, Any]], order_ids: Any) -> list[dict[str, Any]]:
    """Sắp xếp đội quân: các đội đã chọn lên đầu theo đúng Thứ tự Xuất quân."""
    by_id = {str(a.get("id") or ""): a for a in armies if isinstance(a, dict) and a.get("id")}
    ordered: list[dict[str, Any]] = []
    used: set[str] = set()
    for aid in dedupe_army_ids(order_ids):
        if aid in by_id:
            ordered.append(by_id[aid])
            used.add(aid)
    for a in armies:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or "")
        if aid and aid not in used:
            ordered.append(a)
    return ordered


def toggle_army_id_order(order_ids: Any, army_id: str, checked: bool) -> list[str]:
    """Thêm vào cuối danh sách khi tick chọn, hoặc xóa giữ nguyên thứ tự tương đối khi bỏ tick."""
    aid = str(army_id or "").strip()
    clean = dedupe_army_ids(order_ids)
    if not aid:
        return clean
    if checked:
        return clean if aid in clean else [*clean, aid]
    return [x for x in clean if x != aid]


def move_army_id_order(order_ids: Any, army_id: str, delta: int) -> list[str]:
    """Di chuyển đội quân lên (`delta=-1`) hoặc xuống (`delta=+1`) trong Thứ tự Xuất quân."""
    aid = str(army_id or "").strip()
    clean = dedupe_army_ids(order_ids)
    if aid not in clean:
        return clean
    idx = clean.index(aid)
    next_idx = idx + delta
    if next_idx < 0 or next_idx >= len(clean):
        return clean
    clean[idx], clean[next_idx] = clean[next_idx], clean[idx]
    return clean


def _to_int(val: Any, default: int = 0, *, min_val: Optional[int] = None, max_val: Optional[int] = None) -> int:
    if isinstance(val, bool) or val is None:
        num = default
    else:
        try:
            num = int(float(str(val).strip()))
        except (TypeError, ValueError):
            num = default
    if min_val is not None and num < min_val:
        num = min_val
    if max_val is not None and num > max_val:
        num = max_val
    return num


def _to_float(val: Any, default: float = 0.0, *, min_val: Optional[float] = None, max_val: Optional[float] = None) -> float:
    if isinstance(val, bool) or val is None:
        num = default
    else:
        try:
            num = float(str(val).strip())
        except (TypeError, ValueError):
            num = default
    if min_val is not None and num < min_val:
        num = min_val
    if max_val is not None and num > max_val:
        num = max_val
    return num


@dataclass
class BuildingPlan:
    type: str
    copy: int = 1
    target_level: int = 10
    enabled: bool = True

    def __post_init__(self) -> None:
        self.type = str(self.type or "").strip()
        self.copy = _to_int(self.copy, 1, min_val=1)
        self.target_level = _to_int(self.target_level, 10, min_val=1, max_val=35)
        self.enabled = bool(self.enabled)

    @property
    def label(self) -> str:
        base = BUILDING_LABELS.get(self.type, self.type)
        return f"{base} #{self.copy}" if self.copy > 1 else base

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BuildingPlan":
        return cls(
            type=str(data.get("type") or data.get("building_type") or ""),
            copy=data.get("copy", 1),
            target_level=data.get("target_level", 10),
            enabled=bool(data.get("enabled", True)),
        )


@dataclass
class BuildingCityConfig:
    enabled: bool = True
    name: str = ""
    plans: list[BuildingPlan] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "name": self.name,
            "plans": [p.to_dict() for p in self.plans],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BuildingCityConfig":
        raw_plans = data.get("plans") or []
        plans = [BuildingPlan.from_dict(p) for p in raw_plans if isinstance(p, dict) and p.get("type")]
        return cls(
            enabled=bool(data.get("enabled", True)),
            name=str(data.get("name") or ""),
            plans=plans,
        )


def merge_city_building_plans(
    existing_plans: list[BuildingPlan],
    live_buildings: list[dict[str, Any]],
    *,
    default_target: int = 10,
) -> list[BuildingPlan]:
    """Hợp nhất bảo toàn danh sách công trình thực tế của 1 thành vào kế hoạch hiện có."""
    merged: list[BuildingPlan] = []
    seen: set[tuple[str, int]] = set()
    for p in existing_plans or []:
        key = (p.type, int(p.copy))
        if not p.type or key in seen:
            continue
        seen.add(key)
        merged.append(BuildingPlan(type=p.type, copy=p.copy, target_level=p.target_level, enabled=p.enabled))

    for b in live_buildings or []:
        if not isinstance(b, dict):
            continue
        btype = str(b.get("type") or "").strip()
        if not btype:
            continue
        copy_num = _to_int(b.get("copy"), 1, min_val=1)
        key = (btype, copy_num)
        if key in seen:
            continue
        seen.add(key)
        cur_lv = _to_int(b.get("level"), 0, min_val=0)
        tgt = max(1, min(35, max(cur_lv, int(default_target))))
        merged.append(BuildingPlan(type=btype, copy=copy_num, target_level=tgt, enabled=False))
    return merged


def group_building_plans_by_type(plans: list[BuildingPlan]) -> list[tuple[str, list[BuildingPlan]]]:
    """Gom nhóm công trình theo `type`, bảo toàn thứ tự xuất hiện đầu tiên."""
    order: list[str] = []
    buckets: dict[str, list[BuildingPlan]] = {}
    for p in plans or []:
        if p.type not in buckets:
            order.append(p.type)
            buckets[p.type] = []
        buckets[p.type].append(p)
    return [(btype, buckets[btype]) for btype in order]


@dataclass
class BuildingProfile:
    even_upgrade: bool = False
    use_queue: bool = True
    auto_speedup: bool = False
    speedup_mode: str = "half"  # "half" | "hour"
    speedup_min_seconds: int = 3600
    speedup_min_coin: int = 10
    auto_build_pass: bool = False
    auto_civic_aid: bool = False
    civic_aid_id: str = "alms"  # "alms" | "prayer" | "ceremony"
    civic_aid_anger_threshold: int = 20
    interval_seconds: float = 20.0
    cities: dict[str, BuildingCityConfig] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.speedup_mode = self.speedup_mode if self.speedup_mode in ("half", "hour") else "half"
        self.speedup_min_seconds = _to_int(self.speedup_min_seconds, 3600, min_val=60)
        self.speedup_min_coin = _to_int(self.speedup_min_coin, 10, min_val=0)
        self.civic_aid_id = self.civic_aid_id if self.civic_aid_id in ("alms", "prayer", "ceremony") else "alms"
        self.civic_aid_anger_threshold = _to_int(self.civic_aid_anger_threshold, 20, min_val=1, max_val=100)
        self.interval_seconds = _to_float(self.interval_seconds, 20.0, min_val=3.0, max_val=3600.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "even_upgrade": self.even_upgrade,
            "use_queue": self.use_queue,
            "auto_speedup": self.auto_speedup,
            "speedup_mode": self.speedup_mode,
            "speedup_min_seconds": self.speedup_min_seconds,
            "speedup_min_coin": self.speedup_min_coin,
            "auto_build_pass": self.auto_build_pass,
            "auto_civic_aid": self.auto_civic_aid,
            "civic_aid_id": self.civic_aid_id,
            "civic_aid_anger_threshold": self.civic_aid_anger_threshold,
            "interval_seconds": self.interval_seconds,
            "cities": {cid: cfg.to_dict() for cid, cfg in self.cities.items()},
        }

    @classmethod
    def from_dict(cls, data: Any) -> "BuildingProfile":
        if not isinstance(data, dict):
            return cls()
        cities: dict[str, BuildingCityConfig] = {}
        raw_cities = data.get("cities")
        if isinstance(raw_cities, dict):
            for cid, cdata in raw_cities.items():
                if not isinstance(cdata, dict):
                    continue
                cid_str = str(cid)
                cfg = BuildingCityConfig.from_dict(cdata)
                # Loại bỏ khóa placeholder 'main' rỗng còn sót từ phiên bản cũ
                if cid_str == "main" and not cfg.plans and not cfg.name:
                    continue
                cities[cid_str] = cfg
        return cls(
            even_upgrade=bool(data.get("even_upgrade", False)),
            use_queue=bool(data.get("use_queue", True)),
            auto_speedup=bool(data.get("auto_speedup", False)),
            speedup_mode=str(data.get("speedup_mode") or "half"),
            speedup_min_seconds=_to_int(data.get("speedup_min_seconds"), 3600, min_val=60),
            speedup_min_coin=_to_int(data.get("speedup_min_coin"), 10, min_val=0),
            auto_build_pass=bool(data.get("auto_build_pass", False)),
            auto_civic_aid=bool(data.get("auto_civic_aid", False)),
            civic_aid_id=str(data.get("civic_aid_id") or "alms"),
            civic_aid_anger_threshold=_to_int(data.get("civic_aid_anger_threshold"), 20, min_val=1, max_val=100),
            interval_seconds=_to_float(data.get("interval_seconds"), 20.0, min_val=3.0, max_val=3600.0),
            cities=cities,
        )


@dataclass
class TechPlan:
    subject: str
    target_level: int = 10
    enabled: bool = True

    def __post_init__(self) -> None:
        self.subject = str(self.subject or "").strip()
        self.target_level = _to_int(self.target_level, 10, min_val=1, max_val=MAX_TECH_LEVEL)
        self.enabled = bool(self.enabled)

    @property
    def label(self) -> str:
        return TECH_LABELS.get(self.subject, self.subject)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TechPlan":
        return cls(
            subject=str(data.get("subject") or ""),
            target_level=data.get("target_level", 10),
            enabled=bool(data.get("enabled", True)),
        )


def merge_research_plans(
    existing_plans: list[TechPlan],
    *,
    default_target: int = 10,
) -> list[TechPlan]:
    """Hợp nhất bảo toàn quy hoạch nghiên cứu để luôn đủ toàn bộ 21 khoa kỹ."""
    merged: list[TechPlan] = []
    seen: set[str] = set()
    for p in existing_plans or []:
        subj = str(p.subject or "").strip()
        if not subj or subj not in TECH_LABELS or subj in seen:
            continue
        seen.add(subj)
        merged.append(TechPlan(subject=subj, target_level=p.target_level, enabled=p.enabled))

    tgt = max(1, min(MAX_TECH_LEVEL, int(default_target)))
    for subj in TECH_LABELS:
        if subj in seen:
            continue
        seen.add(subj)
        merged.append(TechPlan(subject=subj, target_level=tgt, enabled=False))
    return merged


@dataclass
class ResearchProfile:
    city_id: str = ""
    even_research: bool = False
    use_queue: bool = True
    interval_seconds: float = 25.0
    plans: list[TechPlan] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.city_id = str(self.city_id or "").strip()
        self.interval_seconds = _to_float(self.interval_seconds, 25.0, min_val=3.0, max_val=3600.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "city_id": self.city_id,
            "even_research": self.even_research,
            "use_queue": self.use_queue,
            "interval_seconds": self.interval_seconds,
            "plans": [p.to_dict() for p in self.plans],
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ResearchProfile":
        if not isinstance(data, dict):
            return cls()
        raw_plans = data.get("plans") or []
        plans = [TechPlan.from_dict(p) for p in raw_plans if isinstance(p, dict) and p.get("subject")]
        return cls(
            city_id=str(data.get("city_id") or ""),
            even_research=bool(data.get("even_research", False)),
            use_queue=bool(data.get("use_queue", True)),
            interval_seconds=_to_float(data.get("interval_seconds"), 25.0, min_val=3.0, max_val=3600.0),
            plans=plans,
        )


def normalize_squad_targets(raw: Any) -> dict[str, dict[str, int]]:
    """Chuẩn hóa `squad_targets` theo `{army_id: {infantry, archery, cavalry, siege}}`."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, int]] = {}
    for raw_aid, raw_counts in raw.items():
        aid = str(raw_aid or "").strip()
        if not aid or not isinstance(raw_counts, dict):
            continue
        counts = {k: _to_int(raw_counts.get(k), 0, min_val=0) for k in TROOP_ORDER}
        if sum(counts.values()) > 0:
            out[aid] = counts
    return out


def normalize_shared_targets(raw: Any) -> dict[str, int]:
    """Chuẩn hóa `shared_targets` theo 3 binh chủng `{infantry, cavalry, archery}`."""
    src = raw if isinstance(raw, dict) else {}
    return {k: _to_int(src.get(k), 0, min_val=0) for k in SHARED_TROOP_ORDER}


@dataclass
class ThaoPhatProfile:
    city_id: str = ""
    camp_id: str = "grass-bandits"  # grass-bandits | raiders | mountain-bandits
    stage_mode: str = "auto_next"  # auto_next | repeat_cleared | fixed
    stage_level: int = 1
    army_ids: list[str] = field(default_factory=list)
    formation: str = "auto"
    tactic: str = "auto"
    plan: str = ""
    retreat_below: Optional[int] = None
    auto_train_morale: bool = False
    train_morale_goal: int = 60  # 0 | 60 | 80 | 100
    min_morale: int = 20
    auto_counter_formation: bool = True
    use_advisor_plan: str = ""
    auto_refill: bool = False
    allow_partial_refill: bool = False
    auto_balance: bool = False
    auto_recruit: bool = False
    recruit_reserve_pop: int = 0
    recruit_reserve_gold: int = 0
    refill_mode: str = "per_squad"  # per_squad | shared
    shared_targets: dict[str, int] = field(
        default_factory=lambda: {"infantry": 0, "cavalry": 0, "archery": 0}
    )
    squad_targets: dict[str, dict[str, int]] = field(default_factory=dict)
    recruit_unit_id: str = ""
    recruit_target_count: int = 0
    max_runs: int = 0  # 0 = không giới hạn
    interval_seconds: float = 10.0

    def __post_init__(self) -> None:
        self.city_id = str(self.city_id or "").strip()
        if self.camp_id not in ("grass-bandits", "raiders", "mountain-bandits"):
            self.camp_id = "grass-bandits"
        if self.stage_mode not in ("auto_next", "repeat_cleared", "fixed"):
            self.stage_mode = "auto_next"
        self.stage_level = _to_int(self.stage_level, 1, min_val=1, max_val=MAX_CAMPAIGN_STAGE)
        self.army_ids = dedupe_army_ids(self.army_ids)
        if self.retreat_below is not None:
            self.retreat_below = _to_int(self.retreat_below, 0, min_val=0, max_val=90)
        if self.train_morale_goal not in (0, 60, 80, 100):
            self.train_morale_goal = 60
        self.min_morale = _to_int(self.min_morale, 20, min_val=20, max_val=100)
        self.auto_refill = bool(self.auto_refill)
        self.allow_partial_refill = bool(self.allow_partial_refill)
        self.auto_balance = bool(self.auto_balance)
        self.auto_recruit = bool(self.auto_recruit)
        self.recruit_reserve_pop = _to_int(self.recruit_reserve_pop, 0, min_val=0)
        self.recruit_reserve_gold = _to_int(self.recruit_reserve_gold, 0, min_val=0)
        if self.refill_mode not in REFILL_MODES:
            self.refill_mode = "per_squad"
        self.shared_targets = normalize_shared_targets(self.shared_targets)
        self.squad_targets = normalize_squad_targets(self.squad_targets)
        self.recruit_target_count = _to_int(self.recruit_target_count, 0, min_val=0)
        self.max_runs = _to_int(self.max_runs, 0, min_val=0)
        self.interval_seconds = _to_float(self.interval_seconds, 10.0, min_val=2.0, max_val=600.0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> "ThaoPhatProfile":
        if not isinstance(data, dict):
            return cls()
        raw_retreat = data.get("retreat_below")
        retreat_val: Optional[int]
        if raw_retreat in (None, "", "auto"):
            retreat_val = None
        else:
            retreat_val = _to_int(raw_retreat, 0, min_val=0, max_val=90)
        return cls(
            city_id=str(data.get("city_id") or ""),
            camp_id=str(data.get("camp_id") or "grass-bandits"),
            stage_mode=str(data.get("stage_mode") or "auto_next"),
            stage_level=_to_int(data.get("stage_level"), 1, min_val=1, max_val=MAX_CAMPAIGN_STAGE),
            army_ids=[str(a) for a in (data.get("army_ids") or []) if str(a).strip()],
            formation=str(data.get("formation") or "auto"),
            tactic=str(data.get("tactic") or "auto"),
            plan=str(data.get("plan") or ""),
            retreat_below=retreat_val,
            auto_train_morale=bool(data.get("auto_train_morale", False)),
            train_morale_goal=_to_int(data.get("train_morale_goal"), 60),
            min_morale=_to_int(data.get("min_morale"), 20, min_val=20, max_val=100),
            auto_counter_formation=bool(data.get("auto_counter_formation", True)),
            use_advisor_plan=str(data.get("use_advisor_plan") or ""),
            auto_refill=bool(data.get("auto_refill", False)),
            allow_partial_refill=bool(data.get("allow_partial_refill", False)),
            auto_balance=bool(data.get("auto_balance", False)),
            auto_recruit=bool(data.get("auto_recruit", False)),
            recruit_reserve_pop=_to_int(data.get("recruit_reserve_pop"), 0, min_val=0),
            recruit_reserve_gold=_to_int(data.get("recruit_reserve_gold"), 0, min_val=0),
            refill_mode=str(data.get("refill_mode") or "per_squad"),
            shared_targets=normalize_shared_targets(data.get("shared_targets")),
            squad_targets=normalize_squad_targets(data.get("squad_targets")),
            recruit_unit_id=str(data.get("recruit_unit_id") or ""),
            recruit_target_count=_to_int(data.get("recruit_target_count"), 0, min_val=0),
            max_runs=_to_int(data.get("max_runs"), 0, min_val=0),
            interval_seconds=_to_float(data.get("interval_seconds"), 10.0, min_val=2.0, max_val=600.0),
        )


@dataclass
class BattleProfile:
    target_mode: str = "spread"  # spread | focus_weakest | focus_strongest
    auto_counter_formation: bool = True
    formation: str = "auto"
    tactic: str = "auto"
    use_advisor_plan: str = ""
    retreat_below: Optional[int] = None
    auto_capture_elite: bool = False
    capture_min_coin: int = DEFAULT_CAPTURE_MIN_COIN
    capture_max_hp_pct: int = DEFAULT_CAPTURE_MAX_HP_PCT
    capture_max_attempts: int = DEFAULT_CAPTURE_MAX_ATTEMPTS
    interval_seconds: float = 3.0

    def __post_init__(self) -> None:
        if self.target_mode not in ("spread", "focus_weakest", "focus_strongest"):
            self.target_mode = "spread"
        self.auto_counter_formation = bool(self.auto_counter_formation)
        self.formation = str(self.formation or "auto").strip() or "auto"
        self.tactic = str(self.tactic or "auto").strip() or "auto"
        self.use_advisor_plan = str(self.use_advisor_plan or "").strip()
        if self.retreat_below is not None:
            self.retreat_below = _to_int(self.retreat_below, 0, min_val=0, max_val=90)
        self.auto_capture_elite = bool(self.auto_capture_elite)
        self.capture_min_coin = _to_int(self.capture_min_coin, DEFAULT_CAPTURE_MIN_COIN, min_val=0)
        self.capture_max_hp_pct = _to_int(self.capture_max_hp_pct, DEFAULT_CAPTURE_MAX_HP_PCT, min_val=1, max_val=100)
        self.capture_max_attempts = _to_int(self.capture_max_attempts, DEFAULT_CAPTURE_MAX_ATTEMPTS, min_val=1, max_val=50)
        self.interval_seconds = _to_float(self.interval_seconds, 3.0, min_val=2.0, max_val=120.0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any, *, fallback_thao_phat: Optional[dict[str, Any]] = None) -> "BattleProfile":
        src = data if isinstance(data, dict) else None
        fb = fallback_thao_phat if isinstance(fallback_thao_phat, dict) else {}
        if src is None:
            raw_retreat = fb.get("retreat_below")
            retreat_val = None if raw_retreat in (None, "", "auto") else _to_int(raw_retreat, 0, min_val=0, max_val=90)
            return cls(
                target_mode="spread",
                auto_counter_formation=bool(fb.get("auto_counter_formation", True)),
                formation=str(fb.get("formation") or "auto"),
                tactic=str(fb.get("tactic") or "auto"),
                use_advisor_plan=str(fb.get("use_advisor_plan") or ""),
                retreat_below=retreat_val,
                interval_seconds=3.0,
            )
        raw_retreat = src.get("retreat_below")
        retreat_val = None if raw_retreat in (None, "", "auto") else _to_int(raw_retreat, 0, min_val=0, max_val=90)
        return cls(
            target_mode=str(src.get("target_mode") or "spread"),
            auto_counter_formation=bool(src.get("auto_counter_formation", True)),
            formation=str(src.get("formation") or "auto"),
            tactic=str(src.get("tactic") or "auto"),
            use_advisor_plan=str(src.get("use_advisor_plan") or ""),
            retreat_below=retreat_val,
            auto_capture_elite=bool(src.get("auto_capture_elite", False)),
            capture_min_coin=_to_int(src.get("capture_min_coin"), DEFAULT_CAPTURE_MIN_COIN, min_val=0),
            capture_max_hp_pct=_to_int(src.get("capture_max_hp_pct"), DEFAULT_CAPTURE_MAX_HP_PCT, min_val=1, max_val=100),
            capture_max_attempts=_to_int(src.get("capture_max_attempts"), DEFAULT_CAPTURE_MAX_ATTEMPTS, min_val=1, max_val=50),
            interval_seconds=_to_float(src.get("interval_seconds"), 3.0, min_val=2.0, max_val=120.0),
        )


def _default_arena_groups() -> list["ArenaGroupConfig"]:
    return [
        ArenaGroupConfig(kind=k, count=(ARENA_MAX_TROOPS if k == "infantry" else 0))
        for k in ARENA_TROOP_KINDS
    ]


@dataclass
class ArenaGroupConfig:
    kind: str
    count: int = 0
    gear: list[Optional[str]] = field(default_factory=lambda: [None, None, None])

    def __post_init__(self) -> None:
        if self.kind not in ARENA_TROOP_KINDS:
            raise ValueError(f"Binh chủng Lôi Đài không hợp lệ: {self.kind}")
        self.count = _to_int(self.count, 0, min_val=0, max_val=ARENA_MAX_TROOPS)
        if self.kind == "siege":
            self.gear = [ARENA_CORE_GEAR_ID, None, None]
            return
        raw = list(self.gear or [])[:3]
        while len(raw) < 3:
            raw.append(None)
        normalized: list[Optional[str]] = []
        main_type = ARENA_MAIN_GEAR_TYPE[self.kind]
        for idx, g in enumerate(raw):
            gid = str(g).strip() if g else ""
            if not gid or gid not in ARENA_GEARS:
                normalized.append(None)
                continue
            if idx == 0 and ARENA_GEARS[gid]["type"] != main_type:
                normalized.append(None)
                continue
            normalized.append(gid)
        self.gear = normalized

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "count": self.count, "gear": list(self.gear)}

    @classmethod
    def from_dict(cls, data: Any, fallback_kind: str = "infantry") -> "ArenaGroupConfig":
        if not isinstance(data, dict):
            return cls(kind=fallback_kind)
        kind = str(data.get("kind") or fallback_kind)
        if kind not in ARENA_TROOP_KINDS:
            kind = fallback_kind
        raw_gear = data.get("gear") if isinstance(data.get("gear"), list) else [None, None, None]
        return cls(
            kind=kind,
            count=_to_int(data.get("count"), 0, min_val=0, max_val=ARENA_MAX_TROOPS),
            gear=raw_gear,
        )


@dataclass
class ArenaProfile:
    city_id: str = ""
    warrior_id: str = ""
    warrior_name: str = ""
    scholar_id: str = ""
    scholar_name: str = ""
    auto_register: bool = True
    session_filter: str = "all"  # all | morning | evening
    auto_counter_formation: bool = True
    formation: str = "truy"
    tactic: str = "assault"
    default_plan: str = ""
    use_advisor_plan: str = "auto"
    groups: list[ArenaGroupConfig] = field(default_factory=_default_arena_groups)
    interval_seconds: float = 15.0

    def __post_init__(self) -> None:
        self.city_id = str(self.city_id or "").strip()
        self.warrior_id = str(self.warrior_id or "").strip()
        self.warrior_name = str(self.warrior_name or "").strip()
        self.scholar_id = str(self.scholar_id or "").strip()
        self.scholar_name = str(self.scholar_name or "").strip()
        self.auto_register = bool(self.auto_register)
        if self.session_filter not in ARENA_SESSIONS:
            self.session_filter = "all"
        self.auto_counter_formation = bool(self.auto_counter_formation)
        if self.formation not in ARENA_FORMATIONS:
            self.formation = "truy"
        if self.tactic not in ARENA_TACTICS:
            self.tactic = "assault"
        if self.default_plan not in ARENA_DEFAULT_PLAN_OPTIONS:
            self.default_plan = ""
        if self.use_advisor_plan not in ARENA_ADVISOR_PLANS:
            self.use_advisor_plan = "auto"
        by_kind: dict[str, ArenaGroupConfig] = {}
        for item in self.groups or []:
            if isinstance(item, ArenaGroupConfig):
                cfg = item
            elif isinstance(item, dict):
                cfg = ArenaGroupConfig.from_dict(item)
            else:
                continue
            by_kind[cfg.kind] = cfg
        self.groups = [by_kind.get(k) or ArenaGroupConfig(kind=k, count=0) for k in ARENA_TROOP_KINDS]
        self.interval_seconds = _to_float(self.interval_seconds, 15.0, min_val=2.0, max_val=300.0)

    def total_troops(self) -> int:
        return sum(max(0, int(g.count)) for g in self.groups)

    def to_server_lineup(self) -> dict[str, Any]:
        total = self.total_troops()
        if total <= 0:
            raise ValueError("Biên chế Lôi Đài cần ít nhất 1 quân.")
        if total > ARENA_MAX_TROOPS:
            raise ValueError(f"Biên chế Lôi Đài vượt giới hạn {ARENA_MAX_TROOPS:,} quân (hiện có {total:,}).")
        active_groups = [
            {
                "kind": g.kind,
                "count": int(g.count),
                "gear": ([ARENA_CORE_GEAR_ID, None, None] if g.kind == "siege" else list(g.gear)),
            }
            for g in self.groups
            if int(g.count) > 0
        ]
        return {
            "formation": self.formation,
            "tactic": self.tactic,
            "defaultPlan": self.default_plan,
            "groups": active_groups,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "city_id": self.city_id,
            "warrior_id": self.warrior_id,
            "warrior_name": self.warrior_name,
            "scholar_id": self.scholar_id,
            "scholar_name": self.scholar_name,
            "auto_register": self.auto_register,
            "session_filter": self.session_filter,
            "auto_counter_formation": self.auto_counter_formation,
            "formation": self.formation,
            "tactic": self.tactic,
            "default_plan": self.default_plan,
            "use_advisor_plan": self.use_advisor_plan,
            "groups": [g.to_dict() for g in self.groups],
            "interval_seconds": self.interval_seconds,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ArenaProfile":
        if not isinstance(data, dict):
            return cls()
        raw_groups = data.get("groups")
        groups: list[ArenaGroupConfig]
        if isinstance(raw_groups, list) and raw_groups:
            groups = [ArenaGroupConfig.from_dict(g) for g in raw_groups if isinstance(g, dict)]
        else:
            groups = _default_arena_groups()
        return cls(
            city_id=str(data.get("city_id") or ""),
            warrior_id=str(data.get("warrior_id") or ""),
            warrior_name=str(data.get("warrior_name") or ""),
            scholar_id=str(data.get("scholar_id") or ""),
            scholar_name=str(data.get("scholar_name") or ""),
            auto_register=bool(data.get("auto_register", True)),
            session_filter=str(data.get("session_filter") or "all"),
            auto_counter_formation=bool(data.get("auto_counter_formation", True)),
            formation=str(data.get("formation") or "truy"),
            tactic=str(data.get("tactic") or "assault"),
            default_plan=str(data.get("default_plan") or ""),
            use_advisor_plan=str(data.get("use_advisor_plan") if data.get("use_advisor_plan") is not None else "auto"),
            groups=groups,
            interval_seconds=_to_float(data.get("interval_seconds"), 15.0, min_val=2.0, max_val=300.0),
        )


@dataclass
class SessionProfile:
    auto_renew: bool = True
    auto_resume_tasks: bool = True
    keepalive_interval_seconds: int = 300
    renew_before_seconds: int = 1800

    def __post_init__(self) -> None:
        self.auto_renew = bool(self.auto_renew)
        self.auto_resume_tasks = bool(self.auto_resume_tasks)
        self.keepalive_interval_seconds = _to_int(self.keepalive_interval_seconds, 300, min_val=30, max_val=3600)
        self.renew_before_seconds = _to_int(self.renew_before_seconds, 1800, min_val=60, max_val=86400)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> "SessionProfile":
        if not isinstance(data, dict):
            return cls()
        return cls(
            auto_renew=bool(data.get("auto_renew", True)),
            auto_resume_tasks=bool(data.get("auto_resume_tasks", True)),
            keepalive_interval_seconds=_to_int(data.get("keepalive_interval_seconds"), 300, min_val=30, max_val=3600),
            renew_before_seconds=_to_int(data.get("renew_before_seconds"), 1800, min_val=60, max_val=86400),
        )


@dataclass
class CraftPlan:
    gear_id: str
    target_count: int = 0  # 0 = chế liên tục, > 0 = mục tiêu tồn kho
    enabled: bool = False

    def __post_init__(self) -> None:
        self.gear_id = str(self.gear_id or "").strip()
        self.target_count = _to_int(self.target_count, 0, min_val=0)
        self.enabled = bool(self.enabled)

    @property
    def spec(self) -> dict[str, Any]:
        return GEAR_CATALOG.get(self.gear_id, {})

    @property
    def label(self) -> str:
        return str(self.spec.get("label") or self.gear_id)

    @property
    def workshop(self) -> str:
        return str(self.spec.get("workshop") or "")

    @property
    def gear_type(self) -> str:
        return str(self.spec.get("type") or "")

    @property
    def tier(self) -> int:
        return int(self.spec.get("tier") or 1)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CraftPlan":
        return cls(
            gear_id=str(data.get("gear_id") or data.get("id") or ""),
            target_count=data.get("target_count", 0),
            enabled=bool(data.get("enabled", False)),
        )


@dataclass
class CraftCityConfig:
    enabled: bool = True
    name: str = ""
    plans: list[CraftPlan] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "name": self.name,
            "plans": [p.to_dict() for p in self.plans],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CraftCityConfig":
        raw_plans = data.get("plans") or []
        plans = [
            CraftPlan.from_dict(p)
            for p in raw_plans
            if isinstance(p, dict) and (p.get("gear_id") or p.get("id"))
        ]
        return cls(
            enabled=bool(data.get("enabled", True)),
            name=str(data.get("name") or ""),
            plans=plans,
        )


def merge_city_craft_plans(existing_plans: list[CraftPlan]) -> list[CraftPlan]:
    """Hợp nhất bảo toàn quy hoạch quân giới để luôn đủ toàn bộ 16 loại."""
    merged: list[CraftPlan] = []
    seen: set[str] = set()
    for p in existing_plans or []:
        gid = str(p.gear_id or "").strip()
        if not gid or gid not in GEAR_CATALOG or gid in seen:
            continue
        seen.add(gid)
        merged.append(CraftPlan(gear_id=gid, target_count=p.target_count, enabled=p.enabled))

    for gid in GEAR_ORDER:
        if gid in seen:
            continue
        seen.add(gid)
        merged.append(CraftPlan(gear_id=gid, target_count=0, enabled=False))
    return merged


def group_craft_plans_by_workshop(plans: list[CraftPlan]) -> list[tuple[str, list[CraftPlan]]]:
    """Gom nhóm quy hoạch quân giới theo 3 xưởng (Giáp, Vũ khí, Mã xa), giữ nguyên thứ tự trong từng nhóm."""
    buckets: dict[str, list[CraftPlan]] = {ws: [] for ws in WORKSHOP_CATALOG}
    for p in plans or []:
        ws = p.workshop
        if ws in buckets:
            buckets[ws].append(p)
    return [(ws, buckets[ws]) for ws in WORKSHOP_CATALOG]


@dataclass
class CraftProfile:
    even_craft: bool = False
    keep_monitoring: bool = False
    min_batch_size: int = 10
    max_batch_size: int = 0  # 0 = tối đa theo sức chứa xưởng
    reserve_grain: int = 0
    reserve_wood: int = 0
    reserve_stone: int = 0
    reserve_iron: int = 0
    reserve_gold: int = 0
    interval_seconds: float = 20.0
    cities: dict[str, CraftCityConfig] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.even_craft = bool(self.even_craft)
        self.keep_monitoring = bool(self.keep_monitoring)
        self.min_batch_size = _to_int(self.min_batch_size, 10, min_val=1, max_val=100000)
        self.max_batch_size = _to_int(self.max_batch_size, 0, min_val=0, max_val=1000000)
        if 0 < self.max_batch_size < self.min_batch_size:
            self.max_batch_size = self.min_batch_size
        self.reserve_grain = _to_int(self.reserve_grain, 0, min_val=0)
        self.reserve_wood = _to_int(self.reserve_wood, 0, min_val=0)
        self.reserve_stone = _to_int(self.reserve_stone, 0, min_val=0)
        self.reserve_iron = _to_int(self.reserve_iron, 0, min_val=0)
        self.reserve_gold = _to_int(self.reserve_gold, 0, min_val=0)
        self.interval_seconds = _to_float(self.interval_seconds, 20.0, min_val=3.0, max_val=3600.0)

    def reserve_map(self) -> dict[str, int]:
        return {
            "grain": self.reserve_grain,
            "wood": self.reserve_wood,
            "stone": self.reserve_stone,
            "iron": self.reserve_iron,
            "gold": self.reserve_gold,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "even_craft": self.even_craft,
            "keep_monitoring": self.keep_monitoring,
            "min_batch_size": self.min_batch_size,
            "max_batch_size": self.max_batch_size,
            "reserve_grain": self.reserve_grain,
            "reserve_wood": self.reserve_wood,
            "reserve_stone": self.reserve_stone,
            "reserve_iron": self.reserve_iron,
            "reserve_gold": self.reserve_gold,
            "interval_seconds": self.interval_seconds,
            "cities": {cid: cfg.to_dict() for cid, cfg in self.cities.items()},
        }

    @classmethod
    def from_dict(cls, data: Any) -> "CraftProfile":
        if not isinstance(data, dict):
            return cls()
        cities: dict[str, CraftCityConfig] = {}
        raw_cities = data.get("cities")
        if isinstance(raw_cities, dict):
            for cid, cdata in raw_cities.items():
                if not isinstance(cdata, dict):
                    continue
                cities[str(cid)] = CraftCityConfig.from_dict(cdata)
        return cls(
            even_craft=bool(data.get("even_craft", False)),
            keep_monitoring=bool(data.get("keep_monitoring", False)),
            min_batch_size=_to_int(data.get("min_batch_size"), 10, min_val=1, max_val=100000),
            max_batch_size=_to_int(data.get("max_batch_size"), 0, min_val=0, max_val=1000000),
            reserve_grain=_to_int(data.get("reserve_grain"), 0, min_val=0),
            reserve_wood=_to_int(data.get("reserve_wood"), 0, min_val=0),
            reserve_stone=_to_int(data.get("reserve_stone"), 0, min_val=0),
            reserve_iron=_to_int(data.get("reserve_iron"), 0, min_val=0),
            reserve_gold=_to_int(data.get("reserve_gold"), 0, min_val=0),
            interval_seconds=_to_float(data.get("interval_seconds"), 20.0, min_val=3.0, max_val=3600.0),
            cities=cities,
        )


@dataclass
class WelfareProfile:
    auto_stipend: bool = True
    auto_online_gift: bool = True
    interval_seconds: float = 15.0

    def __post_init__(self) -> None:
        self.auto_stipend = bool(self.auto_stipend)
        self.auto_online_gift = bool(self.auto_online_gift)
        self.interval_seconds = _to_float(self.interval_seconds, 15.0, min_val=10.0, max_val=300.0)

    @property
    def enabled(self) -> bool:
        return bool(self.auto_stipend or self.auto_online_gift)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> "WelfareProfile":
        if not isinstance(data, dict):
            return cls()
        return cls(
            auto_stipend=bool(data.get("auto_stipend", True)),
            auto_online_gift=bool(data.get("auto_online_gift", True)),
            interval_seconds=_to_float(data.get("interval_seconds"), 15.0, min_val=10.0, max_val=300.0),
        )


@dataclass
class BinhManBaseConfig:
    base_id: str
    base_kind: str = "city"  # "city" | "outpost"
    name: str = ""
    enabled: bool = False
    from_city_id: str = ""
    radius: int = 30
    man_types: list[str] = field(default_factory=lambda: ["uy-quoc"])
    army_ids: list[str] = field(default_factory=list)
    allow_reinforce: bool = False
    auto_move_camp: bool = True
    approach_distance: int = 2
    army_threshold: int = 30
    min_morale: int = 20
    auto_train_morale: bool = False
    train_morale_goal: int = 60  # 0 | 60 | 80 | 100
    auto_refill: bool = False
    allow_partial_refill: bool = False
    auto_balance: bool = False
    auto_recruit: bool = False
    recruit_reserve_pop: int = 0
    recruit_reserve_gold: int = 0
    refill_mode: str = "per_squad"  # per_squad | shared
    shared_targets: dict[str, int] = field(
        default_factory=lambda: {"infantry": 0, "cavalry": 0, "archery": 0}
    )
    squad_targets: dict[str, dict[str, int]] = field(default_factory=dict)
    skip_wounded: bool = False
    max_runs: int = 0

    def __post_init__(self) -> None:
        self.base_id = str(self.base_id or "").strip()
        self.base_kind = self.base_kind if self.base_kind in ("city", "outpost") else "city"
        self.name = str(self.name or "").strip()
        self.enabled = bool(self.enabled)
        self.from_city_id = str(self.from_city_id or "").strip()
        self.radius = _to_int(self.radius, 30, min_val=1, max_val=WORLD_MAP_SIZE)
        clean_types: list[str] = []
        seen_t: set[str] = set()
        for t in self.man_types or []:
            ts = str(t or "").strip()
            if ts in MAN_CATALOG and ts not in seen_t:
                seen_t.add(ts)
                clean_types.append(ts)
        self.man_types = clean_types
        self.army_ids = dedupe_army_ids(self.army_ids)
        self.allow_reinforce = bool(self.allow_reinforce)
        self.auto_move_camp = bool(self.auto_move_camp)
        self.approach_distance = _to_int(self.approach_distance, 2, min_val=0, max_val=20)
        self.army_threshold = _to_int(self.army_threshold, 30, min_val=0, max_val=95)
        self.min_morale = _to_int(self.min_morale, 20, min_val=20, max_val=100)
        self.auto_train_morale = bool(self.auto_train_morale)
        if self.train_morale_goal not in (0, 60, 80, 100):
            self.train_morale_goal = 60
        self.auto_refill = bool(self.auto_refill)
        self.allow_partial_refill = bool(self.allow_partial_refill)
        self.auto_balance = bool(self.auto_balance)
        self.auto_recruit = bool(self.auto_recruit)
        self.recruit_reserve_pop = _to_int(self.recruit_reserve_pop, 0, min_val=0)
        self.recruit_reserve_gold = _to_int(self.recruit_reserve_gold, 0, min_val=0)
        if self.refill_mode not in REFILL_MODES:
            self.refill_mode = "per_squad"
        self.shared_targets = normalize_shared_targets(self.shared_targets)
        self.squad_targets = normalize_squad_targets(self.squad_targets)
        self.skip_wounded = bool(self.skip_wounded)
        self.max_runs = _to_int(self.max_runs, 0, min_val=0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any, *, fallback_base_id: str = "") -> "BinhManBaseConfig":
        if not isinstance(data, dict):
            return cls(base_id=fallback_base_id)
        bid = str(data.get("base_id") or fallback_base_id).strip()
        raw_types = data.get("man_types")
        if isinstance(raw_types, list):
            man_types = [str(t) for t in raw_types if str(t).strip() in MAN_CATALOG]
        else:
            man_types = [MAN_ORDER[0]]
        return cls(
            base_id=bid,
            base_kind=str(data.get("base_kind") or "city"),
            name=str(data.get("name") or ""),
            enabled=bool(data.get("enabled", False)),
            from_city_id=str(data.get("from_city_id") or ""),
            radius=_to_int(data.get("radius"), 30, min_val=1, max_val=WORLD_MAP_SIZE),
            man_types=man_types,
            army_ids=[str(a) for a in (data.get("army_ids") or []) if str(a).strip()],
            allow_reinforce=bool(data.get("allow_reinforce", False)),
            auto_move_camp=bool(data.get("auto_move_camp", True)),
            approach_distance=_to_int(data.get("approach_distance"), 2, min_val=0, max_val=20),
            army_threshold=_to_int(data.get("army_threshold"), 30, min_val=0, max_val=95),
            min_morale=_to_int(data.get("min_morale"), 20, min_val=20, max_val=100),
            auto_train_morale=bool(data.get("auto_train_morale", False)),
            train_morale_goal=_to_int(data.get("train_morale_goal"), 60),
            auto_refill=bool(data.get("auto_refill", False)),
            allow_partial_refill=bool(data.get("allow_partial_refill", False)),
            auto_balance=bool(data.get("auto_balance", False)),
            auto_recruit=bool(data.get("auto_recruit", False)),
            recruit_reserve_pop=_to_int(data.get("recruit_reserve_pop"), 0, min_val=0),
            recruit_reserve_gold=_to_int(data.get("recruit_reserve_gold"), 0, min_val=0),
            refill_mode=str(data.get("refill_mode") or "per_squad"),
            shared_targets=normalize_shared_targets(data.get("shared_targets")),
            squad_targets=normalize_squad_targets(data.get("squad_targets")),
            skip_wounded=bool(data.get("skip_wounded", False)),
            max_runs=_to_int(data.get("max_runs"), 0, min_val=0),
        )


def merge_binh_man_bases(
    existing_bases: dict[str, BinhManBaseConfig],
    live_cities: list[dict[str, Any]],
    live_outposts: list[dict[str, Any]],
) -> dict[str, BinhManBaseConfig]:
    """Hợp nhất bảo toàn danh sách Căn cứ Bình Man (Thành trì + Doanh trại) theo dữ liệu thực tế."""
    merged: dict[str, BinhManBaseConfig] = {}
    for bid, cfg in (existing_bases or {}).items():
        key = str(bid or "").strip()
        if key:
            merged[key] = BinhManBaseConfig.from_dict(cfg.to_dict(), fallback_base_id=key)

    for city in live_cities or []:
        if not isinstance(city, dict) or not city.get("id"):
            continue
        cid = str(city["id"]).strip()
        title = str(city.get("title") or cid).strip()
        if cid in merged:
            merged[cid].base_kind = "city"
            merged[cid].name = title
            if not merged[cid].from_city_id:
                merged[cid].from_city_id = cid
        else:
            merged[cid] = BinhManBaseConfig(
                base_id=cid,
                base_kind="city",
                name=title,
                enabled=False,
                from_city_id=cid,
            )

    for camp in live_outposts or []:
        if not isinstance(camp, dict) or not camp.get("id"):
            continue
        oid = str(camp["id"]).strip()
        title = str(camp.get("title") or oid).strip()
        if oid in merged:
            merged[oid].base_kind = "outpost"
            merged[oid].name = title
        else:
            merged[oid] = BinhManBaseConfig(
                base_id=oid,
                base_kind="outpost",
                name=title,
                enabled=False,
                from_city_id="",
            )
    return merged


@dataclass
class BinhManProfile:
    auto_claim_emblems: bool = False
    interval_seconds: float = 10.0
    bases: dict[str, BinhManBaseConfig] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.auto_claim_emblems = bool(self.auto_claim_emblems)
        self.interval_seconds = _to_float(self.interval_seconds, 10.0, min_val=2.0, max_val=600.0)
        normalized: dict[str, BinhManBaseConfig] = {}
        for bid, cfg in (self.bases or {}).items():
            key = str(bid or "").strip()
            if not key:
                continue
            if isinstance(cfg, BinhManBaseConfig):
                cfg.base_id = key
                normalized[key] = cfg
            elif isinstance(cfg, dict):
                normalized[key] = BinhManBaseConfig.from_dict(cfg, fallback_base_id=key)
        self.bases = normalized

    def to_dict(self) -> dict[str, Any]:
        return {
            "auto_claim_emblems": self.auto_claim_emblems,
            "interval_seconds": self.interval_seconds,
            "bases": {bid: cfg.to_dict() for bid, cfg in self.bases.items()},
        }

    @classmethod
    def from_dict(cls, data: Any) -> "BinhManProfile":
        if not isinstance(data, dict):
            return cls()
        raw_bases = data.get("bases")
        bases: dict[str, BinhManBaseConfig] = {}
        if isinstance(raw_bases, dict):
            for bid, bdata in raw_bases.items():
                if not isinstance(bdata, dict):
                    continue
                key = str(bid or "").strip()
                if key:
                    bases[key] = BinhManBaseConfig.from_dict(bdata, fallback_base_id=key)
        return cls(
            auto_claim_emblems=bool(data.get("auto_claim_emblems", False)),
            interval_seconds=_to_float(data.get("interval_seconds"), 10.0, min_val=2.0, max_val=600.0),
            bases=bases,
        )


@dataclass
class GoiManBaseConfig:
    base_id: str
    base_kind: str = "city"  # "city" | "outpost"
    name: str = ""
    enabled: bool = False
    from_city_id: str = ""
    near_radius: int = DEFAULT_GOI_MAN_NEAR_RADIUS
    man_types: list[str] = field(default_factory=lambda: ["uy-quoc"])
    army_ids: list[str] = field(default_factory=list)
    army_threshold: int = 30
    min_morale: int = 20
    auto_train_morale: bool = False
    train_morale_goal: int = 60  # 0 | 60 | 80 | 100
    auto_refill: bool = False
    allow_partial_refill: bool = False
    auto_balance: bool = False
    auto_recruit: bool = False
    recruit_reserve_pop: int = 0
    recruit_reserve_gold: int = 0
    refill_mode: str = "per_squad"  # per_squad | shared
    shared_targets: dict[str, int] = field(
        default_factory=lambda: {"infantry": 0, "cavalry": 0, "archery": 0}
    )
    squad_targets: dict[str, dict[str, int]] = field(default_factory=dict)
    skip_wounded: bool = False
    max_runs: int = 0

    def __post_init__(self) -> None:
        self.base_id = str(self.base_id or "").strip()
        self.base_kind = self.base_kind if self.base_kind in ("city", "outpost") else "city"
        self.name = str(self.name or "").strip()
        self.enabled = bool(self.enabled)
        self.from_city_id = str(self.from_city_id or "").strip()
        self.near_radius = _to_int(
            self.near_radius,
            DEFAULT_GOI_MAN_NEAR_RADIUS,
            min_val=MIN_GOI_MAN_NEAR_RADIUS,
            max_val=MAX_GOI_MAN_NEAR_RADIUS,
        )
        clean_types: list[str] = []
        seen_t: set[str] = set()
        for t in self.man_types or []:
            ts = str(t or "").strip()
            if ts in MAN_CATALOG and ts not in seen_t:
                seen_t.add(ts)
                clean_types.append(ts)
        self.man_types = clean_types
        self.army_ids = dedupe_army_ids(self.army_ids)
        self.army_threshold = _to_int(self.army_threshold, 30, min_val=0, max_val=95)
        self.min_morale = _to_int(self.min_morale, 20, min_val=20, max_val=100)
        self.auto_train_morale = bool(self.auto_train_morale)
        if self.train_morale_goal not in (0, 60, 80, 100):
            self.train_morale_goal = 60
        self.auto_refill = bool(self.auto_refill)
        self.allow_partial_refill = bool(self.allow_partial_refill)
        self.auto_balance = bool(self.auto_balance)
        self.auto_recruit = bool(self.auto_recruit)
        self.recruit_reserve_pop = _to_int(self.recruit_reserve_pop, 0, min_val=0)
        self.recruit_reserve_gold = _to_int(self.recruit_reserve_gold, 0, min_val=0)
        if self.refill_mode not in REFILL_MODES:
            self.refill_mode = "per_squad"
        self.shared_targets = normalize_shared_targets(self.shared_targets)
        self.squad_targets = normalize_squad_targets(self.squad_targets)
        self.skip_wounded = bool(self.skip_wounded)
        self.max_runs = _to_int(self.max_runs, 0, min_val=0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any, *, fallback_base_id: str = "") -> "GoiManBaseConfig":
        if not isinstance(data, dict):
            return cls(base_id=fallback_base_id)
        bid = str(data.get("base_id") or fallback_base_id).strip()
        raw_types = data.get("man_types")
        if isinstance(raw_types, list):
            man_types = [str(t) for t in raw_types if str(t).strip() in MAN_CATALOG]
        else:
            man_types = [MAN_ORDER[0]]
        return cls(
            base_id=bid,
            base_kind=str(data.get("base_kind") or "city"),
            name=str(data.get("name") or ""),
            enabled=bool(data.get("enabled", False)),
            from_city_id=str(data.get("from_city_id") or ""),
            near_radius=_to_int(
                data.get("near_radius"),
                DEFAULT_GOI_MAN_NEAR_RADIUS,
                min_val=MIN_GOI_MAN_NEAR_RADIUS,
                max_val=MAX_GOI_MAN_NEAR_RADIUS,
            ),
            man_types=man_types,
            army_ids=[str(a) for a in (data.get("army_ids") or []) if str(a).strip()],
            army_threshold=_to_int(data.get("army_threshold"), 30, min_val=0, max_val=95),
            min_morale=_to_int(data.get("min_morale"), 20, min_val=20, max_val=100),
            auto_train_morale=bool(data.get("auto_train_morale", False)),
            train_morale_goal=_to_int(data.get("train_morale_goal"), 60),
            auto_refill=bool(data.get("auto_refill", False)),
            allow_partial_refill=bool(data.get("allow_partial_refill", False)),
            auto_balance=bool(data.get("auto_balance", False)),
            auto_recruit=bool(data.get("auto_recruit", False)),
            recruit_reserve_pop=_to_int(data.get("recruit_reserve_pop"), 0, min_val=0),
            recruit_reserve_gold=_to_int(data.get("recruit_reserve_gold"), 0, min_val=0),
            refill_mode=str(data.get("refill_mode") or "per_squad"),
            shared_targets=normalize_shared_targets(data.get("shared_targets")),
            squad_targets=normalize_squad_targets(data.get("squad_targets")),
            skip_wounded=bool(data.get("skip_wounded", False)),
            max_runs=_to_int(data.get("max_runs"), 0, min_val=0),
        )


def merge_goi_man_bases(
    existing_bases: dict[str, GoiManBaseConfig],
    live_cities: list[dict[str, Any]],
    live_outposts: list[dict[str, Any]],
) -> dict[str, GoiManBaseConfig]:
    """Hợp nhất bảo toàn danh sách Căn cứ Gọi Man (Thành trì + Doanh trại) theo dữ liệu thực tế."""
    merged: dict[str, GoiManBaseConfig] = {}
    for bid, cfg in (existing_bases or {}).items():
        key = str(bid or "").strip()
        if key:
            merged[key] = GoiManBaseConfig.from_dict(cfg.to_dict(), fallback_base_id=key)

    for city in live_cities or []:
        if not isinstance(city, dict) or not city.get("id"):
            continue
        cid = str(city["id"]).strip()
        title = str(city.get("title") or cid).strip()
        if cid in merged:
            merged[cid].base_kind = "city"
            merged[cid].name = title
            if not merged[cid].from_city_id:
                merged[cid].from_city_id = cid
        else:
            merged[cid] = GoiManBaseConfig(
                base_id=cid,
                base_kind="city",
                name=title,
                enabled=False,
                from_city_id=cid,
            )

    for camp in live_outposts or []:
        if not isinstance(camp, dict) or not camp.get("id"):
            continue
        oid = str(camp["id"]).strip()
        title = str(camp.get("title") or oid).strip()
        if oid in merged:
            merged[oid].base_kind = "outpost"
            merged[oid].name = title
        else:
            merged[oid] = GoiManBaseConfig(
                base_id=oid,
                base_kind="outpost",
                name=title,
                enabled=False,
                from_city_id="",
            )
    return merged


@dataclass
class GoiManProfile:
    auto_claim_emblems: bool = False
    caller_enabled: bool = False
    caller_account_key: str = ""
    interval_seconds: float = 10.0
    bases: dict[str, GoiManBaseConfig] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.auto_claim_emblems = bool(self.auto_claim_emblems)
        self.caller_enabled = bool(self.caller_enabled)
        self.caller_account_key = str(self.caller_account_key or "").strip()
        self.interval_seconds = _to_float(self.interval_seconds, 10.0, min_val=2.0, max_val=600.0)
        normalized: dict[str, GoiManBaseConfig] = {}
        for bid, cfg in (self.bases or {}).items():
            key = str(bid or "").strip()
            if not key:
                continue
            if isinstance(cfg, GoiManBaseConfig):
                cfg.base_id = key
                normalized[key] = cfg
            elif isinstance(cfg, dict):
                normalized[key] = GoiManBaseConfig.from_dict(cfg, fallback_base_id=key)
        self.bases = normalized

    def to_dict(self) -> dict[str, Any]:
        return {
            "auto_claim_emblems": self.auto_claim_emblems,
            "caller_enabled": self.caller_enabled,
            "caller_account_key": self.caller_account_key,
            "interval_seconds": self.interval_seconds,
            "bases": {bid: cfg.to_dict() for bid, cfg in self.bases.items()},
        }

    @classmethod
    def from_dict(cls, data: Any) -> "GoiManProfile":
        if not isinstance(data, dict):
            return cls()
        raw_bases = data.get("bases")
        bases: dict[str, GoiManBaseConfig] = {}
        if isinstance(raw_bases, dict):
            for bid, bdata in raw_bases.items():
                if not isinstance(bdata, dict):
                    continue
                key = str(bid or "").strip()
                if key:
                    bases[key] = GoiManBaseConfig.from_dict(bdata, fallback_base_id=key)
        return cls(
            auto_claim_emblems=bool(data.get("auto_claim_emblems", False)),
            caller_enabled=bool(data.get("caller_enabled", False)),
            caller_account_key=str(data.get("caller_account_key") or "").strip(),
            interval_seconds=_to_float(data.get("interval_seconds"), 10.0, min_val=2.0, max_val=600.0),
            bases=bases,
        )


@dataclass
class Profile:
    version: int = PROFILE_SCHEMA_VERSION
    username: str = ""
    server_id: str = "S1"
    building: BuildingProfile = field(default_factory=BuildingProfile)
    research: ResearchProfile = field(default_factory=ResearchProfile)
    craft: CraftProfile = field(default_factory=CraftProfile)
    thao_phat: ThaoPhatProfile = field(default_factory=ThaoPhatProfile)
    binh_man: BinhManProfile = field(default_factory=BinhManProfile)
    goi_man: GoiManProfile = field(default_factory=GoiManProfile)
    battle: BattleProfile = field(default_factory=BattleProfile)
    arena: ArenaProfile = field(default_factory=ArenaProfile)
    welfare: WelfareProfile = field(default_factory=WelfareProfile)
    session: SessionProfile = field(default_factory=SessionProfile)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "username": self.username,
            "server_id": self.server_id,
            "building": self.building.to_dict(),
            "research": self.research.to_dict(),
            "craft": self.craft.to_dict(),
            "thao_phat": self.thao_phat.to_dict(),
            "binh_man": self.binh_man.to_dict(),
            "goi_man": self.goi_man.to_dict(),
            "battle": self.battle.to_dict(),
            "arena": self.arena.to_dict(),
            "welfare": self.welfare.to_dict(),
            "session": self.session.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any, *, username: str = "", server_id: str = "S1") -> "Profile":
        if not isinstance(data, dict):
            return cls(username=username, server_id=server_id)
        tp_raw = data.get("thao_phat")
        return cls(
            version=PROFILE_SCHEMA_VERSION,
            username=str(data.get("username") or username),
            server_id=str(data.get("server_id") or server_id),
            building=BuildingProfile.from_dict(data.get("building")),
            research=ResearchProfile.from_dict(data.get("research")),
            craft=CraftProfile.from_dict(data.get("craft")),
            thao_phat=ThaoPhatProfile.from_dict(tp_raw),
            binh_man=BinhManProfile.from_dict(data.get("binh_man")),
            goi_man=GoiManProfile.from_dict(data.get("goi_man")),
            battle=BattleProfile.from_dict(data.get("battle"), fallback_thao_phat=tp_raw if isinstance(tp_raw, dict) else None),
            arena=ArenaProfile.from_dict(data.get("arena")),
            welfare=WelfareProfile.from_dict(data.get("welfare")),
            session=SessionProfile.from_dict(data.get("session")),
        )


class ProfileStore:
    def __init__(self, username: str, server_id: str = "S1", base_dir: Optional[Path] = None):
        self.username = str(username).strip()
        self.server_id = str(server_id or "S1").strip()
        self.path = profile_path(self.username, self.server_id, base=base_dir)

    def load(self) -> Profile:
        if not self.path.is_file():
            return Profile(username=self.username, server_id=self.server_id)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return Profile(username=self.username, server_id=self.server_id)
        return Profile.from_dict(raw, username=self.username, server_id=self.server_id)

    def save(self, profile: Profile) -> Path:
        profile.username = self.username
        profile.server_id = self.server_id
        text = json.dumps(profile.to_dict(), ensure_ascii=False, indent=2)
        atomic_write_text(self.path, text)
        return self.path
