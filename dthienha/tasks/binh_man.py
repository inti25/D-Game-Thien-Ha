"""Tác vụ tự động Bình Man đa căn cứ (BinhManTask) cho D-Game: Thiên Hạ.

Khớp chính xác bundle trò chơi:
- Quét 2 tầng: `GET /api/map/settlements/overview` (lấy toàn bộ `patrols: [[x, y, level_1..9]]`)
  rồi chỉ gọi `GET /api/map/settlements/{x//32}/{y//32}` cho sector chứa mục tiêu.
- Hỗ trợ 7 bộ tộc **Trại Man** và 2 **Quân hội** sự kiện (`vd27-snow` Tuyết Khấu, `vd27-wind` Hắc Phong Kỵ)
  với kiểm tra hạn mức lượt qua `GET /api/festival`.
- Điều phối đa căn cứ song song (Thành trì & Doanh trại) với **Khóa mục tiêu** (`TargetLockRegistry`)
  và quy tắc **Ưu tiên Căn cứ gần nhất**.
- Doanh trại non-blocking: kiểm tra `GET /api/outposts/quote` kèm dò xoắn ốc ô trống lân cận,
  dời trại qua `POST /api/outposts/order` (`action="move"`), luyện sĩ khí bằng `train-hall`
  (suất Tướng phủ `1 + hall_level // 8`, tiêu hao Lương Kho trại), tự hồi quân về Thành quản quân
  (`from_city_id`) khi dưới `army_threshold %` rồi tái phái ra trại.
- Tự chữa trị thường 24h miễn phí (`officer-heal`, `option="normal"`) khi Võ tướng trọng thương;
  tuyệt đối không tự gọi Thần Y 50 Coin.
- Dùng chung `OrderGuard` và lõi chiến thuật `battle.py` (gồm 4 chốt an toàn Bắt sống Tướng Man).
- Tự động đổi **Phù hiệu Man tộc** (`POST /api/missions/claim` `man-gather-<tribe>`) khi bật tùy chọn.
"""

from dataclasses import dataclass
import json
import logging
import math
import threading
import time
from typing import Any, Callable, Iterable, Optional, Union

from ..battle import (
    BattleTacticsConfig,
    OrderGuard,
    determine_campaign_phase,
    execute_battle_orders,
    extract_capture_context,
    format_launch_order,
    get_active_campaign_runs,
)
from ..catalog import (
    FESTIVAL_MAN_ORDER,
    GOI_MAN_AVOID_MIN_CITY_LEVEL,
    MAN_CATALOG,
    MAN_ID_TO_LEVEL,
    MAN_LEVEL_TO_ID,
    MAP_SECTOR_SIZE,
    MAX_CAMPAIGN_ARMIES,
    MIN_COMBAT_MORALE,
    WORLD_MAP_SIZE,
    barracks_training_slots,
    calc_march_seconds,
    calc_march_speed,
    calc_officer_capacity,
    calc_outpost_move_range,
    calc_train_morale,
    effective_train_goal,
    is_festival_man,
    outpost_hall_slots,
    resolve_auto_train_goal,
)
from ..gateway import DThienHaGateway, GatewayError, SessionExpiredError
from ..military import (
    army_counts_by_kind,
    balance_selected_squads,
    parse_officer_injury,
    refill_selected_squads,
    scale_counts_proportionally,
)
from ..profile import BinhManBaseConfig, BinhManProfile, ManBaseConfig
from .base import format_duration_s, is_army_combat_ready, now_ms_from_state

logger = logging.getLogger("dthienha.tasks.binh_man")

_MAX_SAFE_INJURED_TS = 10**15
_LOCK_TTL_SECONDS = 900.0
_OVERVIEW_CACHE_TTL_S = 10.0
_FESTIVAL_CACHE_TTL_S = 25.0
_MAX_MOVE_QUOTE_CANDIDATES = 12
_MAX_SETTLEMENT_SIDE_PAD = 2  # Thành cấp 3 có mapSide=3 → origin có thể nằm lùi 2 ô sang sector kề
_MORALE_LAUNCH_MARGIN_S = 5.0
_FESTIVAL_BLOCK_INFO: dict[str, tuple[str, str]] = {
    "inactive": ("festival_inactive", "⏸️ [{label}] Sự kiện Quân hội chưa mở hoặc đã kết thúc — tạm chờ."),
    "exhausted": ("festival_quota_exhausted", "⏸️ [{label}] Đã hết lượt Quân hội hôm nay — tạm chờ hồi lượt."),
    "unavailable": ("festival_unavailable", "⚠️ [{label}] Không đọc được hạn mức Quân hội — tạm chờ thử lại."),
}


@dataclass
class ManSite:
    site_id: str
    camp: str
    level: int
    title: str
    x: int
    y: int
    fighting: bool
    distance: float
    march_seconds: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "site_id": self.site_id,
            "camp": self.camp,
            "kind": str(MAN_CATALOG.get(self.camp, {}).get("kind") or "tribe"),
            "level": self.level,
            "title": self.title,
            "x": self.x,
            "y": self.y,
            "fighting": self.fighting,
            "distance": round(self.distance, 2),
            "march_seconds": self.march_seconds,
        }


class TargetLockRegistry:
    """Bộ khóa mục tiêu thread-safe cho các Trại Man giữa nhiều Căn cứ."""

    def __init__(self, ttl_seconds: float = _LOCK_TTL_SECONDS):
        self._lock = threading.Lock()
        self._ttl = max(30.0, float(ttl_seconds))
        self._locks: dict[str, tuple[str, float]] = {}

    def _prune_unlocked(self, now: float) -> None:
        expired = [sid for sid, (_owner, exp) in self._locks.items() if exp <= now]
        for sid in expired:
            del self._locks[sid]

    def prune_expired(self) -> None:
        with self._lock:
            self._prune_unlocked(time.monotonic())

    def claim(self, site_id: str, owner_base_id: str) -> bool:
        sid = str(site_id or "").strip()
        owner = str(owner_base_id or "").strip()
        if not sid or not owner:
            return False
        now = time.monotonic()
        with self._lock:
            self._prune_unlocked(now)
            existing = self._locks.get(sid)
            if existing is not None and existing[0] != owner:
                return False
            self._locks[sid] = (owner, now + self._ttl)
            return True

    def release(self, site_id: str, owner_base_id: Optional[str] = None) -> None:
        sid = str(site_id or "").strip()
        if not sid:
            return
        with self._lock:
            existing = self._locks.get(sid)
            if existing is None:
                return
            if owner_base_id is None or existing[0] == str(owner_base_id).strip():
                del self._locks[sid]

    def is_locked_by_other(self, site_id: str, owner_base_id: str) -> bool:
        sid = str(site_id or "").strip()
        owner = str(owner_base_id or "").strip()
        if not sid:
            return False
        now = time.monotonic()
        with self._lock:
            self._prune_unlocked(now)
            existing = self._locks.get(sid)
            return existing is not None and existing[0] != owner

    def is_locked_with_prefix(self, site_id: str, prefix: str) -> bool:
        sid = str(site_id or "").strip()
        if not sid or not prefix:
            return False
        now = time.monotonic()
        with self._lock:
            self._prune_unlocked(now)
            existing = self._locks.get(sid)
            return existing is not None and existing[0].startswith(prefix)

    def clear(self) -> None:
        with self._lock:
            self._locks.clear()

    def clear_where(self, predicate: Callable[[str], bool]) -> None:
        with self._lock:
            for sid in [k for k, (owner, _exp) in self._locks.items() if predicate(owner)]:
                del self._locks[sid]


@dataclass(frozen=True)
class ManPeer:
    base_id: str
    x: int
    y: int
    radius: float
    man_types: frozenset[str]


@dataclass(frozen=True)
class TrackedManRun:
    base_id: str
    site_id: str
    camp: str = ""


def _non_neg_int(val: Any) -> int:
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError):
        return 0


def parse_festival_payload(data: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Chuẩn hóa payload `GET /api/festival` thành cấu trúc hạn mức lượt Quân hội."""
    if not isinstance(data, dict):
        return {"phase": "", "active": False, "daily": 0, "cap": 0, "counters": {}}
    phase = str(data.get("phase") or "").strip()
    active = phase == "active"
    hunt = data.get("hunt") if isinstance(data.get("hunt"), dict) else {}
    daily = _non_neg_int(hunt.get("daily"))
    cap = _non_neg_int(hunt.get("cap"))
    raw_counters = data.get("counters") if isinstance(data.get("counters"), list) else []
    counters: dict[str, dict[str, Any]] = {}
    for cid in FESTIVAL_MAN_ORDER:
        spec = MAN_CATALOG[cid]
        idx = int(spec.get("festival_index", 0))
        entry = raw_counters[idx] if 0 <= idx < len(raw_counters) and isinstance(raw_counters[idx], dict) else {}
        left = _non_neg_int(entry.get("left"))
        held = _non_neg_int(entry.get("held"))
        raw_avail = entry.get("available")
        available = _non_neg_int(raw_avail) if raw_avail is not None else left
        counters[cid] = {
            "id": cid,
            "title": str(spec.get("title") or cid),
            "left": left,
            "held": held,
            "available": available,
            "cap": cap,
        }
    return {
        "phase": phase,
        "active": active,
        "daily": daily,
        "cap": cap,
        "counters": counters,
    }


def summarize_festival_status(gateway: DThienHaGateway) -> dict[str, Any]:
    """Đọc tóm tắt trạng thái sự kiện & lượt Quân hội an toàn cho API/UI."""
    if not hasattr(gateway, "get_festival"):
        return {"phase": "", "active": False, "daily": 0, "cap": 0, "counters": {}}
    try:
        raw = gateway.get_festival()
    except SessionExpiredError:
        raise
    except GatewayError as exc:
        return {
            "phase": "",
            "active": False,
            "daily": 0,
            "cap": 0,
            "counters": {},
            "error": str(exc),
        }
    return parse_festival_payload(raw)


class FestivalQuotaTracker:
    """Theo dõi trạng thái sự kiện và hạn mức lượt Quân hội (`GET /api/festival`)."""

    def __init__(
        self,
        gateway: DThienHaGateway,
        *,
        ttl_s: float = _FESTIVAL_CACHE_TTL_S,
        clock_fn: Callable[[], float] = time.monotonic,
    ):
        self.gateway = gateway
        self.ttl_s = max(1.0, float(ttl_s))
        self._clock = clock_fn
        self._snapshot: Optional[dict[str, Any]] = None
        self._fetched_at: float = -1.0
        self._cycle_snapshot: Optional[dict[str, Any]] = None
        self._cycle_consumed: dict[str, int] = {}
        self.consumed_version: int = 0

    def invalidate(self) -> None:
        self._fetched_at = -1.0

    def reset(self) -> None:
        self.invalidate()
        self._snapshot = None
        self._cycle_snapshot = None
        self._cycle_consumed.clear()
        self.consumed_version = 0

    def begin_cycle(self, *, enabled: bool) -> None:
        self._cycle_consumed.clear()
        self._cycle_snapshot = self.refresh() if enabled else None

    def consume(self, camp_id: str) -> bool:
        cid = str(camp_id or "").strip()
        if not is_festival_man(cid):
            return False
        self._cycle_consumed[cid] = self._cycle_consumed.get(cid, 0) + 1
        self.consumed_version += 1
        return True

    def refresh(self, *, force: bool = False) -> Optional[dict[str, Any]]:
        if not hasattr(self.gateway, "get_festival"):
            return None
        now = self._clock()
        if not force and self._fetched_at >= 0 and (now - self._fetched_at) < self.ttl_s:
            return self._snapshot
        try:
            raw = self.gateway.get_festival()
        except SessionExpiredError:
            raise
        except GatewayError:
            self._fetched_at = now
            self._snapshot = None
            return None
        self._snapshot = parse_festival_payload(raw)
        self._fetched_at = now
        return self._snapshot

    def filter_eligible_types(self, man_types: list[str]) -> tuple[list[str], str]:
        """Lọc danh sách mục tiêu hợp lệ theo trạng thái sự kiện & lượt Quân hội còn lại."""
        snapshot = self._cycle_snapshot
        consumed = self._cycle_consumed
        eligible: list[str] = []
        festival_reasons: set[str] = set()
        for raw_t in man_types or []:
            cid = str(raw_t or "").strip()
            if cid not in MAN_CATALOG:
                continue
            if not is_festival_man(cid):
                eligible.append(cid)
                continue
            if snapshot is None:
                festival_reasons.add("unavailable")
                continue
            if not snapshot.get("active"):
                festival_reasons.add("inactive")
                continue
            counter = (snapshot.get("counters") or {}).get(cid)
            if not isinstance(counter, dict):
                festival_reasons.add("unavailable")
                continue
            remaining = int(counter.get("available") or 0) - int(consumed.get(cid, 0))
            if remaining <= 0:
                festival_reasons.add("exhausted")
                continue
            eligible.append(cid)

        if eligible:
            return eligible, ""
        for key in ("inactive", "exhausted", "unavailable"):
            if key in festival_reasons:
                return [], key
        return [], ""


@dataclass
class PullableSiteStats:
    skipped_near_other: int = 0


def normalize_friendly_logins(logins: Optional[Iterable[str]]) -> frozenset[str]:
    if not logins:
        return frozenset()
    return frozenset(str(x or "").strip().lower() for x in logins if str(x or "").strip())


def _settlement_is_avoided_other_player(
    s: dict[str, Any],
    friendly_logins: frozenset[str],
    *,
    min_city_level: int = GOI_MAN_AVOID_MIN_CITY_LEVEL,
) -> bool:
    # Bundle game dùng `kind !== "man"` và `kind !== "outpost"` cho Thành trì (thường không gắn `kind="city"`).
    if not isinstance(s, dict) or s.get("kind") == "man":
        return False
    if bool(s.get("own")):
        return False
    login = str(s.get("login") or "").strip().lower()
    if login and login in friendly_logins:
        return False
    if s.get("kind") == "outpost":
        return True
    if bool(s.get("building")):
        return False
    try:
        level = int(s.get("level") or 0)
    except (TypeError, ValueError):
        level = 0
    return level >= int(min_city_level)


def _chebyshev_distance_to_settlement(mx: int, my: int, s: dict[str, Any]) -> Optional[int]:
    origin = s.get("origin")
    raw_x: Any = None
    raw_y: Any = None
    if isinstance(origin, dict):
        raw_x = origin.get("x")
        raw_y = origin.get("y")
    if raw_x is None or raw_y is None:
        raw_x = s.get("x")
        raw_y = s.get("y")
    if raw_x is None or raw_y is None:
        return None
    try:
        ox = int(raw_x)
        oy = int(raw_y)
    except (TypeError, ValueError):
        return None
    try:
        side = max(1, int(s.get("mapSide") or 1))
    except (TypeError, ValueError):
        side = 1
    return max(0, ox - mx, mx - (ox + side - 1), oy - my, my - (oy + side - 1))


class ManMapScanner:
    """Quét Trại Man 2 tầng (`overview` → `sector`) có cache ngắn hạn theo chu kỳ."""

    def __init__(
        self,
        gateway: DThienHaGateway,
        *,
        overview_ttl_s: float = _OVERVIEW_CACHE_TTL_S,
        clock_fn: Callable[[], float] = time.monotonic,
    ):
        self.gateway = gateway
        self.overview_ttl_s = max(1.0, float(overview_ttl_s))
        self._clock = clock_fn
        self._overview_patrols: list[tuple[int, int, int]] = []
        self._overview_occupied: set[tuple[int, int]] = set()
        self._overview_at: float = -1.0
        self._sector_cache: dict[tuple[int, int], tuple[float, list[dict[str, Any]]]] = {}

    def invalidate(self) -> None:
        self._overview_at = -1.0
        self._overview_occupied.clear()
        self._sector_cache.clear()

    def get_occupied_coords(self, *, force_refresh: bool = False) -> set[tuple[int, int]]:
        """Tập tọa độ (x, y) đang có công trình/thành/trại từ overview để lọc sơ ô đích."""
        self._get_patrols(force_refresh=force_refresh)
        return set(self._overview_occupied)

    @staticmethod
    def _extract_occupied_coords(data: dict[str, Any]) -> set[tuple[int, int]]:
        occupied: set[tuple[int, int]] = set()
        for entry in data.get("patrols") or []:
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                try:
                    occupied.add((int(entry[0]), int(entry[1])))
                except (TypeError, ValueError):
                    continue
        for s in data.get("settlements") or []:
            if isinstance(s, dict):
                try:
                    occupied.add((int(s["x"]), int(s["y"])))
                except (KeyError, TypeError, ValueError):
                    continue
            elif isinstance(s, (list, tuple)) and len(s) >= 2:
                try:
                    occupied.add((int(s[0]), int(s[1])))
                except (TypeError, ValueError):
                    continue
        return occupied

    def count_patrols_by_type(
        self,
        man_types: list[str],
        *,
        force_refresh: bool = False,
    ) -> dict[str, int]:
        """Đếm số mục tiêu đang xuất hiện trên toàn Sơn Hà Đồ theo từng loại."""
        allowed = {str(t) for t in (man_types or []) if str(t) in MAN_CATALOG}
        counts = {t: 0 for t in allowed}
        if not allowed:
            return counts
        for _x, _y, lv in self._get_patrols(force_refresh=force_refresh):
            camp_id = MAN_LEVEL_TO_ID.get(lv)
            if camp_id and camp_id in counts:
                counts[camp_id] += 1
        return counts

    def has_other_player_settlement_near(
        self,
        mx: int,
        my: int,
        radius: int,
        *,
        friendly_logins: Optional[Iterable[str]] = None,
        min_city_level: int = GOI_MAN_AVOID_MIN_CITY_LEVEL,
        force_refresh: bool = False,
        fresh_sectors: Optional[set[tuple[int, int]]] = None,
    ) -> bool:
        """Kiểm tra có Thành trì Lv.3+ (hoặc Doanh trại) của người chơi khác nằm trong `radius` ô (Chebyshev tới mép)."""
        r = max(0, int(radius))
        if r <= 0:
            return False
        friendly = normalize_friendly_logins(friendly_logins)
        x_lo = max(0, int(mx) - r - _MAX_SETTLEMENT_SIDE_PAD)
        x_hi = min(WORLD_MAP_SIZE - 1, int(mx) + r)
        y_lo = max(0, int(my) - r - _MAX_SETTLEMENT_SIDE_PAD)
        y_hi = min(WORLD_MAP_SIZE - 1, int(my) + r)
        cx_lo, cx_hi = x_lo // MAP_SECTOR_SIZE, x_hi // MAP_SECTOR_SIZE
        cy_lo, cy_hi = y_lo // MAP_SECTOR_SIZE, y_hi // MAP_SECTOR_SIZE
        for cy in range(cy_lo, cy_hi + 1):
            for cx in range(cx_lo, cx_hi + 1):
                key = (cx, cy)
                should_refresh = force_refresh and (fresh_sectors is None or key not in fresh_sectors)
                settlements = self._get_sector_settlements(cx, cy, force_refresh=should_refresh)
                if fresh_sectors is not None and should_refresh:
                    fresh_sectors.add(key)
                for s in settlements:
                    if not _settlement_is_avoided_other_player(
                        s, friendly, min_city_level=min_city_level
                    ):
                        continue
                    edge_dist = _chebyshev_distance_to_settlement(int(mx), int(my), s)
                    if edge_dist is not None and edge_dist <= r:
                        return True
        return False

    def find_pullable_site(
        self,
        origin_x: int,
        origin_y: int,
        man_type: str,
        *,
        owner_base_id: str = "",
        exclude_peers: Optional[list[ManPeer]] = None,
        locks: Optional[TargetLockRegistry] = None,
        avoid_other_radius: int = 0,
        friendly_logins: Optional[Iterable[str]] = None,
        min_city_level: int = GOI_MAN_AVOID_MIN_CITY_LEVEL,
        stats: Optional[PullableSiteStats] = None,
        force_refresh: bool = False,
    ) -> Optional[ManSite]:
        """Tìm 1 mục tiêu chưa giao chiến trên toàn bản đồ 512×512 để kéo bằng Man tộc lệnh.

        Ưu tiên mục tiêu nằm ngoài bán kính các Căn cứ Bình Man đang bật (`exclude_peers`),
        chỉ quay sang bãi trong vùng khi bên ngoài không còn mục tiêu khả dụng.
        Khi `avoid_other_radius > 0`, chặn cứng mọi mục tiêu nằm sát Thành trì Lv.3+ hoặc
        Doanh trại của người chơi khác (miễn trừ các tài khoản trong `friendly_logins`).
        """
        camp_id = str(man_type or "").strip()
        if camp_id not in MAN_CATALOG:
            return None
        avoid_r = max(0, int(avoid_other_radius or 0))
        friendly = normalize_friendly_logins(friendly_logins) if avoid_r > 0 else frozenset()
        fresh_sectors: set[tuple[int, int]] = set()
        patrols = self._get_patrols(force_refresh=force_refresh)
        outside: list[tuple[float, int, int, int]] = []
        inside: list[tuple[float, int, int, int]] = []
        for x, y, lv in patrols:
            if MAN_LEVEL_TO_ID.get(lv) != camp_id:
                continue
            dist = math.hypot(x - origin_x, y - origin_y)
            in_peer = False
            if exclude_peers:
                for peer in exclude_peers:
                    if camp_id in peer.man_types and math.hypot(x - peer.x, y - peer.y) <= peer.radius + 1e-6:
                        in_peer = True
                        break
            bucket = inside if in_peer else outside
            bucket.append((dist, x, y, lv))
        outside.sort(key=lambda item: (item[0], item[1], item[2]))
        inside.sort(key=lambda item: (item[0], item[1], item[2]))

        for _dist, x, y, lv in outside + inside:
            sec_key = (max(0, x) // MAP_SECTOR_SIZE, max(0, y) // MAP_SECTOR_SIZE)
            refresh_sec = force_refresh and sec_key not in fresh_sectors
            site = self._resolve_site(x, y, camp_id, lv, origin_x, origin_y, force_refresh=refresh_sec)
            if refresh_sec:
                fresh_sectors.add(sec_key)
            if site is None or site.fighting:
                continue
            if locks is not None and locks.is_locked_by_other(site.site_id, owner_base_id):
                continue
            if avoid_r > 0 and self.has_other_player_settlement_near(
                site.x,
                site.y,
                avoid_r,
                friendly_logins=friendly,
                min_city_level=min_city_level,
                force_refresh=force_refresh,
                fresh_sectors=fresh_sectors,
            ):
                if stats is not None:
                    stats.skipped_near_other += 1
                continue
            return site
        return None

    def _get_patrols(self, *, force_refresh: bool = False) -> list[tuple[int, int, int]]:
        now = self._clock()
        if not force_refresh and self._overview_at >= 0 and (now - self._overview_at) < self.overview_ttl_s:
            return self._overview_patrols
        data = self.gateway.get_map_overview()
        parsed: list[tuple[int, int, int]] = []
        for entry in data.get("patrols") or []:
            if isinstance(entry, (list, tuple)) and len(entry) >= 3:
                try:
                    x, y, lv = int(entry[0]), int(entry[1]), int(entry[2])
                except (TypeError, ValueError):
                    continue
                if lv in MAN_LEVEL_TO_ID:
                    parsed.append((x, y, lv))
        self._overview_patrols = parsed
        self._overview_occupied = self._extract_occupied_coords(data)
        self._overview_at = now
        return parsed

    def _get_sector_settlements(
        self,
        cx: int,
        cy: int,
        *,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        key = (int(cx), int(cy))
        now = self._clock()
        cached = self._sector_cache.get(key)
        if not force_refresh and cached is not None and (now - cached[0]) < self.overview_ttl_s:
            return cached[1]
        data = self.gateway.get_map_sector(cx, cy)
        settlements = [s for s in (data.get("settlements") or []) if isinstance(s, dict)]
        self._sector_cache[key] = (now, settlements)
        return settlements

    def _is_yielded_to_closer_peer(
        self,
        x: int,
        y: int,
        camp_id: str,
        my_dist: float,
        owner_base_id: str,
        peers: Optional[list[ManPeer]],
    ) -> bool:
        if not peers or not owner_base_id:
            return False
        for peer in peers:
            if peer.base_id == owner_base_id or camp_id not in peer.man_types:
                continue
            p_dist = math.hypot(x - peer.x, y - peer.y)
            if p_dist <= peer.radius and p_dist < my_dist - 1e-6:
                return True
        return False

    def _resolve_site(
        self,
        x: int,
        y: int,
        camp_id: str,
        level: int,
        origin_x: int,
        origin_y: int,
        *,
        force_refresh: bool = False,
    ) -> Optional[ManSite]:
        cx = max(0, x) // MAP_SECTOR_SIZE
        cy = max(0, y) // MAP_SECTOR_SIZE
        settlements = self._get_sector_settlements(cx, cy, force_refresh=force_refresh)
        match: Optional[dict[str, Any]] = None
        for s in settlements:
            if s.get("kind") != "man":
                continue
            if int(s.get("x", -1)) == x and int(s.get("y", -1)) == y:
                if not s.get("camp") or str(s.get("camp")) == camp_id:
                    match = s
                    break
        if match is None or not match.get("id"):
            return None
        resolved_camp = str(match.get("camp") or camp_id)
        resolved_level = int(match.get("level") or level or MAN_ID_TO_LEVEL.get(resolved_camp, 1))
        title = str(match.get("title") or MAN_CATALOG.get(resolved_camp, {}).get("title") or resolved_camp)
        return ManSite(
            site_id=str(match["id"]),
            camp=resolved_camp,
            level=resolved_level,
            title=title,
            x=int(match.get("x", x)),
            y=int(match.get("y", y)),
            fighting=bool(match.get("fighting", False)),
            distance=math.hypot(x - origin_x, y - origin_y),
        )

    def _sorted_candidates(
        self,
        origin_x: int,
        origin_y: int,
        radius: float,
        man_types: list[str],
        *,
        force_refresh: bool = False,
    ) -> list[tuple[float, int, int, str, int]]:
        allowed_types = {str(t) for t in (man_types or []) if str(t) in MAN_CATALOG}
        if not allowed_types:
            return []
        patrols = self._get_patrols(force_refresh=force_refresh)
        candidates: list[tuple[float, int, int, str, int]] = []
        max_r = float(radius)
        for x, y, lv in patrols:
            camp_id = MAN_LEVEL_TO_ID.get(lv)
            if not camp_id or camp_id not in allowed_types:
                continue
            dist = math.hypot(x - origin_x, y - origin_y)
            if dist <= max_r + 1e-9:
                candidates.append((dist, x, y, camp_id, lv))
        candidates.sort(
            key=lambda item: (
                0 if is_festival_man(item[3]) else 1,
                item[0],
                item[3],
                item[1],
                item[2],
            )
        )
        return candidates

    def find_nearest(
        self,
        origin_x: int,
        origin_y: int,
        radius: float,
        man_types: list[str],
        *,
        owner_base_id: str = "",
        allow_reinforce: bool = False,
        peers: Optional[list[ManPeer]] = None,
        locks: Optional[TargetLockRegistry] = None,
        force_refresh: bool = False,
    ) -> Optional[ManSite]:
        candidates = self._sorted_candidates(origin_x, origin_y, radius, man_types, force_refresh=force_refresh)
        for dist, x, y, camp_id, lv in candidates:
            if self._is_yielded_to_closer_peer(x, y, camp_id, dist, owner_base_id, peers):
                continue
            site = self._resolve_site(x, y, camp_id, lv, origin_x, origin_y, force_refresh=force_refresh)
            if site is None:
                continue
            if site.fighting and not allow_reinforce:
                continue
            if locks is not None and locks.is_locked_by_other(site.site_id, owner_base_id):
                continue
            return site
        return None

    def scan_nearby(
        self,
        origin_x: int,
        origin_y: int,
        radius: float,
        man_types: list[str],
        *,
        allow_reinforce: bool = True,
        limit: int = 30,
        force_refresh: bool = False,
    ) -> list[ManSite]:
        candidates = self._sorted_candidates(origin_x, origin_y, radius, man_types, force_refresh=force_refresh)
        results: list[ManSite] = []
        max_items = max(1, int(limit))
        for _dist, x, y, camp_id, lv in candidates:
            site = self._resolve_site(x, y, camp_id, lv, origin_x, origin_y, force_refresh=force_refresh)
            if site is None:
                continue
            if site.fighting and not allow_reinforce:
                continue
            results.append(site)
            if len(results) >= max_items:
                break
        return results


def build_man_launch_option(
    army_ids: list[str],
    formation: str,
    tactic: str,
    man_level: int,
    site_id: str,
    *,
    from_camp: str = "",
    from_city: str = "",
    retreat_below: Optional[int] = None,
) -> str:
    """Đóng gói `option` JSON cho `launch-campaign` đánh Trại Man (khớp bundle `play-AKNVZD3N.js`)."""
    arr: list[Any] = [list(army_ids), str(formation), str(tactic), int(man_level), str(site_id)]
    if from_camp:
        arr.append(str(from_camp))
        arr.append(str(from_city))
    if retreat_below is not None:
        arr.append(int(retreat_below))
    return json.dumps(arr, separators=(",", ":"))


def _is_officer_healing(officer: dict[str, Any]) -> bool:
    return parse_officer_injury(officer)[1]


def _find_wounded_refs(
    items: list[dict[str, Any]],
    state: dict[str, Any],
    *,
    is_garrison: bool = False,
) -> tuple[list[tuple[str, str]], set[str]]:
    """Thu thập `(officer_id, title)` của Võ tướng/Mưu sĩ trọng thương và tập `army_id` bị ảnh hưởng."""
    officers_by_id: dict[str, dict[str, Any]] = {}
    officers_by_title: dict[str, dict[str, Any]] = {}
    for o in state.get("officers") or []:
        if not isinstance(o, dict):
            continue
        oid = str(o.get("id") or "")
        if oid:
            officers_by_id[oid] = o
        otitle = str(o.get("title") or "").strip()
        if otitle:
            officers_by_title[otitle] = o

    wounded_refs: list[tuple[str, str]] = []
    wounded_army_ids: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        aid = str(item.get("army") or "") if is_garrison else str(item.get("id") or "")
        marshal = item.get("marshal") if isinstance(item.get("marshal"), dict) else {}
        if is_garrison:
            cmd_id = str(item.get("commanderId") or marshal.get("id") or "")
            cmd_title = str(item.get("commander") or item.get("army") or "")
        else:
            cmd_id = str(item.get("officer") or marshal.get("id") or "")
            cmd_title = str(item.get("officerTitle") or item.get("id") or "")
        adv_id = str(item.get("advisor") or "")
        adv_title = str(item.get("advisorTitle") or "").strip()

        cmd_off = officers_by_id.get(cmd_id) or officers_by_title.get(cmd_title.strip())
        adv_off = officers_by_id.get(adv_id) or officers_by_title.get(adv_title)
        cmd_wounded = parse_officer_injury(cmd_off)[0]
        adv_wounded = parse_officer_injury(adv_off)[0]

        if item.get("wounded") or cmd_wounded:
            wounded_refs.append((cmd_id, cmd_title))
            if aid:
                wounded_army_ids.add(aid)
        if adv_wounded:
            wounded_refs.append((adv_id, adv_title or adv_id))
            if aid:
                wounded_army_ids.add(aid)
    return wounded_refs, wounded_army_ids


def _heal_wounded_officers_free(
    gateway: DThienHaGateway,
    state: dict[str, Any],
    city_id: str,
    wounded_officer_refs: list[tuple[str, str]],
    notify: Callable[[str], None],
) -> list[str]:
    """Tự gửi `officer-heal` chế độ thường miễn phí (24h) cho tướng trọng thương chưa chữa trị."""
    if not wounded_officer_refs:
        return []
    officers_by_id = {
        str(o.get("id") or ""): o
        for o in (state.get("officers") or [])
        if isinstance(o, dict) and o.get("id")
    }
    officers_by_title = {
        str(o.get("title") or "").strip(): o
        for o in (state.get("officers") or [])
        if isinstance(o, dict) and o.get("title")
    }
    descriptions: list[str] = []
    seen_oids: set[str] = set()
    for oid, title in wounded_officer_refs:
        off = officers_by_id.get(oid) or officers_by_title.get(title.strip())
        resolved_oid = str((off or {}).get("id") or oid).strip()
        resolved_title = str((off or {}).get("title") or title or resolved_oid)
        if not resolved_oid or resolved_oid in seen_oids:
            continue
        seen_oids.add(resolved_oid)
        if off is not None and _is_officer_healing(off):
            injured_ms = int(off["injured"])
            eta = time.strftime("%d/%m %H:%M", time.localtime(injured_ms / 1000.0))
            descriptions.append(f"{resolved_title} (đang chữa đến {eta})")
            continue
        try:
            gateway.heal_officer(resolved_oid, mode="normal", city_id=city_id or None)
            notify(f"🏥 Đã gửi chữa trị thường miễn phí (24h) cho tướng {resolved_title}.")
            descriptions.append(f"{resolved_title} (đã bắt đầu chữa 24h miễn phí)")
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            notify(f"⚠️ Không gửi được lệnh chữa trị thường cho {resolved_title}: {exc}")
            descriptions.append(f"{resolved_title} (chưa chữa được)")
    return descriptions


def _candidate_outpost_tiles(
    cur_x: int,
    cur_y: int,
    target_x: int,
    target_y: int,
    move_range: int,
    approach_distance: int,
) -> list[tuple[int, int]]:
    dist = math.hypot(target_x - cur_x, target_y - cur_y)
    if dist <= 0:
        return []
    desired_stop = max(1.0, float(approach_distance))
    step = min(float(move_range), max(1.0, dist - desired_stop))
    ideal_x = int(round(cur_x + (target_x - cur_x) * (step / dist)))
    ideal_y = int(round(cur_y + (target_y - cur_y) * (step / dist)))
    ideal_x = max(0, min(WORLD_MAP_SIZE - 1, ideal_x))
    ideal_y = max(0, min(WORLD_MAP_SIZE - 1, ideal_y))

    candidates: list[tuple[float, float, int, int]] = []
    seen: set[tuple[int, int]] = set()
    for ring in range(0, 4):
        for dy in range(-ring, ring + 1):
            for dx in range(-ring, ring + 1):
                if max(abs(dx), abs(dy)) != ring:
                    continue
                nx, ny = ideal_x + dx, ideal_y + dy
                if (nx, ny) in seen:
                    continue
                seen.add((nx, ny))
                if not (0 <= nx < WORLD_MAP_SIZE and 0 <= ny < WORLD_MAP_SIZE):
                    continue
                if (nx, ny) == (cur_x, cur_y) or (nx, ny) == (target_x, target_y):
                    continue
                jump = math.ceil(math.hypot(nx - cur_x, ny - cur_y))
                if jump <= 0 or jump > move_range:
                    continue
                rem_to_target = math.hypot(target_x - nx, target_y - ny)
                if rem_to_target >= dist - 1e-6:
                    continue
                candidates.append((rem_to_target, abs(dx) + abs(dy), nx, ny))

    candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return [(x, y) for _rem, _m, x, y in candidates[:_MAX_MOVE_QUOTE_CANDIDATES]]


def _plan_and_move_outpost(
    gateway: DThienHaGateway,
    outpost: dict[str, Any],
    encampment_tech: int,
    target_site: ManSite,
    approach_distance: int,
    city_id: str,
    notify: Callable[[str], None],
) -> tuple[str, Optional[float]]:
    """Dò ô trống hợp lệ qua `outposts/quote` và gửi lệnh dời Doanh trại non-blocking."""
    camp_id = str(outpost.get("id") or "")
    camp_name = str(outpost.get("title") or camp_id)
    cur_x = int(outpost.get("x") or 0)
    cur_y = int(outpost.get("y") or 0)
    move_range = calc_outpost_move_range(encampment_tech)
    tiles = _candidate_outpost_tiles(
        cur_x, cur_y, target_site.x, target_site.y, move_range, approach_distance
    )
    if not tiles:
        notify(f"⚠️ [{camp_name}] Không tìm được ô bước dời hợp lệ về hướng {target_site.title} ({target_site.x}, {target_site.y}).")
        return "outpost_move_blocked", 30.0

    last_reason = ""
    for nx, ny in tiles:
        try:
            q_resp = gateway.quote_outpost_move(camp_id, nx, ny, city_id=city_id or None)
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            last_reason = str(exc)
            continue
        quote = q_resp.get("quote") if isinstance(q_resp.get("quote"), dict) else q_resp
        if not quote.get("eligible"):
            last_reason = str(quote.get("reason") or "Ô không hợp lệ")
            continue
        qx = int(quote.get("x", nx))
        qy = int(quote.get("y", ny))
        duration_ms = int(quote.get("duration") or 0)
        try:
            gateway.outpost_order(
                "move",
                camp_id,
                payload={"x": qx, "y": qy},
                city_id=city_id or None,
            )
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            notify(f"⚠️ [{camp_name}] Lỗi dời trại tới ({qx}, {qy}): {exc}")
            return "outpost_move_failed", 20.0
        wait_s = max(5.0, min((duration_ms / 1000.0) + 1.0, 60.0)) if duration_ms > 0 else 15.0
        notify(
            f"⛺ [{camp_name}] Dời trại ({cur_x}, {cur_y}) → ({qx}, {qy}) áp sát {target_site.title} "
            f"({target_site.x}, {target_site.y}, còn {format_duration_s(duration_ms / 1000.0)})."
        )
        return "outpost_relocating", wait_s

    notify(f"⚠️ [{camp_name}] Các ô hướng tới {target_site.title} đều bị chặn ({last_reason}).")
    return "outpost_move_blocked", 30.0


def _collect_city_coords(state: dict[str, Any]) -> dict[str, tuple[int, int, str]]:
    coords: dict[str, tuple[int, int, str]] = {}
    colonies = state.get("colonies")
    if isinstance(colonies, dict):
        main = colonies.get("main")
        if isinstance(main, dict) and main.get("id"):
            coords[str(main["id"])] = (int(main.get("x") or 0), int(main.get("y") or 0), str(main.get("title") or main["id"]))
        for sub in colonies.get("cities") or []:
            if isinstance(sub, dict) and sub.get("id"):
                coords[str(sub["id"])] = (int(sub.get("x") or 0), int(sub.get("y") or 0), str(sub.get("title") or sub["id"]))
    city = state.get("city")
    if isinstance(city, dict) and city.get("id"):
        cid = str(city["id"])
        if cid not in coords:
            coords[cid] = (int(city.get("x") or 0), int(city.get("y") or 0), str(city.get("title") or cid))
    return coords


def _collect_outposts(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    items = (state.get("outposts") or {}).get("items") or []
    return {str(o["id"]): o for o in items if isinstance(o, dict) and o.get("id")}


def _resolve_target_troops_for_threshold(
    army: dict[str, Any],
    base_cfg: ManBaseConfig,
    leadership_tech: int,
) -> int:
    aid = str(army.get("id") or army.get("army") or "")
    capacity = int(army.get("capacity") or 0)
    if capacity <= 0:
        level = int(army.get("marshalLevel") or (army.get("marshal") or {}).get("level") or 1)
        capacity = calc_officer_capacity(level, leadership_tech)
    if base_cfg.refill_mode == "shared":
        shared_total = sum(max(0, int(v or 0)) for v in (base_cfg.shared_targets or {}).values())
        if shared_total > 0:
            scaled = scale_counts_proportionally(base_cfg.shared_targets, capacity if capacity > 0 else shared_total)
            return sum(scaled.values())
    else:
        tgt_map = base_cfg.squad_targets.get(aid)
        if isinstance(tgt_map, dict) and sum(max(0, int(v or 0)) for v in tgt_map.values()) > 0:
            return sum(max(0, int(v or 0)) for v in tgt_map.values())
    return capacity


@dataclass(frozen=True)
class _MoraleReadiness:
    all_at_threshold: bool
    max_train_remaining_s: float
    blocking_reasons: list[str]
    hard_blocking: bool
    earliest_due_ms: Optional[int]
    has_low_morale: bool
    any_training: bool


def _find_training_job(
    army_id: str,
    jobs: list[dict[str, Any]],
    *,
    city_id: str = "",
    is_outpost: bool = False,
) -> Optional[dict[str, Any]]:
    aid = str(army_id or "")
    if not aid:
        return None
    cid = str(city_id or "")
    for job in jobs or []:
        if not isinstance(job, dict):
            continue
        if str(job.get("army") or "") != aid:
            continue
        if is_outpost:
            job_city = str(job.get("city") or "")
            if cid and job_city and job_city != cid:
                continue
            return job
        ws = str(job.get("workshop") or "")
        if not ws or ws == "barracks":
            return job
    return None


def _has_active_outpost_drill(
    garrison: dict[str, Any],
    drills: list[dict[str, Any]],
    from_city: str,
) -> bool:
    if garrison.get("trainingUntil"):
        return True
    aid = str(garrison.get("army") or "")
    return _find_training_job(aid, drills, city_id=from_city, is_outpost=True) is not None


def _evaluate_morale_readiness(
    armies: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
    *,
    min_morale: int,
    now_ms: int,
    is_outpost: bool = False,
    from_city_id: str = "",
) -> _MoraleReadiness:
    if not armies:
        return _MoraleReadiness(
            all_at_threshold=False,
            max_train_remaining_s=0.0,
            blocking_reasons=["không có đội quân hợp lệ"],
            hard_blocking=True,
            earliest_due_ms=None,
            has_low_morale=False,
            any_training=False,
        )

    blocking_reasons: list[str] = []
    hard_blocking = False
    due_values: list[int] = []
    max_train_rem_s = 0.0
    has_low_morale = False
    any_training = False

    for a in armies:
        aid = str(a.get("army") if is_outpost else a.get("id") or "")
        name = str(a.get("commander") or a.get("officerTitle") or aid or "?")
        morale_f = float(a.get("morale") if a.get("morale") is not None else 0)
        morale_i = int(round(morale_f))
        units = int(a.get("units") or 0)
        load_val = a.get("load")
        cap_val = a.get("capacity")

        if a.get("wounded"):
            blocking_reasons.append(f"{name} (trọng thương)")
            hard_blocking = True
            continue
        if a.get("missingCore"):
            blocking_reasons.append(f"{name} (thiếu Lõi Công thành xa)")
            hard_blocking = True
            continue
        if units <= 0:
            blocking_reasons.append(f"{name} (không còn quân)")
            hard_blocking = True
            continue
        if morale_f < MIN_COMBAT_MORALE:
            blocking_reasons.append(f"{name} (sĩ khí {morale_i} < {MIN_COMBAT_MORALE})")
            hard_blocking = True
            continue
        if load_val is not None and cap_val is not None and float(load_val) > float(cap_val):
            blocking_reasons.append(f"{name} (vượt sức dẫn quân)")
            hard_blocking = True
            continue
        if is_outpost:
            if a.get("fighting"):
                blocking_reasons.append(f"{name} (đang phòng thủ)")
                hard_blocking = True
                continue
        elif not is_army_combat_ready(a):
            blocking_reasons.append(f"{name} ({a.get('status') or 'chưa sẵn sàng'})")
            hard_blocking = True
            continue

        if morale_f >= min_morale:
            continue

        has_low_morale = True
        job = _find_training_job(aid, jobs, city_id=from_city_id, is_outpost=is_outpost)
        raw_due = a.get("trainingUntil")
        if raw_due is None and job is not None:
            raw_due = job.get("due")
        if raw_due is None:
            blocking_reasons.append(f"{name} (sĩ khí {morale_i}/{min_morale}, chưa luyện)")
            continue

        any_training = True
        due_ms = int(raw_due)
        due_values.append(due_ms)

        projected_morale: Optional[float] = None
        if job is not None:
            if job.get("amount") is not None:
                try:
                    projected_morale = min(100.0, morale_f + float(job["amount"]))
                except (TypeError, ValueError):
                    projected_morale = None
            elif job.get("goal") is not None:
                try:
                    goal_val = int(job["goal"] or 0)
                    if goal_val > 0:
                        projected_morale = min(100.0, float(goal_val))
                except (TypeError, ValueError):
                    projected_morale = None

        if projected_morale is None or projected_morale + 1e-6 < min_morale:
            if projected_morale is None:
                blocking_reasons.append(f"{name} (đang luyện, chưa rõ sĩ khí đích)")
            else:
                blocking_reasons.append(
                    f"{name} (luyện xong đạt {int(round(projected_morale))}/{min_morale})"
                )
            continue

        rem_s = max(0.0, (due_ms - now_ms) / 1000.0)
        if rem_s > max_train_rem_s:
            max_train_rem_s = rem_s

    return _MoraleReadiness(
        all_at_threshold=(not blocking_reasons and not has_low_morale),
        max_train_remaining_s=max_train_rem_s,
        blocking_reasons=blocking_reasons,
        hard_blocking=hard_blocking,
        earliest_due_ms=min(due_values) if due_values else None,
        has_low_morale=has_low_morale,
        any_training=any_training,
    )


def _fetch_city_armies(
    gateway: DThienHaGateway,
    main_state: dict[str, Any],
    city_id: str,
    main_cid: str,
) -> list[dict[str, Any]]:
    try:
        city_state = main_state if city_id == main_cid else gateway.get_state(city_id=city_id)
    except SessionExpiredError:
        raise
    except GatewayError:
        return []
    armies = ((city_state.get("services") or {}).get("military") or {}).get("armies") or []
    return [a for a in armies if isinstance(a, dict)]


def _has_active_troops(army: dict[str, Any]) -> bool:
    if int(army.get("units") or 0) > 0:
        return True
    for grp in army.get("groups") or []:
        if isinstance(grp, dict) and int(grp.get("count") or 0) > 0:
            return True
    return False


def _resolve_selected_armies_for_scan(
    gateway: DThienHaGateway,
    state: dict[str, Any],
    cfg: ManBaseConfig,
) -> list[dict[str, Any]]:
    selected_ids = list(cfg.army_ids[:MAX_CAMPAIGN_ARMIES])
    if not selected_ids:
        return []
    main_cid = str((state.get("city") or {}).get("id") or "")

    if cfg.base_kind == "outpost":
        found: dict[str, dict[str, Any]] = {}
        from_city = str(cfg.from_city_id or "").strip()
        for g in state.get("garrisons") or []:
            if not isinstance(g, dict) or g.get("solo"):
                continue
            if str(g.get("camp") or "") != cfg.base_id:
                continue
            if from_city and str(g.get("city") or "") != from_city:
                continue
            aid = str(g.get("army") or "")
            if aid in selected_ids:
                found[aid] = g
        missing = [aid for aid in selected_ids if aid not in found]
        if missing and from_city:
            for a in _fetch_city_armies(gateway, state, from_city, main_cid):
                aid = str(a.get("id") or "")
                if aid in missing:
                    found[aid] = a
        return [found[aid] for aid in selected_ids if aid in found and _has_active_troops(found[aid])]

    by_id = {
        str(a.get("id") or ""): a
        for a in _fetch_city_armies(gateway, state, cfg.base_id, main_cid)
    }
    return [by_id[aid] for aid in selected_ids if aid in by_id and _has_active_troops(by_id[aid])]


def scan_man_sites_for_base(
    gateway: DThienHaGateway,
    state: dict[str, Any],
    cfg: BinhManBaseConfig,
    *,
    limit: int = 30,
) -> tuple[int, int, list[ManSite]]:
    """Quét xem trước các Trại Man quanh 1 Căn cứ Bình Man (dùng chung cho Runtime & CLI)."""
    origin_x, origin_y = 0, 0
    found = False
    if cfg.base_kind == "outpost":
        op = _collect_outposts(state).get(cfg.base_id)
        if op is not None:
            origin_x, origin_y = int(op.get("x") or 0), int(op.get("y") or 0)
            found = True
    else:
        c = _collect_city_coords(state).get(cfg.base_id)
        if c is not None:
            origin_x, origin_y = c[0], c[1]
            found = True
    if not found:
        raise ValueError(f"Căn cứ '{cfg.base_id}' chưa tồn tại trên máy chủ.")
    from ..catalog import MAN_ORDER

    scanner = ManMapScanner(gateway)
    sites = scanner.scan_nearby(
        origin_x,
        origin_y,
        cfg.radius,
        cfg.man_types or list(MAN_ORDER),
        allow_reinforce=True,
        limit=limit,
        force_refresh=True,
    )
    selected_armies = _resolve_selected_armies_for_scan(gateway, state, cfg)
    if selected_armies:
        speed = calc_march_speed(selected_armies)
        for site in sites:
            site.march_seconds = calc_march_seconds(site.distance, speed)
    return origin_x, origin_y, sites


def claim_ready_man_emblems(
    gateway: DThienHaGateway,
    state: dict[str, Any],
    *,
    notify: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    """Đổi mọi Phù hiệu Man tộc đang đủ mốc (`count >= goal`)."""
    man_collection = ((state.get("services") or {}).get("missions") or {}).get("manCollection") or []
    claimed: list[dict[str, Any]] = []
    for item in man_collection:
        if not isinstance(item, dict):
            continue
        tribe_id = str(item.get("id") or "").strip()
        goal = int(item.get("goal") or 0)
        count = int(item.get("count") or 0)
        if not tribe_id or goal <= 0 or count < goal:
            continue
        mission_id = f"man-gather-{tribe_id}"
        try:
            gateway.claim_mission(mission_id)
            title = str(item.get("title") or MAN_CATALOG.get(tribe_id, {}).get("title") or tribe_id)
            notify(f"🏅 Đã đổi {goal} Phù hiệu {title} ({mission_id}).")
            claimed.append({"id": tribe_id, "mission_id": mission_id, "goal": goal, "title": title})
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            notify(f"⚠️ Không đổi được Phù hiệu {tribe_id}: {exc}")
    return claimed


class _ManTaskBase:
    """Lõi dùng chung giữa Bình Man và Gọi Man (khóa, trận đang chạy, chuẩn bị quân, sĩ khí, Doanh trại)."""

    def __init__(
        self,
        gateway: DThienHaGateway,
        *,
        order_guard: Optional[OrderGuard] = None,
        locks: Optional[TargetLockRegistry] = None,
        scanner: Optional[ManMapScanner] = None,
        festival_tracker: Optional[FestivalQuotaTracker] = None,
        notify: Callable[[str], None] = print,
    ):
        self.gateway = gateway
        self.order_guard = order_guard if order_guard is not None else OrderGuard()
        self.locks = locks if locks is not None else TargetLockRegistry()
        self.scanner = scanner if scanner is not None else ManMapScanner(gateway)
        self.festival_tracker = festival_tracker if festival_tracker is not None else FestivalQuotaTracker(gateway)
        self.notify = notify

        self._logged_rounds: set[tuple[str, int]] = set()
        self._active_runs_by_cmd: dict[str, TrackedManRun] = {}
        self._invalidated_festival_cmds: set[str] = set()
        self._festival_blocked_logged: dict[str, str] = {}
        self.runs_completed: dict[str, int] = {}
        self._next_wait_s: Optional[float] = None

    def _reset_common(self) -> None:
        self._logged_rounds.clear()
        self._active_runs_by_cmd.clear()
        self._invalidated_festival_cmds.clear()
        self._festival_blocked_logged.clear()
        self.runs_completed.clear()
        self.scanner.invalidate()
        self.festival_tracker.reset()
        self._next_wait_s = None

    def suggested_wait_seconds(self) -> Optional[float]:
        return self._next_wait_s

    def _update_wait(self, sec: Optional[float]) -> None:
        if sec is None or sec <= 0:
            return
        if self._next_wait_s is None or sec < self._next_wait_s:
            self._next_wait_s = float(sec)

    def _log_battle_outcome(self, run: dict[str, Any], *, task_label: str) -> None:
        report = run.get("report")
        if isinstance(report, dict) and report.get("siteRejected"):
            self.notify(f"⚠️ Trại Man không giao chiến ({report.get('reason') or 'siteRejected'}).")
            return
        battle = run.get("battle") or {}
        won = battle.get("won") if battle.get("won") is not None else (report or {}).get("won")
        if won is None:
            return
        camp_id = str(run.get("camp") or "")
        camp_title = MAN_CATALOG.get(camp_id, {}).get("title", camp_id)
        rounds_cnt = len(battle.get("rounds") or [])
        outcome = "THẮNG" if won else "THUA"
        self.notify(f"⚔️ Kết quả {task_label} {camp_title}: {outcome} sau {rounds_cnt} hiệp.")

    def _handle_active_man_runs_common(
        self,
        main_state: dict[str, Any],
        battle_cfg: BattleTacticsConfig,
        now_ms: int,
        *,
        task_label: str,
        lock_owner_fn: Callable[[str], str],
        adopt_run_fn: Callable[[str, str, str, dict[str, Any]], Optional[TrackedManRun]],
    ) -> list[dict[str, Any]]:
        missions = ((main_state.get("services") or {}).get("missions")) or {}
        all_runs = get_active_campaign_runs(missions)
        man_runs = [r for r in all_runs if str(r.get("camp") or "") in MAN_CATALOG]
        active_cmds = {str(r.get("command") or "") for r in man_runs if r.get("command")}

        # Giải phóng khóa & đếm hoàn thành cho các trận đã kết thúc/rút về
        finished_cmds = [cmd for cmd in list(self._active_runs_by_cmd) if cmd not in active_cmds]
        for cmd in finished_cmds:
            tracked = self._active_runs_by_cmd.pop(cmd)
            self._invalidated_festival_cmds.discard(cmd)
            if tracked.site_id:
                self.locks.release(tracked.site_id, lock_owner_fn(tracked.base_id))
            if is_festival_man(tracked.camp):
                self.festival_tracker.invalidate()
            if tracked.base_id:
                self.runs_completed[tracked.base_id] = self.runs_completed.get(tracked.base_id, 0) + 1
            self.notify(
                f"🏁 Đoàn quân {task_label} đã hoàn tất (căn cứ {tracked.base_id}, tổng: {self.runs_completed.get(tracked.base_id, 0)})."
            )

        capture_ctx = extract_capture_context(main_state)
        for run in man_runs:
            cmd = str(run.get("command") or "")
            camp_id = str(run.get("camp") or "")
            battle_obj = run.get("battle") or {}
            site_id = str((battle_obj.get("targetSite") or {}).get("id") or "")
            adopted = adopt_run_fn(cmd, camp_id, site_id, run)
            if adopted is None:
                continue
            if cmd:
                self._active_runs_by_cmd[cmd] = adopted

            phase = determine_campaign_phase(run, now_ms)
            if phase == "march":
                arrived = int(run.get("arrived") or now_ms)
                rem = max(2.0, (arrived - now_ms) / 1000.0)
                self._update_wait(min(rem + 1.0, 30.0))
                continue
            if phase in ("return", "done"):
                if is_festival_man(camp_id) and cmd and cmd not in self._invalidated_festival_cmds:
                    self._invalidated_festival_cmds.add(cmd)
                    self.festival_tracker.invalidate()
                if phase == "return":
                    due = int(run.get("due") or now_ms)
                    rem = max(2.0, (due - now_ms) / 1000.0)
                    self._update_wait(min(rem + 1.0, 30.0))
                else:
                    self._update_wait(2.0)
                continue

            status, sent_count, detail = execute_battle_orders(
                self.gateway,
                run,
                now_ms,
                battle_cfg,
                order_guard=self.order_guard,
                logged_rounds=self._logged_rounds,
                notify=self.notify,
                capture_ctx=capture_ctx,
            )
            eff_run = detail.get("run") if (isinstance(detail, dict) and isinstance(detail.get("run"), dict)) else run
            is_rejected = bool((eff_run.get("report") or {}).get("siteRejected"))
            if status == "battle_finished" or is_rejected:
                self._log_battle_outcome(eff_run, task_label=task_label)
                if is_rejected:
                    self.scanner.invalidate()
                if is_festival_man(camp_id or str(eff_run.get("camp") or "")):
                    self.festival_tracker.invalidate()
                if cmd in self._active_runs_by_cmd:
                    tracked = self._active_runs_by_cmd.pop(cmd)
                    self.locks.release(tracked.site_id or site_id, lock_owner_fn(tracked.base_id))
                    if tracked.base_id:
                        self.runs_completed[tracked.base_id] = self.runs_completed.get(tracked.base_id, 0) + 1
                self._update_wait(3.0)
            elif status == "orders_sent":
                self._update_wait(3.0 if sent_count else 2.5)
            elif status == "battle_poll_error":
                self._update_wait(5.0)
            else:
                self._update_wait(2.5)
        return man_runs

    def _resolve_effective_man_types(
        self,
        cfg: ManBaseConfig,
        label: str,
    ) -> tuple[list[str], str]:
        effective, reason = self.festival_tracker.filter_eligible_types(cfg.man_types)
        if effective:
            self._festival_blocked_logged.pop(cfg.base_id, None)
            return effective, ""
        if reason:
            status_code, msg_tpl = _FESTIVAL_BLOCK_INFO.get(reason, _FESTIVAL_BLOCK_INFO["unavailable"])
            if self._festival_blocked_logged.get(cfg.base_id) != reason:
                self._festival_blocked_logged[cfg.base_id] = reason
                self.notify(msg_tpl.format(label=label))
            self._update_wait(60.0)
            return [], status_code
        return [], "no_man_type_selected"

    def _handle_wounded_armies(
        self,
        state: dict[str, Any],
        city_id: str,
        label: str,
        wounded_refs: list[tuple[str, str]],
        skip_wounded: bool,
        *,
        action_label: str = "xuất kích",
    ) -> bool:
        """Trả True nếu căn cứ phải tạm dừng chờ bình phục."""
        if not wounded_refs:
            return False
        desc = _heal_wounded_officers_free(self.gateway, state, city_id, wounded_refs, self.notify)
        if not skip_wounded:
            self.notify(f"⏸️ [{label}] Tạm dừng {action_label} vì Võ tướng trọng thương: {', '.join(desc)}.")
            self._update_wait(60.0)
            return True
        return False

    def _prepare_city_squads(
        self,
        city_id: str,
        state: dict[str, Any],
        army_ids: list[str],
        cfg: ManBaseConfig,
        *,
        log_label: str,
        now_ms: int,
        allow_balance: bool = True,
    ) -> Optional[str]:
        """Thứ tự bắt buộc duy nhất: San đều quân -> Bù lính (trước Luyện sĩ khí)."""
        if cfg.auto_balance and allow_balance:
            bal_res = balance_selected_squads(
                self.gateway,
                city_id,
                state,
                army_ids,
                notify=lambda m: self.notify(f"[{log_label}] {m}"),
            )
            if bal_res["transfers"]:
                self._update_wait(3.0)
                return "balanced"
            if bal_res["waiting_training_dues"]:
                rem_s = max(2.0, (min(bal_res["waiting_training_dues"]) - now_ms) / 1000.0)
                self._update_wait(min(rem_s + 1.0, 60.0))
                return "waiting_balance"

        if cfg.auto_refill:
            refill_res = refill_selected_squads(
                self.gateway,
                city_id,
                state,
                army_ids,
                cfg.squad_targets,
                refill_mode=cfg.refill_mode,
                shared_targets=cfg.shared_targets,
                auto_recruit=cfg.auto_recruit,
                reserve_pop=cfg.recruit_reserve_pop,
                reserve_gold=cfg.recruit_reserve_gold,
                notify=lambda m: self.notify(f"[{log_label}] {m}"),
            )
            if refill_res["refilled"] or refill_res["recruited"]:
                self._update_wait(3.0)
                return "refilled"
            if not refill_res["complete"] and not cfg.allow_partial_refill:
                dues = refill_res["waiting_training_dues"]
                self._update_wait(min(max(2.0, (min(dues) - now_ms) / 1000.0) + 1.0, 60.0) if dues else 20.0)
                return "waiting_refill"
        return None

    def _train_morale_in_city(
        self,
        city_id: str,
        state: dict[str, Any],
        target_armies: list[dict[str, Any]],
        cfg: ManBaseConfig,
    ) -> bool:
        if not cfg.auto_train_morale or not target_armies:
            return False
        city = state.get("city") or {}
        mil = ((state.get("services") or {}).get("military")) or {}
        jobs = list(mil.get("jobs") or [])
        grain = float((state.get("resources") or {}).get("grain") or 0)
        slots_info = barracks_training_slots(city.get("buildings") or [], jobs)
        free_slots = slots_info["free"]
        nxt_slot = slots_info["next"]
        desired_goal = resolve_auto_train_goal(cfg.train_morale_goal, cfg.min_morale)

        started = False
        for army in target_armies:
            aid = str(army.get("id") or "")
            morale_f = float(army.get("morale") or 0)
            morale = int(round(morale_f))
            if morale_f >= cfg.min_morale or morale >= 100:
                continue
            if str(army.get("status") or "") == "training":
                continue
            if army.get("wounded") or str(army.get("status") or "") != "idle" or int(army.get("units") or 0) <= 0:
                continue
            if free_slots <= 0 or nxt_slot is None:
                continue
            people = int(army.get("people") or army.get("units") or 0)
            if people <= 0:
                continue
            goal = effective_train_goal(nxt_slot["level"], morale, desired_goal)
            calc = calc_train_morale(nxt_slot["level"], people, morale, goal, int(army.get("quickTraining") or 0))
            if calc["rounds"] <= 0 or grain < calc["grain"]:
                continue
            option = f"{nxt_slot['school']}~{goal}~{nxt_slot['level']}~{calc['quick']}"
            try:
                self.gateway.district_action("train-army", target=aid, option=option, city_id=city_id)
                self.notify(f"🏋️ [{cfg.name or city_id}] Luyện sĩ khí đội {army.get('officerTitle')} ({morale} → {goal or '1 lượt'}).")
                started = True
                grain -= calc["grain"]
                free_slots -= 1
                if free_slots > 0:
                    ref = self.gateway.get_state(city_id=city_id)
                    r_city = ref.get("city") or {}
                    r_mil = ((ref.get("services") or {}).get("military")) or {}
                    slots_info = barracks_training_slots(r_city.get("buildings") or [], r_mil.get("jobs") or [])
                    free_slots = slots_info["free"]
                    nxt_slot = slots_info["next"]
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"⚠️ [{cfg.name or city_id}] Không luyện sĩ khí được cho {army.get('officerTitle')}: {exc}")

        return started

    def _train_morale_in_outpost(
        self,
        outpost: dict[str, Any],
        camp_rows: list[dict[str, Any]],
        cfg: ManBaseConfig,
        from_city: str,
        label: str,
    ) -> bool:
        if not cfg.auto_train_morale or not camp_rows:
            return False
        camp_id = str(outpost.get("id") or cfg.base_id)
        drills = list(outpost.get("drills") or [])
        hall_lv = int((outpost.get("buildings") or {}).get("hall") or 0)
        free_slots = max(0, outpost_hall_slots(hall_lv) - len(drills)) if hall_lv > 0 else 0
        camp_grain = float((outpost.get("stock") or {}).get("grain") or 0)
        desired_goal = resolve_auto_train_goal(cfg.train_morale_goal, cfg.min_morale)

        started_drill = False
        for g in camp_rows:
            aid = str(g.get("army") or "")
            morale_f = float(g.get("morale") or 0)
            morale = int(round(morale_f))
            if morale_f >= cfg.min_morale or morale >= 100:
                continue
            if _has_active_outpost_drill(g, drills, from_city):
                continue
            if free_slots <= 0:
                continue
            people = int(g.get("people") or g.get("units") or 0)
            if people <= 0:
                continue
            goal = effective_train_goal(hall_lv, morale, desired_goal)
            calc = calc_train_morale(hall_lv, people, morale, goal, int(g.get("quickTraining") or 0))
            if calc["rounds"] <= 0 or camp_grain < calc["grain"]:
                continue
            try:
                self.gateway.outpost_order(
                    "train-hall",
                    camp_id,
                    payload={
                        "city": from_city,
                        "army": aid,
                        "goal": goal,
                        "level": hall_lv,
                        "people": people,
                        "morale": morale,
                        "quick": calc["quick"],
                    },
                    city_id=from_city,
                )
                self.notify(f"🏋️ [{label}] Huấn luyện sĩ khí {g.get('commander') or aid} tại Tướng phủ ({morale} → {goal or '1 lượt'}).")
                started_drill = True
                camp_grain -= calc["grain"]
                free_slots -= 1
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"⚠️ [{label}] Không luyện sĩ khí được tại trại cho {g.get('commander') or aid}: {exc}")

        return started_drill

    def _dispatch_home_squads_to_camp(
        self,
        from_city: str,
        camp_id: str,
        at_home_ids: list[str],
        c_by_id: dict[str, dict[str, Any]],
        label: str,
    ) -> str:
        dispatched = False
        for aid in at_home_ids:
            a = c_by_id.get(aid)
            if not a or str(a.get("status") or "") != "idle" or int(a.get("units") or 0) <= 0:
                continue
            try:
                self.gateway.dispatch_outpost_army(from_city, aid, destination=camp_id)
                self.notify(f"➡️ [{label}] Điều động đội {a.get('officerTitle') or aid} ra Doanh trại.")
                dispatched = True
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"⚠️ [{label}] Không điều động được đội {aid} ra trại: {exc}")
        self._update_wait(5.0 if dispatched else 15.0)
        return "dispatching_to_camp" if dispatched else "waiting_home_squads"

    def _retreat_under_strength_outpost_squads(
        self,
        camp_rows: list[dict[str, Any]],
        drills: list[dict[str, Any]],
        cfg: ManBaseConfig,
        from_city: str,
        lead_tech: int,
        label: str,
    ) -> bool:
        if cfg.army_threshold <= 0:
            return False
        retreated = False
        for g in camp_rows:
            aid = str(g.get("army") or "")
            cur_units = int(g.get("units") or sum(army_counts_by_kind(g).values()))
            target_total = _resolve_target_troops_for_threshold(g, cfg, lead_tech)
            if target_total > 0 and (cur_units * 100.0 / target_total) < cfg.army_threshold:
                if _has_active_outpost_drill(g, drills, from_city):
                    continue
                try:
                    self.gateway.dispatch_outpost_army(from_city, aid, destination=None)
                    self.notify(
                        f"↩️ [{label}] Đội {g.get('commander') or aid} còn {cur_units}/{target_total} quân "
                        f"(< {cfg.army_threshold}%), điều về Thành bù quân."
                    )
                    retreated = True
                except SessionExpiredError:
                    raise
                except GatewayError as exc:
                    self.notify(f"⚠️ [{label}] Không hồi được đội {aid} về Thành: {exc}")
        if retreated:
            self._update_wait(5.0)
        return retreated


class BinhManTask(_ManTaskBase):
    """Tác vụ điều phối Bình Man đa căn cứ (Thành trì + Doanh trại) không chặn luồng."""

    def __init__(
        self,
        gateway: DThienHaGateway,
        profile_or_getter: Union[BinhManProfile, Callable[[], BinhManProfile]],
        battle_config_or_getter: Union[BattleTacticsConfig, Callable[[], BattleTacticsConfig]],
        *,
        order_guard: Optional[OrderGuard] = None,
        locks: Optional[TargetLockRegistry] = None,
        scanner: Optional[ManMapScanner] = None,
        festival_tracker: Optional[FestivalQuotaTracker] = None,
        notify: Callable[[str], None] = print,
    ):
        super().__init__(
            gateway,
            order_guard=order_guard,
            locks=locks,
            scanner=scanner,
            festival_tracker=festival_tracker,
            notify=notify,
        )
        self._profile_src = profile_or_getter
        self._battle_src = battle_config_or_getter

    def _current_profile(self) -> BinhManProfile:
        return self._profile_src() if callable(self._profile_src) else self._profile_src

    def _current_battle_config(self) -> BattleTacticsConfig:
        return self._battle_src() if callable(self._battle_src) else self._battle_src

    def reset(self) -> None:
        self._reset_common()
        self.locks.clear_where(lambda owner: not owner.startswith("goiman:"))

    def _handle_active_man_runs(
        self,
        main_state: dict[str, Any],
        battle_cfg: BattleTacticsConfig,
        now_ms: int,
    ) -> list[dict[str, Any]]:
        def _adopt(cmd: str, camp_id: str, site_id: str, run: dict[str, Any]) -> Optional[TrackedManRun]:
            if cmd not in self._active_runs_by_cmd and site_id and self.locks.is_locked_with_prefix(site_id, "goiman:"):
                return None
            battle_obj = run.get("battle") or {}
            from_camp = str(battle_obj.get("fromCamp") or "")
            run_base_id = from_camp or str(run.get("owner") or "")
            prev = self._active_runs_by_cmd.get(cmd) if cmd else None
            return TrackedManRun(
                base_id=(from_camp or (prev.base_id if prev else run_base_id)),
                site_id=(site_id or (prev.site_id if prev else "")),
                camp=(camp_id or (prev.camp if prev else "")),
            )

        return self._handle_active_man_runs_common(
            main_state,
            battle_cfg,
            now_ms,
            task_label="Bình Man",
            lock_owner_fn=lambda base_id: base_id,
            adopt_run_fn=_adopt,
        )

    def _build_peers(
        self,
        enabled_bases: list[BinhManBaseConfig],
        city_coords: dict[str, tuple[int, int, str]],
        outposts: dict[str, dict[str, Any]],
    ) -> list[ManPeer]:
        peers: list[ManPeer] = []
        for cfg in enabled_bases:
            if not cfg.man_types or not cfg.army_ids:
                continue
            if cfg.max_runs > 0 and self.runs_completed.get(cfg.base_id, 0) >= cfg.max_runs:
                continue
            eff_types, _reason = self.festival_tracker.filter_eligible_types(cfg.man_types)
            if not eff_types:
                continue
            if cfg.base_kind == "outpost":
                if not cfg.from_city_id:
                    continue
                op = outposts.get(cfg.base_id)
                if not op or not op.get("ready"):
                    continue
                px, py = int(op.get("x") or 0), int(op.get("y") or 0)
            else:
                c = city_coords.get(cfg.base_id)
                if not c:
                    continue
                px, py = c[0], c[1]
            peers.append(ManPeer(cfg.base_id, px, py, float(cfg.radius), frozenset(eff_types)))
        return peers

    def _launch_man_attack(
        self,
        *,
        owner_base_id: str,
        label: str,
        site: ManSite,
        army_ids: list[str],
        armies: Optional[list[dict[str, Any]]] = None,
        battle_cfg: BattleTacticsConfig,
        city_id: str,
        from_camp: str = "",
        from_city: str = "",
        march_seconds: Optional[int] = None,
        train_remaining_s: Optional[float] = None,
    ) -> str:
        if not self.locks.claim(site.site_id, owner_base_id):
            self._update_wait(5.0)
            return "target_claimed_by_other"
        option_json = build_man_launch_option(
            army_ids,
            battle_cfg.formation,
            battle_cfg.tactic,
            site.level,
            site.site_id,
            from_camp=from_camp,
            from_city=from_city,
            retreat_below=battle_cfg.retreat_below,
        )
        try:
            self.gateway.district_action(
                "launch-campaign",
                target=site.camp,
                option=option_json,
                city_id=city_id,
            )
            if self.festival_tracker.consume(site.camp):
                self.festival_tracker.invalidate()
            prefix = "Xuất quân từ Doanh trại" if from_camp else "Xuất quân"
            extra = ""
            if march_seconds is not None:
                extra += f", hành quân ~{format_duration_s(march_seconds)}"
            if train_remaining_s is not None and train_remaining_s > 0:
                extra += f", luyện sĩ khí còn tối đa {format_duration_s(train_remaining_s)}"
            order_txt = format_launch_order(armies or [], army_ids)
            if order_txt:
                extra += f", thứ tự: {order_txt}"
            self.notify(
                f"🚀 [{label}] {prefix} đánh {site.title} ({site.x}, {site.y}, cách {site.distance:.1f} ô, {len(army_ids)} đội{extra})."
            )
            self._update_wait(4.0)
            return "launched"
        except SessionExpiredError:
            self.locks.release(site.site_id, owner_base_id)
            raise
        except GatewayError as exc:
            self.locks.release(site.site_id, owner_base_id)
            self.scanner.invalidate()
            if is_festival_man(site.camp):
                self.festival_tracker.invalidate()
            self.notify(f"⚠️ [{label}] Không thể xuất quân đánh {site.title}: {exc}")
            self._update_wait(20.0)
            return "launch_failed"

    def _schedule_earliest_due_wait(self, earliest_due_ms: Optional[int], now_ms: int, fallback_s: float) -> None:
        if earliest_due_ms is not None:
            rem_s = max(2.0, (earliest_due_ms - now_ms) / 1000.0)
            self._update_wait(min(rem_s + 1.0, 60.0))
        else:
            self._update_wait(fallback_s)

    def _move_outpost_to_site(
        self,
        outpost: dict[str, Any],
        encampment_tech: int,
        site: ManSite,
        approach_distance: int,
        from_city: str,
    ) -> str:
        status, wait_s = _plan_and_move_outpost(
            self.gateway,
            outpost,
            encampment_tech,
            site,
            approach_distance,
            from_city,
            self.notify,
        )
        if status == "outpost_relocating":
            self.festival_tracker.consume(site.camp)
        self._update_wait(wait_s)
        return status

    def _try_launch_with_morale_check(
        self,
        *,
        owner_base_id: str,
        label: str,
        site: Optional[ManSite],
        armies: list[dict[str, Any]],
        army_ids: list[str],
        readiness: _MoraleReadiness,
        battle_cfg: BattleTacticsConfig,
        city_id: str,
        now_ms: int,
        started_training: bool,
        auto_train_morale: bool = False,
        from_camp: str = "",
        from_city: str = "",
    ) -> str:
        if readiness.blocking_reasons:
            if started_training:
                if readiness.hard_blocking:
                    self.notify(f"⏳ [{label}] Chờ đội sẵn sàng: {', '.join(readiness.blocking_reasons)}.")
                self._update_wait(5.0)
                return "training_morale"
            self._schedule_earliest_due_wait(
                readiness.earliest_due_ms,
                now_ms,
                15.0 if readiness.has_low_morale else 20.0,
            )
            if readiness.hard_blocking:
                self.notify(f"⏳ [{label}] Chờ đội sẵn sàng: {', '.join(readiness.blocking_reasons)}.")
                return "waiting_ready"
            if readiness.has_low_morale and (readiness.any_training or auto_train_morale):
                self.notify(f"⏳ [{label}] Chưa thể xuất quân, chờ luyện sĩ khí: {', '.join(readiness.blocking_reasons)}.")
                return "waiting_morale"
            self.notify(f"⏳ [{label}] Chờ đội sẵn sàng: {', '.join(readiness.blocking_reasons)}.")
            return "waiting_ready"

        if site is None:
            if started_training:
                self._update_wait(5.0)
                return "training_morale"
            self._update_wait(20.0)
            return "no_target"

        march_seconds = calc_march_seconds(site.distance, calc_march_speed(armies))
        if readiness.all_at_threshold:
            return self._launch_man_attack(
                owner_base_id=owner_base_id,
                label=label,
                site=site,
                army_ids=army_ids,
                armies=armies,
                battle_cfg=battle_cfg,
                city_id=city_id,
                from_camp=from_camp,
                from_city=from_city,
                march_seconds=march_seconds,
            )

        if readiness.max_train_remaining_s + _MORALE_LAUNCH_MARGIN_S < march_seconds:
            return self._launch_man_attack(
                owner_base_id=owner_base_id,
                label=label,
                site=site,
                army_ids=army_ids,
                armies=armies,
                battle_cfg=battle_cfg,
                city_id=city_id,
                from_camp=from_camp,
                from_city=from_city,
                march_seconds=march_seconds,
                train_remaining_s=readiness.max_train_remaining_s,
            )

        until_launch_s = (readiness.max_train_remaining_s + _MORALE_LAUNCH_MARGIN_S) - march_seconds
        self._update_wait(max(2.0, min(until_launch_s + 1.0, 60.0)))
        if readiness.max_train_remaining_s <= 0:
            self.notify(
                f"⏳ [{label}] Chờ máy chủ hoàn tất luyện sĩ khí trước khi xuất quân tới "
                f"{site.title} (hành quân ~{format_duration_s(march_seconds)})."
            )
        else:
            self.notify(
                f"⏳ [{label}] Chờ luyện sĩ khí ({format_duration_s(readiness.max_train_remaining_s)}) "
                f"để còn ngắn hơn hành quân tới {site.title} ({format_duration_s(march_seconds)}, "
                f"biên {int(_MORALE_LAUNCH_MARGIN_S)}s)."
            )
        return "training_morale" if started_training else "waiting_morale"

    def _run_city_base(
        self,
        cfg: BinhManBaseConfig,
        battle_cfg: BattleTacticsConfig,
        active_man_runs: list[dict[str, Any]],
        peers: list[ManPeer],
        city_coords: dict[str, tuple[int, int, str]],
        now_ms: int,
    ) -> str:
        bid = cfg.base_id
        label = cfg.name or bid
        if cfg.max_runs > 0 and self.runs_completed.get(bid, 0) >= cfg.max_runs:
            return "max_runs_reached"

        # Chỉ chặn thành khi có trận Man xuất trực tiếp từ thành (không có fromCamp và không thuộc Gọi Man)
        if any(
            str(r.get("owner") or "") == bid
            and not (r.get("battle") or {}).get("fromCamp")
            and not r.get("report")
            and (r.get("battle") or {}).get("recalledAt") is None
            and not self.locks.is_locked_with_prefix(
                str(((r.get("battle") or {}).get("targetSite") or {}).get("id") or ""),
                "goiman:",
            )
            for r in active_man_runs
        ):
            self._update_wait(5.0)
            return "battle_active"

        if not cfg.army_ids:
            self.notify(f"⚠️ [{label}] Chưa chọn đội quân xuất kích Bình Man.")
            self._update_wait(25.0)
            return "no_army_selected"
        if not cfg.man_types:
            self.notify(f"⚠️ [{label}] Chưa chọn mục tiêu Bình Man.")
            self._update_wait(25.0)
            return "no_man_type_selected"

        effective_types, block_status = self._resolve_effective_man_types(cfg, label)
        if not effective_types:
            return block_status

        state = self.gateway.get_state(city_id=bid)
        now_ms = now_ms_from_state(state)
        city = state.get("city") or {}
        cx = int(city.get("x") or (city_coords.get(bid) or (0, 0, ""))[0])
        cy = int(city.get("y") or (city_coords.get(bid) or (0, 0, ""))[1])
        armies = ((state.get("services") or {}).get("military") or {}).get("armies") or []
        by_id = {str(a.get("id") or ""): a for a in armies if isinstance(a, dict)}

        selected = [by_id[aid] for aid in cfg.army_ids[:MAX_CAMPAIGN_ARMIES] if aid in by_id]
        if not selected:
            self.notify(f"⚠️ [{label}] Không tìm thấy các đội quân đã chọn trong thành.")
            self._update_wait(25.0)
            return "missing_armies"

        # Trọng thương: luôn tự chữa thường 24h miễn phí
        wounded_refs, wounded_army_ids = _find_wounded_refs(selected, state, is_garrison=False)
        if self._handle_wounded_armies(state, bid, label, wounded_refs, cfg.skip_wounded):
            return "waiting_wounded"
        if wounded_army_ids:
            selected = [a for a in selected if str(a.get("id") or "") not in wounded_army_ids]
            if not selected:
                self._update_wait(60.0)
                return "waiting_wounded"

        eff_army_ids = [str(a["id"]) for a in selected]
        prep_status = self._prepare_city_squads(bid, state, eff_army_ids, cfg, log_label=label, now_ms=now_ms)
        if prep_status is not None:
            return prep_status

        started_training = self._train_morale_in_city(bid, state, selected, cfg)
        if started_training:
            state = self.gateway.get_state(city_id=bid)
            now_ms = now_ms_from_state(state)
            city = state.get("city") or city
            cx = int(city.get("x") or (city_coords.get(bid) or (0, 0, ""))[0])
            cy = int(city.get("y") or (city_coords.get(bid) or (0, 0, ""))[1])
            armies = ((state.get("services") or {}).get("military") or {}).get("armies") or []
            by_id = {str(a.get("id") or ""): a for a in armies if isinstance(a, dict)}
            selected = [by_id[aid] for aid in eff_army_ids if aid in by_id]
            if not selected:
                self._update_wait(20.0)
                return "missing_armies"
            eff_army_ids = [str(a["id"]) for a in selected]

        jobs = list((((state.get("services") or {}).get("military")) or {}).get("jobs") or [])
        readiness = _evaluate_morale_readiness(
            selected,
            jobs,
            min_morale=cfg.min_morale,
            now_ms=now_ms,
            is_outpost=False,
        )
        site: Optional[ManSite] = None
        if not readiness.blocking_reasons:
            site = self.scanner.find_nearest(
                cx,
                cy,
                cfg.radius,
                effective_types,
                owner_base_id=bid,
                allow_reinforce=cfg.allow_reinforce,
                peers=peers,
                locks=self.locks,
            )

        return self._try_launch_with_morale_check(
            owner_base_id=bid,
            label=label,
            site=site,
            armies=selected,
            army_ids=eff_army_ids,
            readiness=readiness,
            battle_cfg=battle_cfg,
            city_id=bid,
            now_ms=now_ms,
            started_training=started_training,
            auto_train_morale=cfg.auto_train_morale,
        )

    def _run_outpost_base(
        self,
        cfg: BinhManBaseConfig,
        battle_cfg: BattleTacticsConfig,
        main_state: dict[str, Any],
        outposts: dict[str, dict[str, Any]],
        active_man_runs: list[dict[str, Any]],
        peers: list[ManPeer],
        now_ms: int,
    ) -> str:
        camp_id = cfg.base_id
        outpost = outposts.get(camp_id)
        if not outpost:
            self.notify(f"⚠️ [{cfg.name or camp_id}] Doanh trại không tồn tại trên máy chủ.")
            self._update_wait(30.0)
            return "outpost_missing"

        label = str(outpost.get("title") or cfg.name or camp_id)
        if cfg.max_runs > 0 and self.runs_completed.get(camp_id, 0) >= cfg.max_runs:
            return "max_runs_reached"

        if not outpost.get("ready"):
            self._update_wait(20.0)
            return "outpost_building"

        job = outpost.get("job")
        if isinstance(job, dict):
            due = job.get("due")
            if job.get("action") == "move":
                rem_s = max(3.0, (int(due) - now_ms) / 1000.0) if due else 15.0
                self._update_wait(min(rem_s + 1.0, 60.0))
                return "outpost_moving"

        from_city = str(cfg.from_city_id or "").strip()
        if not from_city:
            self.notify(f"⚠️ [{label}] Doanh trại chưa chọn Thành quản quân (`from_city_id`).")
            self._update_wait(25.0)
            return "missing_from_city"
        if not cfg.army_ids:
            self.notify(f"⚠️ [{label}] Chưa chọn đội quân xuất kích từ Doanh trại.")
            self._update_wait(25.0)
            return "no_army_selected"
        if not cfg.man_types:
            self.notify(f"⚠️ [{label}] Chưa chọn bộ tộc Man mục tiêu.")
            self._update_wait(25.0)
            return "no_man_type_selected"

        selected_ids = list(cfg.army_ids[:MAX_CAMPAIGN_ARMIES])
        all_garrisons = [
            g for g in (main_state.get("garrisons") or [])
            if isinstance(g, dict) and not g.get("solo") and str(g.get("city") or "") == from_city
        ]
        g_by_army = {str(g.get("army") or ""): g for g in all_garrisons}

        # Đang có đội chiến đấu tại trại?
        camp_rows = [g_by_army[aid] for aid in selected_ids if aid in g_by_army and g_by_army[aid].get("camp") == camp_id]
        if any(g.get("fighting") for g in camp_rows) or any(
            not r.get("report")
            and (r.get("battle") or {}).get("recalledAt") is None
            and str((r.get("battle") or {}).get("fromCamp") or "") == camp_id
            and not self.locks.is_locked_with_prefix(
                str(((r.get("battle") or {}).get("targetSite") or {}).get("id") or ""),
                "goiman:",
            )
            for r in active_man_runs
        ):
            self._update_wait(5.0)
            return "battle_active"

        # Đội đang hành quân điều động (đi ra trại hoặc về thành)?
        moving_dues = [
            int(g["due"])
            for aid in selected_ids
            if (g := g_by_army.get(aid)) is not None and g.get("due")
        ]
        if moving_dues:
            rem_s = max(2.0, (min(moving_dues) - now_ms) / 1000.0)
            self._update_wait(min(rem_s + 1.0, 60.0))
            return "waiting_dispatch"

        # Chặn rõ nếu đội đã chọn đang đóng ở một Doanh trại khác
        other_camp_ids = [
            aid for aid in selected_ids
            if (g := g_by_army.get(aid)) is not None and g.get("camp") and g.get("camp") != camp_id
        ]
        if other_camp_ids:
            self.notify(f"⚠️ [{label}] Có đội quân đang đóng tại doanh trại khác: {', '.join(other_camp_ids)}.")
            self._update_wait(20.0)
            return "squad_at_other_camp"

        effective_types, block_status = self._resolve_effective_man_types(cfg, label)
        if not effective_types:
            return block_status

        # Xác định các đội đang ở Thành quản quân (không có mặt trong garrisons của trại nào)
        fetched_city_state: Optional[dict[str, Any]] = None
        at_home_ids = [aid for aid in selected_ids if aid not in g_by_army]
        if at_home_ids:
            city_state = self.gateway.get_state(city_id=from_city)
            fetched_city_state = city_state
            city_armies = ((city_state.get("services") or {}).get("military") or {}).get("armies") or []
            c_by_id = {str(a.get("id") or ""): a for a in city_armies if isinstance(a, dict)}
            home_objs = [c_by_id[aid] for aid in at_home_ids if aid in c_by_id]
            wounded_refs, wounded_army_ids = _find_wounded_refs(home_objs, city_state, is_garrison=False)
            if self._handle_wounded_armies(city_state, from_city, label, wounded_refs, cfg.skip_wounded):
                return "waiting_wounded"
            if wounded_army_ids:
                at_home_ids = [aid for aid in at_home_ids if aid not in wounded_army_ids]
                selected_ids = [aid for aid in selected_ids if aid not in wounded_army_ids]

            if at_home_ids:
                city_now_ms = now_ms_from_state(city_state)
                prep_status = self._prepare_city_squads(
                    from_city,
                    city_state,
                    at_home_ids,
                    cfg,
                    log_label=f"{label}/Thành",
                    now_ms=city_now_ms,
                    allow_balance=len(at_home_ids) > 1,
                )
                if prep_status is not None:
                    return prep_status
                return self._dispatch_home_squads_to_camp(from_city, camp_id, at_home_ids, c_by_id, label)

        # Đến đây toàn bộ đội hợp lệ đã có mặt ở trại
        camp_rows = [g_by_army[aid] for aid in selected_ids if aid in g_by_army and g_by_army[aid].get("camp") == camp_id]
        if not camp_rows:
            self._update_wait(20.0)
            return "no_squad_at_camp"

        # Kiểm tra trọng thương tại trại -> chữa thường 24h miễn phí (đọc từ đúng state của thành sở hữu)
        main_cid = str((main_state.get("city") or {}).get("id") or "")
        if from_city == main_cid:
            owner_state = main_state
        elif fetched_city_state is not None:
            owner_state = fetched_city_state
        elif any(g.get("wounded") for g in camp_rows):
            owner_state = self.gateway.get_state(city_id=from_city)
        else:
            owner_state = main_state

        wounded_camp_refs, wounded_camp_ids = _find_wounded_refs(camp_rows, owner_state, is_garrison=True)
        if self._handle_wounded_armies(owner_state, from_city, label, wounded_camp_refs, cfg.skip_wounded):
            return "waiting_wounded"
        if wounded_camp_ids:
            camp_rows = [g for g in camp_rows if str(g.get("army") or "") not in wounded_camp_ids]
            selected_ids = [str(g.get("army") or "") for g in camp_rows]
            if not camp_rows:
                self._update_wait(60.0)
                return "waiting_wounded"

        # Kiểm tra Ngưỡng Quân An Toàn -> hồi về Thành quản quân để bù quân
        tech_map = ((main_state.get("services") or {}).get("technology")) or {}
        lead_tech = int(tech_map.get("leadership") or 0)
        encampment_tech = int((main_state.get("outposts") or {}).get("tech") or tech_map.get("encampment") or 0)
        drills = list(outpost.get("drills") or [])
        if self._retreat_under_strength_outpost_squads(camp_rows, drills, cfg, from_city, lead_tech, label):
            return "retreating_to_city"

        ox, oy = int(outpost.get("x") or 0), int(outpost.get("y") or 0)
        cached_site: Optional[ManSite] = None
        site_scanned = False

        # Q11: Ưu tiên dời Doanh trại áp sát trước khi bấm luyện sĩ khí mới tại chỗ cũ
        if cfg.auto_move_camp and not any(_has_active_outpost_drill(g, drills, from_city) for g in camp_rows):
            cached_site = self.scanner.find_nearest(
                ox,
                oy,
                cfg.radius,
                effective_types,
                owner_base_id=camp_id,
                allow_reinforce=cfg.allow_reinforce,
                peers=peers,
                locks=self.locks,
            )
            site_scanned = True
            if cached_site is not None and cached_site.distance > float(cfg.approach_distance) + 1e-6:
                return self._move_outpost_to_site(
                    outpost,
                    encampment_tech,
                    cached_site,
                    cfg.approach_distance,
                    from_city,
                )

        # Luyện sĩ khí tại Tướng phủ Doanh trại (`train-hall`, dùng Lương Kho trại)
        started_drill = self._train_morale_in_outpost(outpost, camp_rows, cfg, from_city, label)
        if started_drill:
            ref_state = self.gateway.get_state()
            now_ms = now_ms_from_state(ref_state)
            ref_outposts = _collect_outposts(ref_state)
            if camp_id in ref_outposts:
                outpost = ref_outposts[camp_id]
            ref_garrisons = {
                str(g.get("army") or ""): g
                for g in (ref_state.get("garrisons") or [])
                if isinstance(g, dict) and not g.get("solo") and str(g.get("city") or "") == from_city
            }
            camp_rows = [
                ref_garrisons[aid]
                for aid in selected_ids
                if aid in ref_garrisons and ref_garrisons[aid].get("camp") == camp_id
            ]
            if not camp_rows:
                self._update_wait(20.0)
                return "no_squad_at_camp"
            ox, oy = int(outpost.get("x") or ox), int(outpost.get("y") or oy)

        drills = list(outpost.get("drills") or [])
        readiness = _evaluate_morale_readiness(
            camp_rows,
            drills,
            min_morale=cfg.min_morale,
            now_ms=now_ms,
            is_outpost=True,
            from_city_id=from_city,
        )

        site: Optional[ManSite] = cached_site
        if not readiness.blocking_reasons and not site_scanned:
            site = self.scanner.find_nearest(
                ox,
                oy,
                cfg.radius,
                effective_types,
                owner_base_id=camp_id,
                allow_reinforce=cfg.allow_reinforce,
                peers=peers,
                locks=self.locks,
            )

        # Q4: Giữ ưu tiên dời trại áp sát nếu auto_move_camp bật và mục tiêu vẫn xa hơn approach_distance
        if (
            not readiness.blocking_reasons
            and cfg.auto_move_camp
            and site is not None
            and site.distance > float(cfg.approach_distance) + 1e-6
        ):
            if readiness.all_at_threshold:
                return self._move_outpost_to_site(
                    outpost,
                    encampment_tech,
                    site,
                    cfg.approach_distance,
                    from_city,
                )
            self._schedule_earliest_due_wait(readiness.earliest_due_ms, now_ms, 15.0)
            self.notify(f"⏳ [{label}] Chờ luyện sĩ khí xong trước khi dời trại áp sát {site.title}.")
            return "training_morale" if started_drill else "waiting_morale"

        launch_ids = [str(g.get("army") or "") for g in camp_rows if g.get("army")]
        return self._try_launch_with_morale_check(
            owner_base_id=camp_id,
            label=label,
            site=site,
            armies=camp_rows,
            army_ids=launch_ids,
            readiness=readiness,
            battle_cfg=battle_cfg,
            city_id=from_city,
            now_ms=now_ms,
            started_training=started_drill,
            auto_train_morale=cfg.auto_train_morale,
            from_camp=camp_id,
            from_city=from_city,
        )

    def run_step(self) -> str:
        self._next_wait_s = None
        self.locks.prune_expired()
        prof = self._current_profile()
        battle_cfg = self._current_battle_config()
        main_state = self.gateway.get_state()
        now_ms = now_ms_from_state(main_state)

        if prof.auto_claim_emblems:
            claim_ready_man_emblems(self.gateway, main_state, notify=self.notify)

        active_man_runs = self._handle_active_man_runs(main_state, battle_cfg, now_ms)
        enabled_bases = [cfg for cfg in prof.bases.values() if cfg.enabled]
        if not enabled_bases:
            self._update_wait(20.0)
            return "no_enabled_base" if not active_man_runs else "managing_active_battles"

        needs_festival = any(
            any(is_festival_man(t) for t in cfg.man_types)
            for cfg in enabled_bases
        )
        self.festival_tracker.begin_cycle(enabled=needs_festival)

        city_coords = _collect_city_coords(main_state)
        outposts = _collect_outposts(main_state)
        peers = self._build_peers(enabled_bases, city_coords, outposts)

        results: list[str] = []
        for cfg in enabled_bases:
            prev_ver = self.festival_tracker.consumed_version
            try:
                if cfg.base_kind == "outpost":
                    res = self._run_outpost_base(
                        cfg,
                        battle_cfg,
                        main_state,
                        outposts,
                        active_man_runs,
                        peers,
                        now_ms,
                    )
                else:
                    res = self._run_city_base(
                        cfg,
                        battle_cfg,
                        active_man_runs,
                        peers,
                        city_coords,
                        now_ms,
                    )
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"⚠️ [{cfg.name or cfg.base_id}] Lỗi API Bình Man: {exc}")
                res = "base_error"
                self._update_wait(15.0)
            results.append(res)
            if self.festival_tracker.consumed_version != prev_ver:
                peers = self._build_peers(enabled_bases, city_coords, outposts)

        if any(r == "launched" for r in results):
            return "launched"
        return results[0] if len(results) == 1 else "ok"
