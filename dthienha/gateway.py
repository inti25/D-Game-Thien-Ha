"""Gateway client giao tiếp với `/api/*` của play.dgamethienha.xyz.

Hỗ trợ đồng bộ Delta v2 (`X-DTH-Sync: v2:...`) đúng theo hàm `u3` / `Aw` trong bundle JS.
"""

import copy
import json
import logging
import re
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import quote
import uuid

from .auth import USER_AGENT, sync_response_cookies
from .catalog import DEFAULT_BASE_URL

logger = logging.getLogger("dthienha.gateway")

_HEX32_RE = re.compile(r"^[a-f0-9]{32}$")
_V2_TAGS_RE = re.compile(r"^v2:[a-f0-9]{320}$")


class GatewayError(Exception):
    """Lỗi gọi API `/api/*`."""

    def __init__(self, message: str, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


class SessionExpiredError(GatewayError):
    """Phiên đăng nhập hết hạn hoặc bị thay thế bởi thiết bị khác (`SESSION_REPLACED`)."""


class _DeltaV2Error(Exception):
    """Lỗi nội bộ khi giải nén Delta v2 -> yêu cầu resync `v2:start`."""


def reconstruct_delta_v2(
    resp: dict[str, Any],
    prior: Optional[dict[str, Any]],
) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    """Áp dụng phản hồi `delta == 2` theo đúng logic hàm `Aw(t, n)` trong `play-ANGR2TOV.js`."""
    if not resp.get("delta"):
        return resp, None
    if resp.get("delta") != 2:
        raise _DeltaV2Error(f"Phiên bản delta không được hỗ trợ: {resp.get('delta')}")

    account = resp.get("account")
    site = resp.get("site")
    changes = resp.get("changes") or {}

    prior_valid = (
        prior is not None
        and prior.get("account") == account
        and prior.get("site") == site
        and isinstance(prior.get("tags"), str)
        and bool(_V2_TAGS_RE.match(prior["tags"]))
        and isinstance(prior.get("parts"), list)
        and len(prior["parts"]) == 10
    )

    new_hashes: list[str] = []
    new_parts_json: list[str] = []
    decoded: list[Any] = []

    for idx in range(10):
        key = str(idx) if str(idx) in changes else (idx if idx in changes else None)
        if key is not None:
            entry = changes[key]
            if not isinstance(entry, (list, tuple)) or len(entry) != 2:
                raise _DeltaV2Error(f"Sai cấu trúc changes[{idx}]")
            h, obj = entry
            if not isinstance(h, str) or not _HEX32_RE.match(h):
                raise _DeltaV2Error(f"Sai hash tại changes[{idx}]")
            new_hashes.append(h)
            new_parts_json.append(json.dumps(obj, ensure_ascii=False))
            decoded.append(copy.deepcopy(obj))
        else:
            if not prior_valid:
                raise _DeltaV2Error(f"Thiếu dữ liệu gốc cho part {idx}")
            tags: str = prior["tags"]  # type: ignore[index]
            parts: list[str] = prior["parts"]  # type: ignore[index]
            new_hashes.append(tags[3 + 32 * idx : 35 + 32 * idx])
            raw_part = parts[idx]
            new_parts_json.append(raw_part)
            decoded.append(json.loads(raw_part))

    o, s, c, l, u, d, h, p, g, m = decoded
    if (o.get("user") or {}).get("id") != account or s.get("id") != site:
        raise _DeltaV2Error("Lệch account hoặc site khi đồng bộ delta v2")

    clock = resp.get("clock")
    as_of = resp.get("asOf")
    if clock is None or as_of is None:
        raise _DeltaV2Error("Thiếu clock hoặc asOf trong delta v2")

    world_obj = copy.deepcopy(m.get("world") or {})
    world_obj.setdefault("clock", {})["now"] = clock
    city_obj = {**s, **(m.get("now") or {}), **(resp.get("now") or {})}
    lord_obj = copy.deepcopy(g or {})
    if isinstance(lord_obj.get("stipend"), dict):
        lord_obj["stipend"]["asOf"] = as_of

    services_obj = {**(c or {}), "military": l, "missions": u, **(d or {})}
    state = {
        **o,
        "world": world_obj,
        "city": city_obj,
        "collection": h,
        "officers": p,
        "lord": lord_obj,
        "services": services_obj,
    }
    new_base = {
        "parts": new_parts_json,
        "tags": "v2:" + "".join(new_hashes),
        "site": site,
        "account": account,
    }
    return state, new_base


class DThienHaGateway:
    """HTTP Client cho toàn bộ `/api/*` của D-Game: Thiên Hạ."""

    def __init__(
        self,
        session: Any,
        account_id: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        wallet: str = "45",
        timeout: float = 25.0,
        sleep_fn: Callable[[float], None] = time.sleep,
        max_retries: int = 2,
        on_cookies_updated: Optional[Callable[[], None]] = None,
        on_session_expired: Optional[Callable[[SessionExpiredError], bool]] = None,
        is_session_expired: Optional[Callable[[], bool]] = None,
    ):
        self.session = session
        self.account_id = str(account_id)
        self.base_url = base_url.rstrip("/")
        self.wallet = str(wallet)
        self.timeout = float(timeout)
        self._sleep = sleep_fn
        self.max_retries = max(1, int(max_retries))
        self._on_cookies_updated = on_cookies_updated
        self._on_session_expired = on_session_expired
        self._is_session_expired = is_session_expired
        self._coin: int = 0
        self._default_city_id: Optional[str] = None
        self._sync_cache: dict[str, dict[str, Any]] = {}
        self._sync_lock = threading.Lock()

        headers_attr = getattr(self.session, "headers", None)
        if headers_attr is not None and hasattr(headers_attr, "update"):
            try:
                headers_attr.update({"User-Agent": USER_AGENT})
            except Exception:
                pass

    def set_session_hooks(
        self,
        *,
        on_cookies_updated: Optional[Callable[[], None]] = None,
        on_session_expired: Optional[Callable[[SessionExpiredError], bool]] = None,
        is_session_expired: Optional[Callable[[], bool]] = None,
    ) -> None:
        if on_cookies_updated is not None:
            self._on_cookies_updated = on_cookies_updated
        if on_session_expired is not None:
            self._on_session_expired = on_session_expired
        if is_session_expired is not None:
            self._is_session_expired = is_session_expired

    def set_account(self, account_id: str) -> None:
        with self._sync_lock:
            self.account_id = str(account_id)
            self._sync_cache.clear()
            self._default_city_id = None

    def clear_sync_cache(self) -> None:
        with self._sync_lock:
            self._sync_cache.clear()

    def _build_headers(
        self,
        *,
        city_id: Optional[str] = None,
        has_body: bool = False,
        sync_tag: Optional[str] = None,
    ) -> dict[str, str]:
        headers = {
            "User-Agent": USER_AGENT,
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/",
            "X-DTH-Wallet": self.wallet,
            "X-DTH-Coin": str(self._coin),
            "X-DTH-Account": self.account_id,
        }
        if has_body:
            headers["Content-Type"] = "application/json"
        if city_id:
            headers["X-DTH-City"] = str(city_id)
        if sync_tag:
            headers["X-DTH-Sync"] = sync_tag
        return headers

    def _request(
        self,
        path: str,
        payload: Optional[dict[str, Any]] = None,
        *,
        city_id: Optional[str] = None,
        sync_tag: Optional[str] = None,
        retry: bool = True,
        _recovered: bool = False,
    ) -> dict[str, Any]:
        if self._is_session_expired is not None:
            expired = False
            try:
                expired = bool(self._is_session_expired())
            except Exception:
                expired = False
            if expired:
                raise SessionExpiredError(
                    "Phiên đăng nhập đã hết hạn.",
                    status=401,
                    code="SESSION_EXPIRED",
                )
        url = f"{self.base_url}/api/{path.lstrip('/')}"
        method = "POST" if payload is not None else "GET"
        headers = self._build_headers(
            city_id=city_id,
            has_body=payload is not None,
            sync_tag=sync_tag,
        )

        attempts = self.max_retries if (retry and method == "GET") else 1
        last_err: Optional[Exception] = None

        for attempt in range(1, attempts + 1):
            try:
                if method == "POST":
                    resp = self.session.post(url, json=payload, headers=headers, timeout=self.timeout)
                else:
                    resp = self.session.get(url, headers=headers, timeout=self.timeout)
            except Exception as exc:
                last_err = exc
                if attempt < attempts:
                    self._sleep(0.5 * attempt)
                    continue
                raise GatewayError(f"Mất kết nối máy chủ ({path}): {exc}", status=0) from exc

            sync_response_cookies(self.session, resp, base_url=self.base_url)
            if self._on_cookies_updated is not None:
                try:
                    self._on_cookies_updated()
                except Exception:
                    pass

            try:
                data = resp.json()
            except ValueError:
                data = None

            if data is None:
                if attempt < attempts and resp.status_code >= 500:
                    self._sleep(0.5 * attempt)
                    continue
                raise GatewayError(
                    f"Máy chủ chưa trả về JSON hợp lệ cho {path} (HTTP {resp.status_code}).",
                    status=resp.status_code,
                )

            if resp.status_code == 401 or (
                path == "state" and resp.status_code == 403 and not city_id
            ):
                code = str(data.get("code") or "")
                msg = str(data.get("error") or "Phiên đăng nhập đã hết hạn hoặc bị thay thế.")
                exc = SessionExpiredError(msg, status=resp.status_code, code=code)
                if not _recovered and self._on_session_expired is not None:
                    recovered = False
                    try:
                        recovered = bool(self._on_session_expired(exc))
                    except Exception:
                        recovered = False
                    if recovered:
                        next_sync_tag = None
                        if sync_tag:
                            self.clear_sync_cache()
                            next_sync_tag = "v2:start"
                        return self._request(
                            path,
                            payload=payload,
                            city_id=city_id,
                            sync_tag=next_sync_tag,
                            retry=retry,
                            _recovered=True,
                        )
                raise exc

            if resp.status_code >= 400:
                if attempt < attempts and resp.status_code >= 500:
                    self._sleep(0.5 * attempt)
                    continue
                raise GatewayError(
                    str(data.get("error") or f"Lỗi API {path} (HTTP {resp.status_code})."),
                    status=resp.status_code,
                    code=str(data.get("code") or ""),
                )

            if not isinstance(data, dict):
                raise GatewayError(f"Phản hồi {path} không phải object JSON.", status=resp.status_code)
            return data

        raise GatewayError(f"Không thể gọi {path}: {last_err}", status=0)

    def _update_cached_coin(self, state: dict[str, Any]) -> None:
        lord = state.get("lord")
        if isinstance(lord, dict):
            funds = lord.get("funds")
            raw_coin = funds.get("coin") if isinstance(funds, dict) else None
            if raw_coin is None:
                raw_coin = lord.get("coin")
            if raw_coin is not None:
                try:
                    self._coin = int(raw_coin)
                except (TypeError, ValueError):
                    pass

    def get_state(
        self,
        city_id: Optional[str] = None,
        *,
        full_sync: bool = False,
        _is_retry: bool = False,
    ) -> dict[str, Any]:
        """Lấy trạng thái thành (`GET /api/state`), tự động tái tạo nếu server trả Delta v2."""
        cache_key = city_id or self._default_city_id or "__default__"
        with self._sync_lock:
            prior = None if full_sync else self._sync_cache.get(cache_key)
        sync_tag = prior["tags"] if prior and isinstance(prior.get("tags"), str) else "v2:start"

        resp = self._request("state", city_id=city_id, sync_tag=sync_tag)
        if resp.get("delta"):
            try:
                state, new_base = reconstruct_delta_v2(resp, prior)
            except _DeltaV2Error as exc:
                logger.warning(f"Lỗi giải nén delta v2 ({exc}), thực hiện full resync...")
                with self._sync_lock:
                    self._sync_cache.pop(cache_key, None)
                if not _is_retry:
                    return self.get_state(city_id=city_id, full_sync=True, _is_retry=True)
                raise GatewayError(f"Không đồng bộ được dữ liệu thành: {exc}") from exc
        else:
            state, new_base = resp, None

        self._update_cached_coin(state)
        resolved_city = (state.get("city") or {}).get("id")
        if not city_id and resolved_city:
            self._default_city_id = str(resolved_city)
        final_key = str(city_id or resolved_city or cache_key)
        with self._sync_lock:
            if new_base is not None:
                self._sync_cache[final_key] = new_base
                if cache_key == "__default__" and final_key != "__default__":
                    self._sync_cache[cache_key] = new_base
            else:
                self._sync_cache.pop(final_key, None)
        return state

    @staticmethod
    def list_cities(state: dict[str, Any]) -> list[dict[str, Any]]:
        """Trả danh sách tất cả thành (chính + phụ) từ payload `state`."""
        colonies = state.get("colonies")
        if isinstance(colonies, dict):
            cities: list[dict[str, Any]] = []
            main_city = colonies.get("main")
            if isinstance(main_city, dict) and main_city.get("id"):
                cities.append({**main_city, "main": True})
            for sub in colonies.get("cities") or []:
                if isinstance(sub, dict) and sub.get("id"):
                    cities.append({**sub, "main": False})
            if cities:
                return cities
        city = state.get("city")
        if isinstance(city, dict) and city.get("id"):
            return [city]
        return []

    def construction(
        self,
        action: str,
        building_type: str,
        copy_num: int,
        *,
        city_id: Optional[str] = None,
        order: Optional[str] = None,
        origin: Optional[int] = None,
        instance: Optional[str] = None,
        version: Optional[int] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Gọi `POST /api/city/construction` cho cả công trình chính (`copy < 101`) và lô phụ (`copy >= 101`)."""
        body: dict[str, Any] = {
            "command": command or str(uuid.uuid4()),
            "action": action,
            "type": building_type,
            "copy": int(copy_num),
        }
        if order is not None:
            body["order"] = order
        if origin is not None:
            body["origin"] = int(origin)
        if int(copy_num) >= 101:
            if not city_id or instance is None or version is None:
                raise ValueError("Công trình ô đất phụ (copy >= 101) cần city_id, instance và version.")
            body["cityId"] = str(city_id)
            body["instance"] = instance
            body["version"] = version
        return self._request("city/construction", payload=body, city_id=city_id)

    def district_action(
        self,
        action: str,
        target: str = "",
        option: str = "",
        *,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Gọi `POST /api/city/district` (research, speed-build, build-pass, civic-aid, train-army, launch-campaign...)."""
        body: dict[str, Any] = {
            "command": command or str(uuid.uuid4()),
            "action": action,
            "target": str(target),
            "option": str(option),
        }
        return self._request("city/district", payload=body, city_id=city_id)

    def get_campaign_battle(
        self,
        run_id: str,
        *,
        owner_city_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Đọc trạng thái trận đánh Thảo phạt hiện tại (`GET /api/missions/campaign?scope=city&id=...`)."""
        encoded = quote(str(run_id), safe="")
        return self._request(f"missions/campaign?scope=city&id={encoded}", city_id=owner_city_id)

    def send_campaign_order(
        self,
        run_id: str,
        round_num: int,
        formation: str,
        tactic: str,
        *,
        army_id: Optional[str] = None,
        target: str = "",
        plan: str = "",
        retreat_below: int = 0,
        retreat_all: bool = False,
        battle_version: int = 3,
        owner_city_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Gửi lệnh điều quân trong hiệp đấu Thảo phạt (`POST /api/missions/campaign/order`)."""
        payload: dict[str, Any] = {
            "id": str(run_id),
            "round": int(round_num),
            "formation": formation,
            "tactic": "retreat" if retreat_all else tactic,
        }
        if battle_version >= 2:
            if army_id is not None:
                payload["army"] = str(army_id)
            payload["target"] = "" if retreat_all else str(target)
        if battle_version >= 3:
            payload["plan"] = "" if retreat_all else str(plan)
            payload["retreatBelow"] = int(retreat_below)
            payload["retreatAll"] = bool(retreat_all)
            payload["confirm"] = True
        return self._request("missions/campaign/order", payload=payload, city_id=owner_city_id)

    def recall_campaign(self, march_id: str, *, kind: str = "campaign") -> dict[str, Any]:
        """Rút quân đang hành quân (`POST /api/missions/campaign/recall`)."""
        return self._request(
            "missions/campaign/recall",
            payload={"id": str(march_id), "kind": kind},
        )

    def get_arena(self, *, history: str = "podium", city_id: Optional[str] = None) -> dict[str, Any]:
        """Đọc trạng thái giải đấu Lôi Đài (`GET /api/arena?history=podium`)."""
        path = f"arena?history={quote(history, safe='')}" if history else "arena"
        return self._request(path, city_id=city_id)

    def arena_action(
        self,
        action: str,
        *,
        start: int,
        payload: Optional[dict[str, Any]] = None,
        revision: Optional[int] = None,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Gửi thao tác Lôi Đài (`POST /api/arena?history=podium`: join | save | withdraw | order)."""
        body: dict[str, Any] = {
            **(payload or {}),
            "action": str(action),
            "command": command or str(uuid.uuid4()),
            "start": int(start),
        }
        if revision is not None and action not in ("join", "order"):
            body["revision"] = int(revision)
        return self._request("arena?history=podium", payload=body, city_id=city_id)

    def claim_stipend(self, day: int, *, command: Optional[str] = None) -> dict[str, Any]:
        """Nhận Bổng lộc hằng ngày của Thành chủ (`POST /api/lord/stipend`)."""
        return self._request(
            "lord/stipend",
            payload={
                "command": command or str(uuid.uuid4()),
                "day": int(day),
            },
        )

    def pulse_gifts(self, visit_id: str, *, closing: bool = False) -> dict[str, Any]:
        """Gửi nhịp tích lũy thời gian Quà Online (`POST /api/gifts/pulse`)."""
        payload: dict[str, Any] = {"visit": str(visit_id)}
        if closing:
            payload["closing"] = True
        return self._request("gifts/pulse", payload=payload)

    def claim_gift(
        self,
        kind: str,
        step: int,
        day: int,
        *,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Nhận một mốc Quà tặng (`POST /api/gifts/claim`)."""
        return self._request(
            "gifts/claim",
            payload={
                "command": command or str(uuid.uuid4()),
                "kind": str(kind),
                "step": int(step),
                "day": int(day),
            },
        )

    def get_map_overview(self, *, city_id: Optional[str] = None) -> dict[str, Any]:
        """Đọc tổng quan Sơn Hà Đồ (`GET /api/map/settlements/overview`: `settlements` & `patrols`)."""
        return self._request("map/settlements/overview", city_id=city_id)

    def get_festival(self, *, city_id: Optional[str] = None) -> dict[str, Any]:
        """Đọc trạng thái sự kiện & hạn mức lượt Quân hội (`GET /api/festival`)."""
        return self._request("festival", city_id=city_id)

    def festival_action(
        self,
        action: str,
        *,
        revision: int,
        day: int,
        item_id: str = "",
        confirm: bool = False,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Gửi thao tác sự kiện Vạn Đăng Khai Xuân (`POST /api/festival`: roll, chest, buy...)."""
        body: dict[str, Any] = {
            "action": str(action),
            "id": str(item_id or ""),
            "confirm": bool(confirm),
            "command": command or str(uuid.uuid4()),
            "revision": int(revision),
            "day": int(day),
        }
        return self._request(
            "festival",
            payload=body,
            city_id=city_id or self._default_city_id,
        )

    def get_map_sector(self, cx: int, cy: int, *, city_id: Optional[str] = None) -> dict[str, Any]:
        """Đọc chi tiết 1 ô sector 32×32 trên Sơn Hà Đồ (`GET /api/map/settlements/{cx}/{cy}`)."""
        return self._request(f"map/settlements/{int(cx)}/{int(cy)}", city_id=city_id)

    def quote_man_camp_move(
        self,
        site_id: str,
        x: int,
        y: int,
        *,
        city_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Kiểm tra tính hợp lệ ô đích khi kéo Trại Man bằng Man tộc lệnh (`GET /api/map/man-camps/move`)."""
        encoded = quote(str(site_id), safe="")
        return self._request(f"map/man-camps/move?site={encoded}&x={int(x)}&y={int(y)}", city_id=city_id)

    def move_man_camp(
        self,
        site_id: str,
        x: int,
        y: int,
        *,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Thực thi kéo Trại Man bằng Man tộc lệnh (`POST /api/map/man-camps/move`)."""
        body: dict[str, Any] = {
            "site": str(site_id),
            "x": int(x),
            "y": int(y),
            "command": command or str(uuid.uuid4()),
        }
        return self._request("map/man-camps/move", payload=body, city_id=city_id)

    def quote_outpost_move(
        self,
        camp_id: str,
        x: int,
        y: int,
        *,
        city_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Kiểm tra tính hợp lệ ô đích khi dời Doanh trại (`GET /api/outposts/quote`)."""
        encoded = quote(str(camp_id), safe="")
        return self._request(f"outposts/quote?id={encoded}&x={int(x)}&y={int(y)}", city_id=city_id)

    def outpost_order(
        self,
        action: str,
        camp_id: str,
        *,
        payload: Optional[dict[str, Any]] = None,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Gửi lệnh thao tác Doanh trại (`POST /api/outposts/order`: move, train-hall, cancel-hall-training...)."""
        body: dict[str, Any] = {
            **(payload or {}),
            "command": command or str(uuid.uuid4()),
            "action": str(action),
            "id": str(camp_id),
        }
        return self._request("outposts/order", payload=body, city_id=city_id)

    def dispatch_outpost_army(
        self,
        city_id: str,
        army_id: str,
        destination: Optional[str] = None,
        *,
        owner_city_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Điều động Đội quân giữa Thành trì và Doanh trại (`POST /api/outposts/dispatch`)."""
        dest = str(destination).strip() if destination else None
        body: dict[str, Any] = {
            "city": str(city_id),
            "army": str(army_id),
            "destination": dest if dest else None,
        }
        return self._request("outposts/dispatch", payload=body, city_id=owner_city_id or city_id)

    def claim_mission(
        self,
        mission_id: str,
        *,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Nhận thưởng nhiệm vụ hoặc đổi Phù hiệu Man tộc (`POST /api/missions/claim`)."""
        return self._request(
            "missions/claim",
            payload={
                "command": command or str(uuid.uuid4()),
                "id": str(mission_id),
            },
            city_id=city_id,
        )

    def heal_officer(
        self,
        officer_id: str,
        *,
        mode: str = "normal",
        city_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Chữa trị Võ tướng trọng thương (`officer-heal`: mặc định `normal` 24h miễn phí)."""
        return self.district_action(
            "officer-heal",
            target=str(officer_id),
            option=str(mode),
            city_id=city_id,
        )

    def tutorial_welcome(
        self,
        action: str = "finish",
        *,
        city_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Đóng hoặc hoàn tất hướng dẫn nhập thành (`POST /api/missions/welcome`)."""
        return self._request(
            "missions/welcome",
            payload={"action": str(action)},
            city_id=city_id,
        )

    def tutorial_action(
        self,
        mission_id: str,
        action: str,
        *,
        answer: Optional[str] = None,
        target: Any = None,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Thực thi thao tác **Hành trình Tân thủ** (`POST /api/missions/tutorial`)."""
        body: dict[str, Any] = {
            "id": str(mission_id),
            "action": str(action),
            "command": command or str(uuid.uuid4()),
        }
        if answer is not None:
            body["answer"] = str(answer)
        if target is not None:
            body["target"] = target
        return self._request("missions/tutorial", payload=body, city_id=city_id)

    def get_mail(
        self,
        folder: str = "inbox",
        *,
        kind: str = "",
        before: Optional[int] = None,
    ) -> dict[str, Any]:
        """Đọc danh sách thư (`GET /api/mail?folder=...`)."""
        path = f"mail?folder={quote(str(folder), safe='')}"
        if kind:
            path += f"&kind={quote(str(kind), safe='')}"
        if before is not None:
            path += f"&before={int(before)}"
        return self._request(path)

    def claim_mail(self, mail_id: int) -> dict[str, Any]:
        """Nhận quà một bức thư (`POST /api/mail/claim`)."""
        return self._request("mail/claim", payload={"id": int(mail_id)})

    def use_inventory(
        self,
        item: str,
        *,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Sử dụng vật phẩm trong Túi đồ (`POST /api/inventory/use`)."""
        body: dict[str, Any] = {
            "item": str(item),
            "command": command or str(uuid.uuid4()),
        }
        if city_id:
            body["cityId"] = str(city_id)
        return self._request("inventory/use", payload=body, city_id=city_id)

    def get_mine_info(
        self,
        node_id: int,
        *,
        city_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Kiểm tra mật độ đoàn khai thác tại mỏ (`GET /api/map/mines/{node_id}`)."""
        return self._request(f"map/mines/{int(node_id)}", city_id=city_id)

    def start_harvest(
        self,
        node_id: int,
        people: int,
        *,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Cử **Đoàn khai thác** tới mỏ tài nguyên (`POST /api/harvest?view=receipt`)."""
        return self._request(
            "harvest?view=receipt",
            payload={
                "node": int(node_id),
                "people": int(people),
                "command": command or str(uuid.uuid4()),
            },
            city_id=city_id,
        )

    def adjust_harvest(
        self,
        expedition: str,
        people: int,
        *,
        city_id: Optional[str] = None,
        command: Optional[str] = None,
    ) -> dict[str, Any]:
        """Điều chỉnh quân số **Đoàn khai thác** (`POST /api/harvest/adjust`)."""
        return self._request(
            "harvest/adjust",
            payload={
                "expedition": str(expedition),
                "people": int(people),
                "command": command or str(uuid.uuid4()),
            },
            city_id=city_id,
        )
