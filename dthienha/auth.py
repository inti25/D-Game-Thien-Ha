"""Xác thực phiên D-Game: Thiên Hạ (play.dgamethienha.xyz).

Lưu ý quan trọng về Cloudflare Turnstile:
- Endpoint `POST /account {"op": "login", ...}` được bảo vệ bởi Cloudflare Turnstile
  khi `/account {"op": "me"}` trả về `turnstileKey`.
- Tool tuyệt đối KHÔNG tự động giải hoặc vượt Turnstile.
- Thay vào đó hỗ trợ:
  1. Đăng nhập bằng Cookie (người dùng đăng nhập trên trình duyệt, copy header Cookie).
  2. Đăng nhập bằng Connect URL / 64-hex token (`/connect#<64-hex>`).
  3. Đăng nhập trực tiếp bằng tài khoản/mật khẩu khi không có Turnstile hoặc khi người dùng
     tự cung cấp `captcha_token` hợp lệ.
"""

from dataclasses import dataclass, field
from datetime import datetime
from http.cookies import SimpleCookie
import math
import re
import time
from typing import Any, Callable, Optional
from urllib.parse import quote, urlsplit

import requests

from .catalog import DEFAULT_BASE_URL

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_HEX64_RE = re.compile(r"([0-9a-f]{64})", re.IGNORECASE)


class LoginError(Exception):
    """Lỗi đăng nhập chung."""

    def __init__(self, message: str = "", *, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status = int(status or 0)
        self.code = str(code or "")


class TurnstileRequiredError(LoginError):
    """Cổng đăng nhập đang bật Cloudflare Turnstile và không có captcha token."""

    def __init__(self, turnstile_key: str, message: Optional[str] = None):
        self.turnstile_key = turnstile_key
        super().__init__(
            message
            or (
                f"Cổng đăng nhập play.dgamethienha.xyz đang yêu cầu Cloudflare Turnstile "
                f"(sitekey: {turnstile_key}). Tool không tự giải/vượt Turnstile. "
                "Vui lòng đăng nhập trên trình duyệt rồi dùng Cookie hoặc Connect URL."
            )
        )


@dataclass
class SessionInfo:
    user_id: str
    login: str
    email: str = ""
    server_id: str = "S1"
    play: bool = False
    servers: list[dict[str, Any]] = field(default_factory=list)
    turnstile_key: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


def normalize_proxy_url(
    raw: Optional[str],
    username: Optional[str] = None,
    password: Optional[str] = None,
) -> Optional[str]:
    """Chuẩn hóa chuỗi proxy (http, https, socks5 -> socks5h)."""
    if not raw:
        return None
    raw = raw.strip()
    if not raw:
        return None

    if "://" in raw:
        scheme, rest = raw.split("://", 1)
    else:
        scheme, rest = "http", raw

    u = (username or "").strip() or None
    p = (password or "").strip() or None

    if "@" not in rest and ":" in rest:
        parts = rest.split(":")
        if len(parts) == 4:
            host, port, inline_user, inline_pwd = parts
            rest = f"{host}:{port}"
            if not u:
                u = inline_user
            if not p:
                p = inline_pwd

    if "@" not in rest and (u or p):
        quoted_u = quote(u, safe="") if u else ""
        quoted_p = quote(p, safe="") if p else ""
        if quoted_u and quoted_p:
            rest = f"{quoted_u}:{quoted_p}@{rest}"
        elif quoted_u:
            rest = f"{quoted_u}@{rest}"

    candidate = f"{scheme}://{rest}"
    parsed = urlsplit(candidate)
    scheme_lower = parsed.scheme.lower()
    if scheme_lower not in {"http", "https", "socks5", "socks5h"}:
        raise ValueError(
            f"Giao thức proxy '{parsed.scheme}' không được hỗ trợ. Chỉ hỗ trợ http, https, socks5."
        )
    if not parsed.hostname:
        raise ValueError("Địa chỉ Proxy thiếu thông tin host.")
    if not parsed.port:
        raise ValueError("Địa chỉ Proxy cần chỉ định cổng (port).")

    if scheme_lower == "socks5":
        return parsed._replace(scheme="socks5h").geturl()
    return parsed._replace(scheme=scheme_lower).geturl()


def apply_proxy_to_session(
    session: requests.Session,
    proxy_raw: Optional[str],
    username: Optional[str] = None,
    password: Optional[str] = None,
) -> Optional[str]:
    normalized = normalize_proxy_url(proxy_raw, username=username, password=password)
    if normalized:
        session.proxies = {"http": normalized, "https": normalized}
    else:
        session.proxies = {}
    return normalized


def parse_cookie_header(cookie_str: str) -> dict[str, str]:
    """Chuyển chuỗi header `Cookie: a=1; b=2` thành dict."""
    cookies: dict[str, str] = {}
    raw = str(cookie_str or "").strip()
    if raw.lower().startswith("cookie:"):
        raw = raw[7:].strip()
    for part in raw.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        value = value.strip()
        if name:
            cookies[name] = value
    return cookies


def format_cookie_header(cookies: Any) -> str:
    """Chuyển dict, RequestsCookieJar hoặc danh sách cookie CDP thành chuỗi header `name=value; ...`."""
    pairs: dict[str, str] = {}
    if isinstance(cookies, dict):
        for name, value in cookies.items():
            k = str(name or "").strip()
            if k:
                pairs[k] = str(value if value is not None else "")
    elif isinstance(cookies, (list, tuple)):
        for item in cookies:
            if isinstance(item, dict):
                k = str(item.get("name") or "").strip()
                if k:
                    pairs[k] = str(item.get("value") if item.get("value") is not None else "")
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                k = str(item[0] or "").strip()
                if k:
                    pairs[k] = str(item[1] if item[1] is not None else "")
    else:
        # RequestsCookieJar hoặc iterable các đối tượng có .name/.value
        try:
            for c in cookies or []:
                k = str(getattr(c, "name", "") or "").strip()
                if k:
                    pairs[k] = str(getattr(c, "value", "") or "")
        except TypeError:
            pass
    return "; ".join(f"{k}={v}" for k, v in pairs.items())


def extract_connect_token(token_or_url: str) -> str:
    """Trích xuất token 64 ký tự hex từ URL `/connect#<hex>` hoặc chuỗi token thô."""
    raw = str(token_or_url or "").strip()
    if not raw:
        raise LoginError("Thiếu Connect URL hoặc token 64 ký tự hex.")
    if "#" in raw:
        raw = raw.split("#", 1)[1].strip()
    m = _HEX64_RE.fullmatch(raw)
    if not m:
        raise LoginError("Connect token không hợp lệ (cần đúng 64 ký tự hex).")
    return m.group(1).lower()


def _account_headers(base_url: str) -> dict[str, str]:
    origin = base_url.rstrip("/")
    return {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Origin": origin,
        "Referer": f"{origin}/",
    }


def _delete_cookie_all_variants(jar: Any, name: str) -> None:
    if isinstance(jar, dict):
        jar.pop(name, None)
        return
    try:
        matches = [
            (getattr(c, "domain", None), getattr(c, "path", None))
            for c in list(jar)
            if getattr(c, "name", None) == name
        ]
    except Exception:
        return
    for dom, path in matches:
        try:
            jar.clear(domain=dom, path=path, name=name)
        except Exception:
            try:
                jar.set(name, None, domain=dom or "", path=path or "/")
            except Exception:
                pass


def _is_morsel_expired(morsel: Any) -> bool:
    if not str(morsel.value or ""):
        return True
    max_age = str(morsel.get("max-age") or "").strip()
    if max_age:
        try:
            if int(max_age) <= 0:
                return True
        except ValueError:
            pass
    expires_raw = str(morsel.get("expires") or "").strip()
    if expires_raw:
        from email.utils import parsedate_to_datetime

        try:
            exp_dt = parsedate_to_datetime(expires_raw)
            if exp_dt.timestamp() <= time.time():
                return True
        except (TypeError, ValueError, OverflowError):
            pass
    return False


def sync_response_cookies(
    session: Any,
    resp: Any,
    *,
    base_url: str = DEFAULT_BASE_URL,
) -> bool:
    """Đồng bộ cookie mới từ HTTP response vào `session.cookies`, khử trùng theo `name`."""
    jar = getattr(session, "cookies", None)
    if jar is None:
        return False

    default_host = urlsplit(base_url).hostname or ""
    updates: list[tuple[str, str, str, str, bool]] = []

    resp_cookies = getattr(resp, "cookies", None)
    if resp_cookies is not None:
        try:
            for c in list(resp_cookies):
                name = str(getattr(c, "name", "") or "").strip()
                if not name:
                    continue
                val = str(getattr(c, "value", "") if getattr(c, "value", None) is not None else "")
                dom = str(getattr(c, "domain", "") or default_host)
                path = str(getattr(c, "path", "") or "/")
                expired = bool(getattr(c, "is_expired", lambda: False)()) or val == ""
                updates.append((name, val, dom, path, expired))
        except Exception:
            updates = []

    if not updates:
        headers = getattr(resp, "headers", None)
        if headers is not None:
            raw_list: list[str] = []
            raw_obj = getattr(resp, "raw", None)
            raw_headers = getattr(raw_obj, "headers", None)
            if raw_headers is not None and hasattr(raw_headers, "getlist"):
                try:
                    raw_list = list(raw_headers.getlist("Set-Cookie") or [])
                except Exception:
                    raw_list = []
            if not raw_list:
                try:
                    sc = headers.get("Set-Cookie")
                    if sc:
                        raw_list = [str(sc)]
                except Exception:
                    raw_list = []
            for header_line in raw_list:
                sc_obj = SimpleCookie()
                try:
                    sc_obj.load(header_line)
                except Exception:
                    continue
                for name, morsel in sc_obj.items():
                    clean_name = str(name or "").strip()
                    if not clean_name:
                        continue
                    val = str(morsel.value or "")
                    dom = str(morsel.get("domain") or default_host)
                    path = str(morsel.get("path") or "/")
                    expired = _is_morsel_expired(morsel)
                    updates.append((clean_name, val, dom, path, expired))

    if not updates:
        return False

    changed = False
    for name, val, dom, path, expired in updates:
        try:
            _delete_cookie_all_variants(jar, name)
            if not expired:
                if isinstance(jar, dict):
                    jar[name] = val
                else:
                    jar.set(name, val, domain=dom, path=path)
            changed = True
        except Exception:
            pass
    return changed


def install_response_cookie_hook(
    session: Any,
    *,
    base_url: str = DEFAULT_BASE_URL,
    on_cookies_updated: Optional[Callable[[], None]] = None,
) -> None:
    """Gắn hook phản hồi (idempotent) để tự đồng bộ & lưu cookie sau MỌI response từ server."""
    hooks = getattr(session, "hooks", None)
    if not isinstance(hooks, dict):
        return
    resp_hooks = hooks.get("response")
    if not isinstance(resp_hooks, list):
        resp_hooks = []
        hooks["response"] = resp_hooks
    resp_hooks[:] = [fn for fn in resp_hooks if not getattr(fn, "_dth_cookie_hook", False)]

    def _on_response(resp: Any, *_args: Any, **_kwargs: Any) -> Any:
        sync_response_cookies(session, resp, base_url=base_url)
        if on_cookies_updated is not None:
            try:
                on_cookies_updated()
            except Exception:
                pass
        return resp

    _on_response._dth_cookie_hook = True  # type: ignore[attr-defined]
    resp_hooks.append(_on_response)


def _post_account(
    session: requests.Session,
    payload: dict[str, Any],
    *,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 20.0,
) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}/account"
    try:
        resp = session.post(url, json=payload, headers=_account_headers(base_url), timeout=timeout)
    except requests.RequestException as exc:
        raise LoginError(f"Không kết nối được {url}: {exc}") from exc

    sync_response_cookies(session, resp, base_url=base_url)

    try:
        data = resp.json()
    except ValueError as exc:
        raise LoginError(f"Máy chủ trả dữ liệu không phải JSON (HTTP {resp.status_code}).") from exc

    if not isinstance(data, dict):
        raise LoginError(f"Phản hồi /account không hợp lệ (HTTP {resp.status_code}).")

    if resp.status_code >= 400:
        raise LoginError(
            str(data.get("error") or f"Lỗi xác thực (HTTP {resp.status_code})."),
            status=resp.status_code,
            code=str(data.get("code") or ""),
        )
    return data


def _build_session_info(data: dict[str, Any], server_id: str = "S1") -> SessionInfo:
    user = data.get("user") or {}
    return SessionInfo(
        user_id=str(user.get("id") or ""),
        login=str(user.get("login") or ""),
        email=str(user.get("email") or ""),
        server_id=server_id,
        play=bool(data.get("play")),
        servers=list(data.get("servers") or []),
        turnstile_key=str(data.get("turnstileKey") or ""),
        raw=data,
    )


def fetch_account_me(
    session: requests.Session,
    *,
    base_url: str = DEFAULT_BASE_URL,
    server_id: str = "S1",
    timeout: float = 20.0,
) -> SessionInfo:
    """Gọi `POST /account {"op": "me"}` để kiểm tra phiên hiện tại và trạng thái Turnstile."""
    data = _post_account(session, {"op": "me"}, base_url=base_url, timeout=timeout)
    return _build_session_info(data, server_id=server_id)


def enter_server(
    session: requests.Session,
    server_id: str = "S1",
    *,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 20.0,
) -> str:
    """Gọi `POST /account {"op": "enter", "server": server_id}` và trả URL `/connect#<token>`."""
    data = _post_account(session, {"op": "enter", "server": server_id}, base_url=base_url, timeout=timeout)
    url = str(data.get("url") or "")
    if not url:
        raise LoginError("Máy chủ không trả địa chỉ /connect sau lệnh enter.")
    return url


def exchange_connect_token(
    session: requests.Session,
    token_or_url: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 20.0,
) -> dict[str, Any]:
    token = extract_connect_token(token_or_url)
    return _post_account(session, {"op": "exchange", "token": token}, base_url=base_url, timeout=timeout)


def ensure_gameplay_session(
    session: requests.Session,
    info: SessionInfo,
    *,
    base_url: str = DEFAULT_BASE_URL,
    server_id: str = "S1",
    force: bool = False,
    timeout: float = 20.0,
) -> SessionInfo:
    """Đảm bảo phiên đã vào đúng máy chủ game (`play=True`) để gọi `/api/*`."""
    if info.play and not force:
        return info
    connect_url = enter_server(session, server_id=server_id, base_url=base_url, timeout=timeout)
    exchange_connect_token(session, connect_url, base_url=base_url, timeout=timeout)
    refreshed = fetch_account_me(session, base_url=base_url, server_id=server_id, timeout=timeout)
    if not refreshed.user_id:
        raise LoginError("Đã chọn máy chủ nhưng không xác minh được thông tin tài khoản.")
    return refreshed


def login_with_cookie(
    session: requests.Session,
    cookie_str: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
    server_id: str = "S1",
    timeout: float = 20.0,
) -> SessionInfo:
    """Nạp Cookie từ trình duyệt vào session và xác minh qua `/account {"op": "me"}`."""
    cookies = parse_cookie_header(cookie_str)
    if not cookies:
        raise LoginError("Chuỗi Cookie rỗng hoặc không đúng định dạng `name=value; ...`.")
    parsed = urlsplit(base_url)
    domain = parsed.hostname or ""
    for name, value in cookies.items():
        session.cookies.set(name, value, domain=domain, path="/")

    info = fetch_account_me(session, base_url=base_url, server_id=server_id, timeout=timeout)
    if not info.user_id:
        raise LoginError("Cookie không hợp lệ hoặc phiên đã hết hạn (không tìm thấy user).")
    return info


def login_with_connect_token(
    session: requests.Session,
    token_or_url: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
    server_id: str = "S1",
    timeout: float = 20.0,
) -> SessionInfo:
    """Đổi Connect URL / 64-hex token sang cookie phiên rồi xác minh bằng `me`."""
    exchange_connect_token(session, token_or_url, base_url=base_url, timeout=timeout)
    info = fetch_account_me(session, base_url=base_url, server_id=server_id, timeout=timeout)
    if not info.user_id:
        raise LoginError("Đổi Connect token thành công nhưng không lấy được thông tin user.")
    return info


def login_with_credentials(
    session: requests.Session,
    username: str,
    password: str,
    *,
    server_id: str = "S1",
    captcha_token: Optional[str] = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 20.0,
) -> SessionInfo:
    """Đăng nhập bằng username/password nếu không bị chặn Turnstile hoặc có sẵn captcha_token."""
    clean_user = str(username or "").strip().lower()
    if not clean_user or not password:
        raise LoginError("Cần nhập đầy đủ tên đăng nhập và mật khẩu.")

    precheck = fetch_account_me(session, base_url=base_url, server_id=server_id, timeout=timeout)
    if precheck.turnstile_key and not captcha_token:
        raise TurnstileRequiredError(precheck.turnstile_key)

    payload: dict[str, Any] = {
        "op": "login",
        "login": clean_user,
        "password": password,
    }
    if captcha_token:
        payload["captcha"] = captcha_token

    _post_account(session, payload, base_url=base_url, timeout=timeout)
    info = fetch_account_me(session, base_url=base_url, server_id=server_id, timeout=timeout)
    if not info.user_id:
        raise LoginError("Đăng nhập thất bại: không nhận được thông tin tài khoản.")

    if not info.play:
        try:
            connect_url = enter_server(session, server_id=server_id, base_url=base_url, timeout=timeout)
            exchange_connect_token(session, connect_url, base_url=base_url, timeout=timeout)
            info = fetch_account_me(session, base_url=base_url, server_id=server_id, timeout=timeout)
        except LoginError:
            pass
    return info


def watch_session(
    session: requests.Session,
    *,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 15.0,
) -> dict[str, Any]:
    return _post_account(session, {"op": "watch"}, base_url=base_url, timeout=timeout)


def _numeric_to_ms(val: float) -> Optional[int]:
    if not math.isfinite(val) or val <= 0:
        return None
    return int(val if val >= 1e11 else val * 1000.0)


def parse_timestamp_ms(raw: Any) -> Optional[int]:
    """Chuyển epoch ms, epoch giây hoặc chuỗi ISO-8601 sang epoch milliseconds."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return _numeric_to_ms(float(raw))
    text = str(raw).strip()
    if not text:
        return None
    try:
        return _numeric_to_ms(float(text))
    except ValueError:
        pass
    try:
        iso = text[:-1] + "+00:00" if text.endswith("Z") else text
        return int(datetime.fromisoformat(iso).timestamp() * 1000.0)
    except (ValueError, OverflowError):
        return None


def fetch_account_sessions(
    session: requests.Session,
    *,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 15.0,
) -> list[dict[str, Any]]:
    """Gọi `POST /account {"op": "sessions"}` để lấy danh sách phiên đăng nhập hiện hành."""
    data = _post_account(session, {"op": "sessions"}, base_url=base_url, timeout=timeout)
    items = data.get("items") or []
    return [i for i in items if isinstance(i, dict)]


def get_current_session_expiry_ms(
    session: requests.Session,
    *,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 15.0,
) -> Optional[int]:
    """Trả thời điểm hết hạn (epoch ms) của phiên hiện tại từ `op: sessions`."""
    items = fetch_account_sessions(session, base_url=base_url, timeout=timeout)
    if not items:
        return None
    current = next((i for i in items if i.get("current")), items[0])
    return parse_timestamp_ms(current.get("expires"))


def renew_gameplay_session(
    session: requests.Session,
    *,
    base_url: str = DEFAULT_BASE_URL,
    server_id: str = "S1",
    force_reenter: bool = False,
    timeout: float = 20.0,
) -> SessionInfo:
    """Gia hạn / cấp lại phiên gameplay bằng `me` → (`enter` → `exchange` → `me`), không cần Turnstile."""
    info = fetch_account_me(session, base_url=base_url, server_id=server_id, timeout=timeout)
    if not info.user_id:
        notice = str(info.raw.get("sessionNotice") or "").strip() if isinstance(info.raw, dict) else ""
        if notice:
            raise LoginError(notice, status=401, code="SESSION_REPLACED")
        raise LoginError("Phiên tài khoản đã hết hạn, cần đăng nhập lại.", status=401, code="SESSION_EXPIRED")
    try:
        return ensure_gameplay_session(
            session,
            info,
            base_url=base_url,
            server_id=server_id,
            force=force_reenter,
            timeout=timeout,
        )
    except LoginError as exc:
        if (
            force_reenter
            and info.play
            and exc.status == 403
            and exc.code not in ("SESSION_REPLACED", "SESSION_EXPIRED")
        ):
            return info
        raise
