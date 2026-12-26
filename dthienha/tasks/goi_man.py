"""Tác vụ tự động Gọi Man đa căn cứ (GoiManTask) cho D-Game: Thiên Hạ.

Khớp chính xác bundle `play.dgamethienha.xyz` (`app.js`, `man-rules.js`, `world-map.js`):
- Kiểm tra ô đích: `GET /api/map/man-camps/move?site={site_id}&x={x}&y={y}`
  → `{ quote: { allowed, available, reason, ... } }`.
- Kéo mục tiêu: `POST /api/map/man-camps/move` với `{ site, x, y, command: uuid4() }`
  → `{ site: moved }`.
- Đọc tồn kho 3 bậc Man tộc lệnh từ `state.services.bagStock`:
  `man-token:basic` (Lv.1–3), `man-token:medium` (Lv.4–5), `man-token:advanced` (Lv.6–7).
- Tuyệt đối không tự mua Man tộc lệnh bằng DCoin.
- Thứ tự chuẩn bị quân bắt buộc: San đều quân -> Bù lính -> Luyện sĩ khí.
- Chỉ tiêu hao Man tộc lệnh khi toàn bộ đội đã chọn sẵn sàng xuất kích ngay (rảnh, đủ quân,
  không trọng thương hoặc đã lọc theo `skip_wounded`, đạt Sĩ khí tối thiểu).
- Tài khoản Gọi hộ tái sử dụng phiên cookie đã đăng nhập sẵn cùng máy chủ; dừng cứng và
  tuyệt đối không fallback sang túi đồ tài khoản chính khi hết lệnh hoặc hết phiên.
"""

import logging
import math
import random
import threading
import time
from typing import Any, Callable, Iterable, Optional, Union

from ..battle import BattleTacticsConfig, OrderGuard, format_launch_order
from ..catalog import (
    GOI_MAN_AVOID_MIN_CITY_LEVEL,
    MAN_CATALOG,
    MAX_CAMPAIGN_ARMIES,
    MAX_GOI_MAN_QUOTE_CANDIDATES,
    WORLD_MAP_SIZE,
    calc_march_seconds,
    calc_march_speed,
    is_festival_man,
    man_token_for_camp,
    read_man_token_stock,
)
from ..gateway import DThienHaGateway, GatewayError, SessionExpiredError
from ..military import army_counts_by_kind
from ..profile import BinhManProfile, GoiManBaseConfig, GoiManProfile
from .base import format_duration_s, now_ms_from_state
from .binh_man import (
    FestivalQuotaTracker,
    ManMapScanner,
    ManPeer,
    ManSite,
    PullableSiteStats,
    TargetLockRegistry,
    TrackedManRun,
    _ManTaskBase,
    _collect_city_coords,
    _collect_outposts,
    _evaluate_morale_readiness,
    _find_wounded_refs,
    _resolve_selected_armies_for_scan,
    _resolve_target_troops_for_threshold,
    build_man_launch_option,
    claim_ready_man_emblems,
    normalize_friendly_logins,
    summarize_festival_status,
)

logger = logging.getLogger("dthienha.tasks.goi_man")

_GOI_MAN_LOCK_PREFIX = "goiman:"
_REJECTED_TYPE_TTL_S = 300.0
_UNAVAILABLE_TOKEN_MSG_KEYS = ("không có", "hết", "không đủ", "thiếu lệnh", "cần 1")
_CAMP_REJECT_MSG_KEYS = ("giao chiến", "không thể dịch chuyển", "không tồn tại", "sự kiện", "quân hội", "không hỗ trợ")


def _lock_owner(base_id: str) -> str:
    return f"{_GOI_MAN_LOCK_PREFIX}{str(base_id or '').strip()}"


class DestTileRotator:
    """Quản lý luân phiên ngẫu nhiên không lặp theo chu kỳ cho ô đích khi kéo Man về sát Căn cứ."""

    def __init__(self, rng: Optional[random.Random] = None):
        self._rng = rng if rng is not None else random.Random()
        self._lock = threading.Lock()
        self._used_by_key: dict[tuple[str, int, int], set[tuple[int, int]]] = {}
        self._last_by_key: dict[tuple[str, int, int], tuple[int, int]] = {}

    @staticmethod
    def _make_key(base_id: str, origin: tuple[int, int]) -> tuple[str, int, int]:
        return (str(base_id or ""), int(origin[0]), int(origin[1]))

    @staticmethod
    def _chebyshev_ring(tile: tuple[int, int], origin: tuple[int, int]) -> int:
        return max(abs(tile[0] - origin[0]), abs(tile[1] - origin[1]))

    @classmethod
    def build_near_candidates(
        cls,
        origin: tuple[int, int],
        near_radius: int,
        occupied_coords: Optional[set[tuple[int, int]]] = None,
    ) -> list[tuple[int, int]]:
        """Liệt kê ô trong bán kính `1..near_radius` (Chebyshev), bỏ ô ngoài biên và ô đã chiếm."""
        ox, oy = int(origin[0]), int(origin[1])
        max_r = max(1, int(near_radius))
        occupied = occupied_coords or set()
        tiles: list[tuple[int, int]] = []
        for ring in range(1, max_r + 1):
            for dy in range(-ring, ring + 1):
                for dx in range(-ring, ring + 1):
                    if max(abs(dx), abs(dy)) != ring:
                        continue
                    nx, ny = ox + dx, oy + dy
                    if not (0 <= nx < WORLD_MAP_SIZE and 0 <= ny < WORLD_MAP_SIZE):
                        continue
                    if (nx, ny) in occupied:
                        continue
                    tiles.append((nx, ny))
        return tiles

    @classmethod
    def split_rings(
        cls,
        origin: tuple[int, int],
        tiles: list[tuple[int, int]],
    ) -> tuple[list[tuple[int, int]], list[tuple[int, int]], list[tuple[int, int]]]:
        ring1: list[tuple[int, int]] = []
        ring2: list[tuple[int, int]] = []
        outer: list[tuple[int, int]] = []
        seen: set[tuple[int, int]] = set()
        for raw_tile in tiles:
            tile = (int(raw_tile[0]), int(raw_tile[1]))
            if tile in seen:
                continue
            seen.add(tile)
            ring = cls._chebyshev_ring(tile, origin)
            if ring <= 0:
                continue
            if ring == 1:
                ring1.append(tile)
            elif ring == 2:
                ring2.append(tile)
            else:
                outer.append(tile)
        return ring1, ring2, outer

    @classmethod
    def primary_pool(
        cls,
        origin: tuple[int, int],
        tiles: list[tuple[int, int]],
    ) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
        ring1, ring2, outer = cls.split_rings(origin, tiles)
        if len(ring1) >= 2:
            return ring1, ring2 + outer
        if len(ring1) + len(ring2) >= 2:
            return ring1 + ring2, outer
        return ring1 + ring2 + outer, []

    def _shuffle(self, items: list[tuple[int, int]]) -> list[tuple[int, int]]:
        out = list(items)
        self._rng.shuffle(out)
        return out

    def _order_group(
        self,
        group: list[tuple[int, int]],
        used: set[tuple[int, int]],
        last_tile: Optional[tuple[int, int]],
    ) -> list[tuple[int, int]]:
        if len(group) <= 1:
            return list(group)
        fresh = [t for t in group if t not in used]
        if fresh:
            ordered_fresh = self._shuffle(fresh)
            if last_tile is not None and len(ordered_fresh) > 1 and ordered_fresh[0] == last_tile:
                ordered_fresh.append(ordered_fresh.pop(0))
            already_used = [t for t in group if t in used]
            ordered_used = self._shuffle([t for t in already_used if t != last_tile])
            if last_tile is not None and last_tile in already_used:
                ordered_used.append(last_tile)
            return ordered_fresh + ordered_used
        non_last = self._shuffle([t for t in group if t != last_tile])
        if last_tile is not None and last_tile in group:
            return non_last + [last_tile]
        return non_last

    def order_candidates(
        self,
        base_id: str,
        origin: tuple[int, int],
        tiles: list[tuple[int, int]],
    ) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
        primary, fallback = self.primary_pool(origin, tiles)
        key = self._make_key(base_id, origin)
        with self._lock:
            used = set(self._used_by_key.get(key, ()))
            last_tile = self._last_by_key.get(key)

        ordered_primary = self._order_group(primary, used, last_tile)
        ordered_fallback: list[tuple[int, int]] = []
        if fallback:
            by_ring: dict[int, list[tuple[int, int]]] = {}
            for tile in fallback:
                r = self._chebyshev_ring(tile, origin)
                by_ring.setdefault(r, []).append(tile)
            for r in sorted(by_ring):
                ordered_fallback.extend(self._order_group(by_ring[r], used, last_tile))
        return ordered_primary + ordered_fallback, primary

    def mark_used(
        self,
        base_id: str,
        origin: tuple[int, int],
        tile: tuple[int, int],
        cycle_pool: Optional[list[tuple[int, int]]] = None,
    ) -> None:
        key = self._make_key(base_id, origin)
        chosen = (int(tile[0]), int(tile[1]))
        with self._lock:
            used = self._used_by_key.setdefault(key, set())
            if chosen in used or (cycle_pool and set(cycle_pool).issubset(used)):
                used.clear()
            used.add(chosen)
            self._last_by_key[key] = chosen

    def note_recent(self, base_id: str, origin: tuple[int, int], tile: tuple[int, int]) -> None:
        key = self._make_key(base_id, origin)
        chosen = (int(tile[0]), int(tile[1]))
        with self._lock:
            used = self._used_by_key.setdefault(key, set())
            used.add(chosen)
            self._last_by_key[key] = chosen


def scan_goi_man_sites_for_base(
    gateway: DThienHaGateway,
    base_id: str,
    base_kind: str,
    from_city_id: str,
    near_radius: int,
    man_types: list[str],
    *,
    scanner: Optional[ManMapScanner] = None,
    state: Optional[dict[str, Any]] = None,
    army_ids: Optional[list[str]] = None,
    caller_gateway: Optional[DThienHaGateway] = None,
    caller_label: str = "",
) -> dict[str, Any]:
    """Quét thử mục tiêu sẵn có trong `near_radius`, đếm nguồn toàn bản đồ & đọc tồn kho Man tộc lệnh."""
    cur_state = state if isinstance(state, dict) else gateway.get_state()
    city_coords = _collect_city_coords(cur_state)
    outposts = _collect_outposts(cur_state)
    if base_kind == "outpost":
        op = outposts.get(base_id)
        if not op:
            raise ValueError(f"Không tìm thấy Doanh trại '{base_id}'.")
        ox, oy = int(op.get("x") or 0), int(op.get("y") or 0)
    else:
        c = city_coords.get(base_id)
        if not c:
            raise ValueError(f"Không tìm thấy Thành trì '{base_id}'.")
        ox, oy = c[0], c[1]

    map_scanner = scanner if scanner is not None else ManMapScanner(gateway)
    selected_types = [t for t in (man_types or []) if t in MAN_CATALOG]
    eff_near_r = max(1, int(near_radius))
    sites = map_scanner.scan_nearby(
        ox,
        oy,
        eff_near_r,
        selected_types,
        allow_reinforce=False,
        limit=30,
        force_refresh=True,
    )
    map_counts = map_scanner.count_patrols_by_type(selected_types, force_refresh=False)

    scan_cfg = GoiManBaseConfig(
        base_id=base_id,
        base_kind=base_kind,
        from_city_id=from_city_id,
        near_radius=eff_near_r,
        man_types=selected_types,
        army_ids=list(army_ids or []),
    )
    sel_armies = _resolve_selected_armies_for_scan(gateway, cur_state, scan_cfg)
    march_speed: Optional[float] = calc_march_speed(sel_armies) if sel_armies else None
    for s in sites:
        s.march_seconds = calc_march_seconds(s.distance, march_speed) if march_speed is not None else None

    festival = summarize_festival_status(gateway) if any(is_festival_man(t) for t in selected_types) else None

    token_stock = read_man_token_stock(cur_state)
    caller_token_stock: Optional[dict[str, int]] = None
    if caller_gateway is not None:
        caller_state = caller_gateway.get_state()
        caller_token_stock = read_man_token_stock(caller_state)

    return {
        "origin": {"x": ox, "y": oy},
        "near_radius": eff_near_r,
        "sites": [s.to_dict() for s in sites],
        "map_counts": map_counts,
        "token_stock": token_stock,
        "caller_token_stock": caller_token_stock,
        "caller_label": caller_label,
        "festival": festival,
    }


class GoiManTask(_ManTaskBase):
    """Tác vụ điều phối Gọi Man đa căn cứ (Thành trì + Doanh trại) không chặn luồng."""

    def __init__(
        self,
        gateway: DThienHaGateway,
        profile_or_getter: Union[GoiManProfile, Callable[[], GoiManProfile]],
        battle_config_or_getter: Union[BattleTacticsConfig, Callable[[], BattleTacticsConfig]],
        *,
        binh_man_profile_getter: Optional[Callable[[], BinhManProfile]] = None,
        caller_resolver: Optional[Callable[[str], tuple[Optional[DThienHaGateway], str, str]]] = None,
        friendly_logins_getter: Optional[Callable[[], Iterable[str]]] = None,
        order_guard: Optional[OrderGuard] = None,
        locks: Optional[TargetLockRegistry] = None,
        scanner: Optional[ManMapScanner] = None,
        festival_tracker: Optional[FestivalQuotaTracker] = None,
        dest_rotator: Optional[DestTileRotator] = None,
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
        self._binh_man_src = binh_man_profile_getter
        self._caller_resolver = caller_resolver
        self._friendly_logins_getter = friendly_logins_getter
        self.dest_rotator = dest_rotator if dest_rotator is not None else DestTileRotator()

        self._token_blocked_logged: dict[str, str] = {}
        self._avoid_blocked_logged: dict[str, str] = {}
        self._caller_alert_logged: str = ""
        self._rejected_types_until: dict[str, float] = {}
        self._rr_cursor: dict[str, int] = {}

    def _collect_friendly_logins(self, main_state: dict[str, Any]) -> frozenset[str]:
        candidates: list[str] = []
        user = main_state.get("user") if isinstance(main_state, dict) else None
        if isinstance(user, dict) and user.get("login"):
            candidates.append(str(user["login"]))
        if self._friendly_logins_getter is not None:
            candidates.extend(self._friendly_logins_getter() or ())
        return normalize_friendly_logins(candidates)

    def _current_profile(self) -> GoiManProfile:
        return self._profile_src() if callable(self._profile_src) else self._profile_src

    def _current_battle_config(self) -> BattleTacticsConfig:
        return self._battle_src() if callable(self._battle_src) else self._battle_src

    def _current_binh_man_profile(self) -> Optional[BinhManProfile]:
        return self._binh_man_src() if callable(self._binh_man_src) else None

    def reset(self) -> None:
        self._reset_common()
        self._token_blocked_logged.clear()
        self._avoid_blocked_logged.clear()
        self._caller_alert_logged = ""
        self._rejected_types_until.clear()
        self._rr_cursor.clear()
        self.locks.clear_where(lambda owner: owner.startswith(_GOI_MAN_LOCK_PREFIX))

    def _handle_active_man_runs(
        self,
        main_state: dict[str, Any],
        battle_cfg: BattleTacticsConfig,
        now_ms: int,
    ) -> list[dict[str, Any]]:
        def _adopt(cmd: str, camp_id: str, site_id: str, run: dict[str, Any]) -> Optional[TrackedManRun]:
            if cmd in self._active_runs_by_cmd:
                return self._active_runs_by_cmd[cmd]
            # Chỉ quản lý/ghi nhận các trận do Gọi Man khởi phát (đang giữ khóa tiền tố goiman:)
            if not cmd or not site_id or not self.locks.is_locked_with_prefix(site_id, _GOI_MAN_LOCK_PREFIX):
                return None
            battle_obj = run.get("battle") or {}
            from_camp = str(battle_obj.get("fromCamp") or "")
            base_id = from_camp or str(run.get("owner") or "")
            return TrackedManRun(base_id=base_id, site_id=site_id, camp=camp_id)

        return self._handle_active_man_runs_common(
            main_state,
            battle_cfg,
            now_ms,
            task_label="Gọi Man",
            lock_owner_fn=_lock_owner,
            adopt_run_fn=_adopt,
        )

    def _build_binh_man_peers(
        self,
        city_coords: dict[str, tuple[int, int, str]],
        outposts: dict[str, dict[str, Any]],
    ) -> list[ManPeer]:
        bm_prof = self._current_binh_man_profile()
        if bm_prof is None:
            return []
        peers: list[ManPeer] = []
        for bcfg in bm_prof.bases.values():
            if not bcfg.enabled or not bcfg.man_types or not bcfg.army_ids:
                continue
            if bcfg.base_kind == "outpost":
                if not bcfg.from_city_id:
                    continue
                op = outposts.get(bcfg.base_id)
                if not op or not op.get("ready"):
                    continue
                px, py = int(op.get("x") or 0), int(op.get("y") or 0)
            else:
                c = city_coords.get(bcfg.base_id)
                if not c:
                    continue
                px, py = c[0], c[1]
            peers.append(ManPeer(bcfg.base_id, px, py, float(bcfg.radius), frozenset(bcfg.man_types)))
        return peers

    def _resolve_caller(
        self,
        prof: GoiManProfile,
        main_state: dict[str, Any],
    ) -> tuple[Optional[DThienHaGateway], bool, str, dict[str, int], str]:
        """Trả `(caller_gw, is_helper, caller_label, token_stock, error_status)`.

        Khi bật Tài khoản Gọi hộ, tuyệt đối không fallback sang tài khoản chính.
        """
        if not prof.caller_enabled:
            self._caller_alert_logged = ""
            return self.gateway, False, "", read_man_token_stock(main_state), ""

        key = str(prof.caller_account_key or "").strip()
        if not key:
            if self._caller_alert_logged != "missing_key":
                self._caller_alert_logged = "missing_key"
                self.notify("❌ Đã bật Tài khoản Gọi hộ nhưng chưa chọn tài khoản.")
            self._update_wait(30.0)
            return None, True, "", {}, "caller_missing_key"

        if self._caller_resolver is None:
            if self._caller_alert_logged != "no_resolver":
                self._caller_alert_logged = "no_resolver"
                self.notify("❌ Không có bộ tra cứu phiên cho Tài khoản Gọi hộ.")
            self._update_wait(30.0)
            return None, True, key, {}, "caller_unavailable"

        caller_gw, caller_label, err = self._caller_resolver(key)
        if caller_gw is None or err:
            reason_key = f"unavailable:{key}:{err}"
            if self._caller_alert_logged != reason_key:
                self._caller_alert_logged = reason_key
                self.notify(f"❌ Tài khoản Gọi hộ '{caller_label or key}' không khả dụng: {err or 'chưa đăng nhập'}.")
            self._update_wait(30.0)
            return None, True, caller_label or key, {}, "caller_unavailable"

        try:
            caller_state = caller_gw.get_state()
        except SessionExpiredError:
            reason_key = f"expired:{caller_label}"
            if self._caller_alert_logged != reason_key:
                self._caller_alert_logged = reason_key
                self.notify(
                    f"❌ Phiên của Tài khoản Gọi hộ '{caller_label}' đã hết hạn! "
                    "Dừng Gọi Man (không fallback về tài khoản chính)."
                )
            self._update_wait(60.0)
            return None, True, caller_label, {}, "caller_session_expired"
        except GatewayError as exc:
            self.notify(f"⚠️ Không đọc được túi đồ Tài khoản Gọi hộ '{caller_label}': {exc}")
            self._update_wait(20.0)
            return None, True, caller_label, {}, "caller_error"

        self._caller_alert_logged = ""
        return caller_gw, True, caller_label, read_man_token_stock(caller_state), ""

    def _launch_man_attack(
        self,
        *,
        owner_base_id: str,
        label: str,
        site: ManSite,
        army_ids: list[str],
        armies: list[dict[str, Any]],
        battle_cfg: BattleTacticsConfig,
        city_id: str,
        from_camp: str = "",
        from_city: str = "",
        march_seconds: Optional[int] = None,
    ) -> str:
        lock_owner = _lock_owner(owner_base_id)
        if not self.locks.claim(site.site_id, lock_owner):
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
            resp = self.gateway.district_action(
                "launch-campaign",
                target=site.camp,
                option=option_json,
                city_id=city_id,
            )
            if self.festival_tracker.consume(site.camp):
                self.festival_tracker.invalidate()
            cmd_id = str((resp or {}).get("command") or "")
            if cmd_id:
                self._active_runs_by_cmd[cmd_id] = TrackedManRun(
                    base_id=owner_base_id,
                    site_id=site.site_id,
                    camp=site.camp,
                )
            prefix = "Xuất quân từ Doanh trại" if from_camp else "Xuất quân"
            extra = f", hành quân ~{format_duration_s(march_seconds)}" if march_seconds is not None else ""
            order_txt = format_launch_order(armies, army_ids)
            if order_txt:
                extra += f", thứ tự: {order_txt}"
            self.notify(
                f"🚀 [{label}] {prefix} đánh {site.title} ({site.x}, {site.y}, cách {site.distance:.1f} ô, {len(army_ids)} đội{extra})."
            )
            self._update_wait(4.0)
            return "launched"
        except SessionExpiredError:
            self.locks.release(site.site_id, lock_owner)
            raise
        except GatewayError as exc:
            self.locks.release(site.site_id, lock_owner)
            self.scanner.invalidate()
            if is_festival_man(site.camp):
                self.festival_tracker.invalidate()
            self.notify(f"⚠️ [{label}] Không thể xuất quân đánh {site.title}: {exc}")
            self._update_wait(20.0)
            return "launch_failed"

    @staticmethod
    def _is_out_of_token_reason(reason: str) -> bool:
        low = str(reason or "").lower()
        return any(k in low for k in _UNAVAILABLE_TOKEN_MSG_KEYS)

    @staticmethod
    def _is_camp_reject_reason(reason: str) -> bool:
        low = str(reason or "").lower()
        return any(k in low for k in _CAMP_REJECT_MSG_KEYS)

    def _pull_and_launch(
        self,
        *,
        cfg: GoiManBaseConfig,
        prof: GoiManProfile,
        main_state: dict[str, Any],
        label: str,
        origin_x: int,
        origin_y: int,
        effective_types: list[str],
        armies: list[dict[str, Any]],
        army_ids: list[str],
        battle_cfg: BattleTacticsConfig,
        city_id: str,
        binh_man_peers: list[ManPeer],
        from_camp: str = "",
        from_city: str = "",
    ) -> str:
        base_id = cfg.base_id
        lock_owner = _lock_owner(base_id)

        caller_gw, is_helper, caller_label, token_stock, caller_err = self._resolve_caller(prof, main_state)
        if caller_err or caller_gw is None:
            return caller_err or "caller_unavailable"

        # Xác định loại còn lệnh theo vòng xoay round-robin
        now_mono = time.monotonic()
        total_types = len(effective_types)
        start_idx = self._rr_cursor.get(base_id, 0) % total_types
        exhausted_tiers: set[str] = set()
        last_status = "no_target"
        occupied_coords: Optional[set[tuple[int, int]]] = None
        caller_city_id = None if is_helper else (city_id or None)
        avoid_radius = max(0, int(prof.avoid_other_city_radius))
        friendly_logins = self._collect_friendly_logins(main_state) if avoid_radius > 0 else frozenset()
        skipped_near_other_total = 0

        for offset in range(total_types):
            idx = (start_idx + offset) % total_types
            camp_id = effective_types[idx]
            rej_until = self._rejected_types_until.get(camp_id, 0.0)
            if rej_until > now_mono:
                last_status = "camp_move_rejected"
                continue
            token_spec = man_token_for_camp(camp_id)
            if not token_spec:
                continue
            tier = str(token_spec["tier"])
            if tier in exhausted_tiers or token_stock.get(tier, 0) <= 0:
                continue

            pull_stats = PullableSiteStats()
            source = self.scanner.find_pullable_site(
                origin_x,
                origin_y,
                camp_id,
                owner_base_id=lock_owner,
                exclude_peers=binh_man_peers,
                locks=self.locks,
                avoid_other_radius=avoid_radius,
                friendly_logins=friendly_logins,
                min_city_level=GOI_MAN_AVOID_MIN_CITY_LEVEL,
                stats=pull_stats,
            )
            if source is None:
                skipped_near_other_total += pull_stats.skipped_near_other
                if pull_stats.skipped_near_other > 0:
                    last_status = "skipped_near_other_city"
                elif last_status != "skipped_near_other_city":
                    last_status = "no_target"
                continue

            if not self.locks.claim(source.site_id, lock_owner):
                continue

            try:
                if occupied_coords is None:
                    occupied_coords = self.scanner.get_occupied_coords()
                near_tiles = self.dest_rotator.build_near_candidates(
                    (origin_x, origin_y),
                    cfg.near_radius,
                    occupied_coords,
                )
                ordered_tiles, primary_pool = self.dest_rotator.order_candidates(
                    base_id,
                    (origin_x, origin_y),
                    near_tiles,
                )
                if not ordered_tiles:
                    self.locks.release(source.site_id, lock_owner)
                    self.notify(f"⚠️ [{label}] Không tìm được ô đất trống nào trong bán kính {cfg.near_radius} ô.")
                    self._update_wait(30.0)
                    return "no_empty_tile"

                chosen_tile: Optional[tuple[int, int]] = None
                camp_rejected = False
                tier_exhausted = False
                last_reason = ""
                for tx, ty in ordered_tiles[:MAX_GOI_MAN_QUOTE_CANDIDATES]:
                    try:
                        q_resp = caller_gw.quote_man_camp_move(
                            source.site_id,
                            tx,
                            ty,
                            city_id=caller_city_id,
                        )
                    except SessionExpiredError:
                        self.locks.release(source.site_id, lock_owner)
                        if is_helper:
                            self.notify(
                                f"❌ Phiên của Tài khoản Gọi hộ '{caller_label}' hết hạn khi kiểm tra vị trí! "
                                "Dừng Gọi Man (không fallback)."
                            )
                            self._update_wait(60.0)
                            return "caller_session_expired"
                        raise
                    except GatewayError as exc:
                        last_reason = str(exc)
                        if self._is_camp_reject_reason(last_reason):
                            camp_rejected = True
                            break
                        if self._is_out_of_token_reason(last_reason):
                            tier_exhausted = True
                            break
                        continue

                    quote = q_resp.get("quote") if isinstance(q_resp.get("quote"), dict) else q_resp
                    raw_avail = quote.get("available")
                    if raw_avail is not None:
                        try:
                            avail = max(0, int(raw_avail))
                        except (TypeError, ValueError):
                            avail = token_stock.get(tier, 0)
                        token_stock[tier] = avail
                        if avail <= 0:
                            tier_exhausted = True
                            last_reason = f"Hết {token_spec['label']}"
                            break

                    if quote.get("allowed"):
                        chosen_tile = (int(quote.get("x", tx)), int(quote.get("y", ty)))
                        break

                    last_reason = str(quote.get("reason") or "")
                    if self._is_out_of_token_reason(last_reason):
                        tier_exhausted = True
                        break
                    if self._is_camp_reject_reason(last_reason):
                        camp_rejected = True
                        break

                if tier_exhausted:
                    exhausted_tiers.add(tier)
                    self.locks.release(source.site_id, lock_owner)
                    prefix = f"[{caller_label}] " if is_helper else ""
                    self.notify(f"⚠️ [{label}] {prefix}Hết {token_spec['label']}, chuyển sang loại khác nếu có.")
                    last_status = "caller_out_of_tokens" if is_helper else "out_of_tokens"
                    continue

                if camp_rejected:
                    self._rejected_types_until[camp_id] = time.monotonic() + _REJECTED_TYPE_TTL_S
                    self.locks.release(source.site_id, lock_owner)
                    self.notify(f"⚠️ [{label}] Máy chủ từ chối kéo {source.title} ({last_reason}), bỏ qua loại này.")
                    last_status = "camp_move_rejected"
                    continue

                if chosen_tile is None:
                    self.locks.release(source.site_id, lock_owner)
                    self.notify(f"⚠️ [{label}] Không tìm được ô hợp lệ quanh thành cho {source.title} ({last_reason}).")
                    self._update_wait(20.0)
                    return "no_empty_tile"

                tx, ty = chosen_tile
                try:
                    move_resp = caller_gw.move_man_camp(
                        source.site_id,
                        tx,
                        ty,
                        city_id=caller_city_id,
                    )
                except SessionExpiredError:
                    self.locks.release(source.site_id, lock_owner)
                    if is_helper:
                        self.notify(
                            f"❌ Phiên của Tài khoản Gọi hộ '{caller_label}' hết hạn khi kéo {source.title}! "
                            "Dừng Gọi Man (không fallback)."
                        )
                        self._update_wait(60.0)
                        return "caller_session_expired"
                    raise
                except GatewayError as exc:
                    self.locks.release(source.site_id, lock_owner)
                    err_txt = str(exc)
                    prefix = f"[{caller_label}] " if is_helper else ""
                    self.notify(f"⚠️ [{label}] {prefix}Kéo {source.title} thất bại: {err_txt}")
                    if self._is_out_of_token_reason(err_txt):
                        exhausted_tiers.add(tier)
                        last_status = "caller_out_of_tokens" if is_helper else "out_of_tokens"
                        continue
                    last_status = "move_failed"
                    continue
            except BaseException:
                self.locks.release(source.site_id, lock_owner)
                raise

            # Kéo thành công!
            moved = move_resp.get("site") if isinstance(move_resp.get("site"), dict) else {}
            moved_id = str(moved.get("id") or source.site_id)
            moved_x = int(moved.get("x", tx))
            moved_y = int(moved.get("y", ty))
            moved_camp = str(moved.get("camp") or source.camp)
            moved_level = int(moved.get("level") or source.level)
            moved_title = str(moved.get("title") or source.title)
            moved_dist = math.hypot(moved_x - origin_x, moved_y - origin_y)

            if moved_id != source.site_id:
                self.locks.claim(moved_id, lock_owner)
                self.locks.release(source.site_id, lock_owner)
            self.dest_rotator.mark_used(base_id, (origin_x, origin_y), (moved_x, moved_y), cycle_pool=primary_pool)
            self.scanner.invalidate()
            self._rr_cursor[base_id] = (idx + 1) % total_types
            self._token_blocked_logged.pop(base_id, None)
            self._avoid_blocked_logged.pop(base_id, None)

            moved_site = ManSite(
                site_id=moved_id,
                camp=moved_camp,
                level=moved_level,
                title=moved_title,
                x=moved_x,
                y=moved_y,
                fighting=False,
                distance=moved_dist,
            )
            prefix = f"[{caller_label}] " if is_helper else ""
            self.notify(
                f"📣 [{label}] {prefix}Đã kéo {moved_title} ({source.x}, {source.y}) → ({moved_x}, {moved_y}) "
                f"bằng 1 {token_spec['short_label']}."
            )
            march_s = calc_march_seconds(moved_dist, calc_march_speed(armies))
            launch_res = self._launch_man_attack(
                owner_base_id=base_id,
                label=label,
                site=moved_site,
                army_ids=army_ids,
                armies=armies,
                battle_cfg=battle_cfg,
                city_id=city_id,
                from_camp=from_camp,
                from_city=from_city,
                march_seconds=march_s,
            )
            return "called_and_launched" if launch_res == "launched" else launch_res

        remaining_has_token = any(
            (spec := man_token_for_camp(t)) is not None
            and str(spec["tier"]) not in exhausted_tiers
            and token_stock.get(str(spec["tier"]), 0) > 0
            for t in effective_types
        )
        if not remaining_has_token:
            status_code = "caller_out_of_tokens" if is_helper else "out_of_tokens"
            log_key = f"{status_code}:{caller_label}:{','.join(sorted(effective_types))}"
            if self._token_blocked_logged.get(base_id) != log_key:
                self._token_blocked_logged[base_id] = log_key
                who = f"Tài khoản Gọi hộ '{caller_label}'" if is_helper else "Túi đồ"
                self.notify(f"⏸️ [{label}] {who} đã hết Man tộc lệnh cho toàn bộ loại mục tiêu đang chọn — tạm chờ.")
            self._update_wait(60.0)
            return status_code

        if skipped_near_other_total > 0:
            avoid_key = f"{avoid_radius}:{skipped_near_other_total}:{','.join(sorted(effective_types))}"
            if self._avoid_blocked_logged.get(base_id) != avoid_key:
                self._avoid_blocked_logged[base_id] = avoid_key
                self.notify(
                    f"⏸️ [{label}] Đã bỏ qua {skipped_near_other_total} mục tiêu nằm sát "
                    f"Thành Lv.{GOI_MAN_AVOID_MIN_CITY_LEVEL}+ hoặc Doanh trại người chơi khác "
                    f"(bán kính né {avoid_radius} ô) — không còn bãi sạch để kéo, tạm chờ."
                )
            self._update_wait(20.0)
            if last_status in ("no_target", "skipped_near_other_city", "out_of_tokens", "caller_out_of_tokens"):
                return "skipped_near_other_city"

        self._update_wait(20.0)
        return last_status

    def _run_city_base(
        self,
        cfg: GoiManBaseConfig,
        prof: GoiManProfile,
        battle_cfg: BattleTacticsConfig,
        main_state: dict[str, Any],
        active_man_runs: list[dict[str, Any]],
        binh_man_peers: list[ManPeer],
        city_coords: dict[str, tuple[int, int, str]],
        now_ms: int,
    ) -> str:
        bid = cfg.base_id
        label = cfg.name or (city_coords.get(bid) or (0, 0, bid))[2]
        if cfg.max_runs > 0 and self.runs_completed.get(bid, 0) >= cfg.max_runs:
            return "max_runs_reached"
        if not cfg.army_ids:
            self.notify(f"⚠️ [{label}] Chưa chọn đội quân xuất kích.")
            self._update_wait(25.0)
            return "no_army_selected"
        if not cfg.man_types:
            self.notify(f"⚠️ [{label}] Chưa chọn loại mục tiêu Gọi Man.")
            self._update_wait(25.0)
            return "no_man_type_selected"

        if any(
            not r.get("report")
            and (r.get("battle") or {}).get("recalledAt") is None
            and str(r.get("owner") or "") == bid
            and not (r.get("battle") or {}).get("fromCamp")
            and str(r.get("command") or "") in self._active_runs_by_cmd
            for r in active_man_runs
        ):
            self._update_wait(5.0)
            return "battle_active"

        effective_types, block_status = self._resolve_effective_man_types(cfg, label)
        if not effective_types:
            return block_status

        main_cid = str((main_state.get("city") or {}).get("id") or "")
        state = main_state if bid == main_cid else self.gateway.get_state(city_id=bid)
        now_ms = now_ms_from_state(state)
        city = state.get("city") or {}
        cx = int(city.get("x") or (city_coords.get(bid) or (0, 0, ""))[0])
        cy = int(city.get("y") or (city_coords.get(bid) or (0, 0, ""))[1])
        armies = ((state.get("services") or {}).get("military") or {}).get("armies") or []
        by_id = {str(a.get("id") or ""): a for a in armies if isinstance(a, dict)}
        selected = [by_id[aid] for aid in cfg.army_ids[:MAX_CAMPAIGN_ARMIES] if aid in by_id]
        if not selected:
            self.notify(f"⚠️ [{label}] Không tìm thấy đội quân đã chọn.")
            self._update_wait(25.0)
            return "missing_armies"

        # Trọng thương: luôn tự chữa thường 24h miễn phí
        wounded_refs, wounded_army_ids = _find_wounded_refs(selected, state, is_garrison=False)
        if self._handle_wounded_armies(state, bid, label, wounded_refs, cfg.skip_wounded, action_label="gọi/xuất quân"):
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
        # Cổng sẵn sàng nghiêm ngặt trước khi tiêu hao Man tộc lệnh
        if readiness.blocking_reasons or not readiness.all_at_threshold:
            if started_training:
                self._update_wait(5.0)
                return "training_morale"
            if readiness.earliest_due_ms is not None:
                rem_s = max(2.0, (readiness.earliest_due_ms - now_ms) / 1000.0)
                self._update_wait(min(rem_s + 1.0, 60.0))
            else:
                self._update_wait(15.0 if readiness.has_low_morale else 20.0)
            reasons_txt = ", ".join(readiness.blocking_reasons) or f"chưa đạt sĩ khí >= {cfg.min_morale}"
            self.notify(f"⏳ [{label}] Chưa sẵn sàng xuất kích ({reasons_txt}) — không tiêu hao Man tộc lệnh.")
            return "waiting_morale" if readiness.has_low_morale else "waiting_ready"

        # Cổng ngưỡng quân an toàn tại Thành trước khi tiêu hao Man tộc lệnh
        if cfg.army_threshold > 0:
            tech_map = ((state.get("services") or {}).get("technology")) or {}
            lead_tech = int(tech_map.get("leadership") or 0)
            under_strength: list[str] = []
            for a in selected:
                cur_units = int(a.get("units") or sum(army_counts_by_kind(a).values()))
                target_total = _resolve_target_troops_for_threshold(a, cfg, lead_tech)
                if target_total > 0 and (cur_units * 100.0 / target_total) < cfg.army_threshold:
                    under_strength.append(f"{a.get('officerTitle') or a.get('id')} ({cur_units}/{target_total})")
            if under_strength:
                self.notify(
                    f"⏳ [{label}] Quân số dưới ngưỡng {cfg.army_threshold}% ({', '.join(under_strength)}) — không tiêu hao Man tộc lệnh."
                )
                self._update_wait(20.0)
                return "waiting_troops"

        # Ưu tiên đánh mục tiêu sẵn có chưa giao chiến trong near_radius (không tốn lệnh)
        lock_owner = _lock_owner(bid)
        near_site = self.scanner.find_nearest(
            cx,
            cy,
            cfg.near_radius,
            effective_types,
            owner_base_id=lock_owner,
            allow_reinforce=False,
            locks=self.locks,
        )
        if near_site is not None:
            march_s = calc_march_seconds(near_site.distance, calc_march_speed(selected))
            res = self._launch_man_attack(
                owner_base_id=bid,
                label=label,
                site=near_site,
                army_ids=eff_army_ids,
                armies=selected,
                battle_cfg=battle_cfg,
                city_id=bid,
                march_seconds=march_s,
            )
            if res == "launched":
                self.dest_rotator.note_recent(bid, (cx, cy), (near_site.x, near_site.y))
            return res

        return self._pull_and_launch(
            cfg=cfg,
            prof=prof,
            main_state=state,
            label=label,
            origin_x=cx,
            origin_y=cy,
            effective_types=effective_types,
            armies=selected,
            army_ids=eff_army_ids,
            battle_cfg=battle_cfg,
            city_id=bid,
            binh_man_peers=binh_man_peers,
        )

    def _run_outpost_base(
        self,
        cfg: GoiManBaseConfig,
        prof: GoiManProfile,
        battle_cfg: BattleTacticsConfig,
        main_state: dict[str, Any],
        outposts: dict[str, dict[str, Any]],
        active_man_runs: list[dict[str, Any]],
        binh_man_peers: list[ManPeer],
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
        if isinstance(job, dict) and job.get("action") == "move":
            due = job.get("due")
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
            self.notify(f"⚠️ [{label}] Chưa chọn loại mục tiêu Gọi Man.")
            self._update_wait(25.0)
            return "no_man_type_selected"

        selected_ids = list(cfg.army_ids[:MAX_CAMPAIGN_ARMIES])
        all_garrisons = [
            g for g in (main_state.get("garrisons") or [])
            if isinstance(g, dict) and not g.get("solo") and str(g.get("city") or "") == from_city
        ]
        g_by_army = {str(g.get("army") or ""): g for g in all_garrisons}

        camp_rows = [g_by_army[aid] for aid in selected_ids if aid in g_by_army and g_by_army[aid].get("camp") == camp_id]
        if any(g.get("fighting") for g in camp_rows) or any(
            not r.get("report")
            and (r.get("battle") or {}).get("recalledAt") is None
            and str((r.get("battle") or {}).get("fromCamp") or "") == camp_id
            and str(r.get("command") or "") in self._active_runs_by_cmd
            for r in active_man_runs
        ):
            self._update_wait(5.0)
            return "battle_active"

        moving_dues = [
            int(g["due"])
            for aid in selected_ids
            if (g := g_by_army.get(aid)) is not None and g.get("due")
        ]
        if moving_dues:
            rem_s = max(2.0, (min(moving_dues) - now_ms) / 1000.0)
            self._update_wait(min(rem_s + 1.0, 60.0))
            return "waiting_dispatch"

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

        fetched_city_state: Optional[dict[str, Any]] = None
        at_home_ids = [aid for aid in selected_ids if aid not in g_by_army]
        if at_home_ids:
            city_state = self.gateway.get_state(city_id=from_city)
            fetched_city_state = city_state
            city_armies = ((city_state.get("services") or {}).get("military") or {}).get("armies") or []
            c_by_id = {str(a.get("id") or ""): a for a in city_armies if isinstance(a, dict)}
            home_objs = [c_by_id[aid] for aid in at_home_ids if aid in c_by_id]
            wounded_refs, wounded_army_ids = _find_wounded_refs(home_objs, city_state, is_garrison=False)
            if self._handle_wounded_armies(city_state, from_city, label, wounded_refs, cfg.skip_wounded, action_label="gọi/xuất quân"):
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

        camp_rows = [g_by_army[aid] for aid in selected_ids if aid in g_by_army and g_by_army[aid].get("camp") == camp_id]
        if not camp_rows:
            self._update_wait(20.0)
            return "no_squad_at_camp"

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
        if self._handle_wounded_armies(owner_state, from_city, label, wounded_camp_refs, cfg.skip_wounded, action_label="gọi/xuất quân"):
            return "waiting_wounded"
        if wounded_camp_ids:
            camp_rows = [g for g in camp_rows if str(g.get("army") or "") not in wounded_camp_ids]
            selected_ids = [str(g.get("army") or "") for g in camp_rows]
            if not camp_rows:
                self._update_wait(60.0)
                return "waiting_wounded"

        tech_map = ((main_state.get("services") or {}).get("technology")) or {}
        lead_tech = int(tech_map.get("leadership") or 0)
        drills = list(outpost.get("drills") or [])
        if self._retreat_under_strength_outpost_squads(camp_rows, drills, cfg, from_city, lead_tech, label):
            return "retreating_to_city"

        ox, oy = int(outpost.get("x") or 0), int(outpost.get("y") or 0)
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
        # Cổng sẵn sàng nghiêm ngặt trước khi tiêu hao Man tộc lệnh
        if readiness.blocking_reasons or not readiness.all_at_threshold:
            if started_drill:
                self._update_wait(5.0)
                return "training_morale"
            if readiness.earliest_due_ms is not None:
                rem_s = max(2.0, (readiness.earliest_due_ms - now_ms) / 1000.0)
                self._update_wait(min(rem_s + 1.0, 60.0))
            else:
                self._update_wait(15.0 if readiness.has_low_morale else 20.0)
            reasons_txt = ", ".join(readiness.blocking_reasons) or f"chưa đạt sĩ khí >= {cfg.min_morale}"
            self.notify(f"⏳ [{label}] Chưa sẵn sàng xuất kích ({reasons_txt}) — không tiêu hao Man tộc lệnh.")
            return "waiting_morale" if readiness.has_low_morale else "waiting_ready"

        # Chốt ngưỡng quân an toàn tại Doanh trại (tránh tốn lệnh khi đội dưới ngưỡng đang có drill mà sĩ khí đã đạt)
        if cfg.army_threshold > 0:
            under_strength: list[str] = []
            for g in camp_rows:
                cur_units = int(g.get("units") or sum(army_counts_by_kind(g).values()))
                target_total = _resolve_target_troops_for_threshold(g, cfg, lead_tech)
                if target_total > 0 and (cur_units * 100.0 / target_total) < cfg.army_threshold:
                    under_strength.append(f"{g.get('commander') or g.get('army')} ({cur_units}/{target_total})")
            if under_strength:
                self.notify(
                    f"⏳ [{label}] Quân số tại trại dưới ngưỡng {cfg.army_threshold}% ({', '.join(under_strength)}) — không tiêu hao Man tộc lệnh."
                )
                self._update_wait(20.0)
                return "waiting_troops"

        lock_owner = _lock_owner(camp_id)
        launch_ids = [str(g.get("army") or "") for g in camp_rows if g.get("army")]
        near_site = self.scanner.find_nearest(
            ox,
            oy,
            cfg.near_radius,
            effective_types,
            owner_base_id=lock_owner,
            allow_reinforce=False,
            locks=self.locks,
        )
        if near_site is not None:
            march_s = calc_march_seconds(near_site.distance, calc_march_speed(camp_rows))
            res = self._launch_man_attack(
                owner_base_id=camp_id,
                label=label,
                site=near_site,
                army_ids=launch_ids,
                armies=camp_rows,
                battle_cfg=battle_cfg,
                city_id=from_city,
                from_camp=camp_id,
                from_city=from_city,
                march_seconds=march_s,
            )
            if res == "launched":
                self.dest_rotator.note_recent(camp_id, (ox, oy), (near_site.x, near_site.y))
            return res

        return self._pull_and_launch(
            cfg=cfg,
            prof=prof,
            main_state=owner_state,
            label=label,
            origin_x=ox,
            origin_y=oy,
            effective_types=effective_types,
            armies=camp_rows,
            army_ids=launch_ids,
            battle_cfg=battle_cfg,
            city_id=from_city,
            binh_man_peers=binh_man_peers,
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
        binh_man_peers = self._build_binh_man_peers(city_coords, outposts)

        results: list[str] = []
        for cfg in enabled_bases:
            try:
                if cfg.base_kind == "outpost":
                    res = self._run_outpost_base(
                        cfg,
                        prof,
                        battle_cfg,
                        main_state,
                        outposts,
                        active_man_runs,
                        binh_man_peers,
                        now_ms,
                    )
                else:
                    res = self._run_city_base(
                        cfg,
                        prof,
                        battle_cfg,
                        main_state,
                        active_man_runs,
                        binh_man_peers,
                        city_coords,
                        now_ms,
                    )
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"⚠️ [{cfg.name or cfg.base_id}] Lỗi API Gọi Man: {exc}")
                res = "base_error"
                self._update_wait(15.0)
            results.append(res)

        if any(r in ("launched", "called_and_launched") for r in results):
            return "called_and_launched" if any(r == "called_and_launched" for r in results) else "launched"
        return results[0] if len(results) == 1 else "ok"
