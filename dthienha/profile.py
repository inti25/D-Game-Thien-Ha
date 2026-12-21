"""Kho lưu trữ hồ sơ cấu hình riêng cho từng tài khoản (`auto_profile_{username}_{server}.json`)."""

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
from typing import Any, Optional

from .catalog import BUILDING_LABELS, MAX_CAMPAIGN_STAGE, MAX_TECH_LEVEL, TECH_LABELS
from .paths import atomic_write_text, profile_path

PROFILE_SCHEMA_VERSION = 1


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
    plans: list[BuildingPlan] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "plans": [p.to_dict() for p in self.plans]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BuildingCityConfig":
        raw_plans = data.get("plans") or []
        plans = [BuildingPlan.from_dict(p) for p in raw_plans if isinstance(p, dict) and p.get("type")]
        return cls(enabled=bool(data.get("enabled", True)), plans=plans)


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
                if isinstance(cdata, dict):
                    cities[str(cid)] = BuildingCityConfig.from_dict(cdata)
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
    auto_recruit: bool = False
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
        self.army_ids = [str(a).strip() for a in (self.army_ids or []) if str(a).strip()]
        if self.retreat_below is not None:
            self.retreat_below = _to_int(self.retreat_below, 0, min_val=0, max_val=90)
        if self.train_morale_goal not in (0, 60, 80, 100):
            self.train_morale_goal = 60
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
            auto_recruit=bool(data.get("auto_recruit", False)),
            recruit_unit_id=str(data.get("recruit_unit_id") or ""),
            recruit_target_count=_to_int(data.get("recruit_target_count"), 0, min_val=0),
            max_runs=_to_int(data.get("max_runs"), 0, min_val=0),
            interval_seconds=_to_float(data.get("interval_seconds"), 10.0, min_val=2.0, max_val=600.0),
        )


@dataclass
class Profile:
    version: int = PROFILE_SCHEMA_VERSION
    username: str = ""
    server_id: str = "S1"
    building: BuildingProfile = field(default_factory=BuildingProfile)
    research: ResearchProfile = field(default_factory=ResearchProfile)
    thao_phat: ThaoPhatProfile = field(default_factory=ThaoPhatProfile)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "username": self.username,
            "server_id": self.server_id,
            "building": self.building.to_dict(),
            "research": self.research.to_dict(),
            "thao_phat": self.thao_phat.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any, *, username: str = "", server_id: str = "S1") -> "Profile":
        if not isinstance(data, dict):
            return cls(username=username, server_id=server_id)
        return cls(
            version=PROFILE_SCHEMA_VERSION,
            username=str(data.get("username") or username),
            server_id=str(data.get("server_id") or server_id),
            building=BuildingProfile.from_dict(data.get("building")),
            research=ResearchProfile.from_dict(data.get("research")),
            thao_phat=ThaoPhatProfile.from_dict(data.get("thao_phat")),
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
