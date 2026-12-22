"""Đăng nhập bằng trình duyệt Chrome/Edge sẵn có trên máy qua Chrome DevTools Protocol (CDP).

Thiết kế:
- Khởi chạy Chrome/Edge thật KHÔNG gắn cờ automation (`--enable-automation`, `--headless`...)
  để Cloudflare Turnstile hoạt động bình thường khi người dùng tự đăng nhập.
- Sử dụng client WebSocket localhost thuần Python (RFC 6455), không thêm phụ thuộc ngoài.
- Hỗ trợ HTTP/HTTPS proxy có user/pass thông qua sự kiện CDP `Fetch.authRequired`.
- Tự động poll cookie theo domain, xác minh qua `POST /account {"op": "me"}`, tự vào đúng
  máy chủ nếu chưa ở trạng thái `play=True`, kiểm tra lệch tài khoản, và tự đóng trình duyệt.
"""

import base64
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import unquote, urlsplit
from urllib.request import ProxyHandler, build_opener

import requests

from .auth import (
    LoginError,
    SessionInfo,
    apply_proxy_to_session,
    ensure_gameplay_session,
    fetch_account_me,
    format_cookie_header,
    normalize_proxy_url,
)
from .catalog import DEFAULT_BASE_URL

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class BrowserNotFoundError(LoginError):
    """Không tìm thấy trình duyệt Chrome/Edge/Chromium/Brave trên máy."""


class BrowserLoginCancelledError(LoginError):
    """Người dùng đã hủy hoặc đóng cửa sổ trình duyệt trước khi đăng nhập xong."""


class BrowserLoginTimeoutError(LoginError):
    """Hết thời gian chờ đăng nhập trên trình duyệt."""


class AccountMismatchError(LoginError):
    """Tài khoản đăng nhập trên trình duyệt không khớp với tài khoản đã chọn."""


@dataclass
class BrowserLoginResult:
    cookie_header: str
    session_info: SessionInfo
    cookies: dict[str, str]
    browser_path: str


def find_chromium_binary(preferred: Optional[str] = None) -> str:
    """Tìm đường dẫn Chrome/Edge/Chromium/Brave có sẵn trên máy."""
    candidates: list[str] = []
    if preferred and preferred.strip():
        candidates.append(preferred.strip())
    env_path = os.environ.get("DTHIENHA_BROWSER_PATH", "").strip()
    if env_path:
        candidates.append(env_path)

    for path in candidates:
        resolved = shutil.which(path) or (path if Path(path).is_file() else "")
        if resolved:
            return str(resolved)
    if preferred and preferred.strip():
        raise BrowserNotFoundError(f"Không tìm thấy trình duyệt tại đường dẫn: {preferred}")

    if sys.platform == "win32":
        roots = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rel_paths = (
            r"Google\Chrome\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
            r"Chromium\Application\chrome.exe",
            r"BraveSoftware\Brave-Browser\Application\brave.exe",
        )
        for rel in rel_paths:
            for root in roots:
                if not root:
                    continue
                candidate = Path(root) / rel
                if candidate.is_file():
                    return str(candidate)

    for name in ("google-chrome", "chrome", "msedge", "microsoft-edge", "chromium", "chromium-browser", "brave-browser"):
        found = shutil.which(name)
        if found:
            return found

    raise BrowserNotFoundError(
        "Không tìm thấy Google Chrome hoặc Microsoft Edge trên máy. "
        "Vui lòng cài đặt Chrome/Edge hoặc đặt biến môi trường DTHIENHA_BROWSER_PATH."
    )


def prepare_browser_proxy(
    proxy_raw: Optional[str],
    username: str = "",
    password: str = "",
) -> tuple[Optional[str], Optional[tuple[str, str]]]:
    """Chuẩn bị tham số `--proxy-server` và thông tin xác thực HTTP proxy cho trình duyệt."""
    normalized = normalize_proxy_url(proxy_raw, username=username, password=password)
    if not normalized:
        return None, None
    parsed = urlsplit(normalized)
    scheme = parsed.scheme.lower()
    host = parsed.hostname or ""
    port = parsed.port
    user = unquote(parsed.username) if parsed.username is not None else ""
    pwd = unquote(parsed.password) if parsed.password is not None else ""

    if scheme in ("socks5", "socks5h"):
        if user or pwd:
            raise LoginError(
                "Chrome/Edge không hỗ trợ trực tiếp SOCKS5 proxy có mật khẩu. "
                "Vui lòng dùng HTTP proxy, SOCKS5 không mật khẩu, hoặc dán Cookie thủ công."
            )
        return f"socks5://{host}:{port}", None

    server = f"{scheme}://{host}:{port}"
    auth = (user, pwd) if (user or pwd) else None
    return server, auth


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _read_http_json_local(url: str, timeout: float = 2.0) -> Any:
    opener = build_opener(ProxyHandler({}))
    with opener.open(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _domain_matches(cookie_domain: str, host: str) -> bool:
    c_dom = str(cookie_domain or "").strip().lower().lstrip(".")
    h = str(host or "").strip().lower()
    if not c_dom or not h:
        return False
    return h == c_dom or h.endswith("." + c_dom)


def _filter_cookies_for_host(raw_cookies: list[dict[str, Any]], host: str) -> dict[str, str]:
    filtered: dict[str, str] = {}
    for item in raw_cookies or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        domain = str(item.get("domain") or "")
        if domain and not _domain_matches(domain, host):
            continue
        filtered[name] = str(item.get("value") if item.get("value") is not None else "")
    return filtered


class _LocalWebSocket:
    """Client WebSocket localhost tối giản chuẩn RFC 6455 (chỉ dùng stdlib Python)."""

    def __init__(self, ws_url: str, timeout: float = 10.0):
        parsed = urlsplit(ws_url)
        if parsed.scheme != "ws":
            raise LoginError(f"Chỉ hỗ trợ kết nối CDP ws:// cục bộ (nhận: {parsed.scheme}).")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += f"?{parsed.query}"

        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        self._buf = bytearray()
        self._closed = False
        self._send_lock = threading.Lock()
        try:
            self._handshake(host, port, path)
        except Exception:
            self.close()
            raise

    def _handshake(self, host: str, port: int, path: str) -> None:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        expected_accept = base64.b64encode(
            hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        self._sock.sendall(req.encode("ascii"))

        while b"\r\n\r\n" not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("Kết nối WebSocket CDP bị đóng khi handshake.")
            self._buf.extend(chunk)

        header_end = self._buf.index(b"\r\n\r\n")
        header_bytes = bytes(self._buf[:header_end])
        del self._buf[: header_end + 4]

        lines = header_bytes.decode("iso-8859-1").split("\r\n")
        if not lines or "101" not in lines[0]:
            raise ConnectionError(f"Handshake WebSocket CDP thất bại: {lines[0] if lines else 'empty'}")

        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        if headers.get("sec-websocket-accept") != expected_accept:
            raise ConnectionError("Giá trị Sec-WebSocket-Accept không hợp lệ.")

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise ConnectionError("Kết nối WebSocket CDP đã đóng.")
            self._buf.extend(chunk)
        data = bytes(self._buf[:n])
        del self._buf[:n]
        return data

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._closed:
            raise ConnectionError("WebSocket CDP đã đóng.")
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        with self._send_lock:
            self._sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_text(self) -> str:
        fragments: list[bytes] = []
        collecting = False
        while True:
            b1, b2 = self._read_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            is_masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if is_masked else b""
            payload = self._read_exact(length) if length else b""
            if is_masked:
                payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))

            if opcode == 0x8:  # Close
                self.close()
                raise ConnectionError("Trình duyệt đã đóng kênh CDP.")
            if opcode == 0x9:  # Ping -> Pong
                try:
                    self._send_frame(0xA, payload)
                except OSError:
                    pass
                continue
            if opcode == 0xA:  # Pong
                continue

            if opcode == 0x1:  # Text start
                if fin and not collecting:
                    return payload.decode("utf-8")
                fragments = [payload]
                collecting = True
            elif opcode == 0x0 and collecting:  # Continuation
                fragments.append(payload)
                if fin:
                    return b"".join(fragments).decode("utf-8")
            elif opcode == 0x2:  # Ignore binary frames if any
                continue

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._sock.close()
        except OSError:
            pass


class _CDPClient:
    """Wrapper gửi lệnh JSON-RPC qua CDP WebSocket và tự trả lời `Fetch.authRequired`."""

    def __init__(
        self,
        ws_url: str,
        *,
        proxy_auth: Optional[tuple[str, str]] = None,
        timeout: float = 10.0,
    ):
        self._ws = _LocalWebSocket(ws_url, timeout=timeout)
        self._proxy_auth = proxy_auth
        self._next_id = 1
        self._pending_auth_ids: set[str] = set()

    def _handle_event(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        if method == "Fetch.authRequired" and self._proxy_auth:
            params = msg.get("params") or {}
            req_id = str(params.get("requestId") or "")
            if not req_id:
                return
            user, pwd = self._proxy_auth
            # Gửi trả lời xác thực proxy ngay không chờ đợi để tránh deadlock
            auth_payload: dict[str, Any] = {
                "id": self._alloc_id(),
                "method": "Fetch.continueWithAuth",
                "params": {
                    "requestId": req_id,
                    "authChallengeResponse": {
                        "response": "ProvideCredentials",
                        "username": user,
                        "password": pwd,
                    },
                },
            }
            self._ws.send_text(json.dumps(auth_payload))
        elif method == "Fetch.requestPaused":
            params = msg.get("params") or {}
            req_id = str(params.get("requestId") or "")
            if req_id:
                cont_payload = {
                    "id": self._alloc_id(),
                    "method": "Fetch.continueRequest",
                    "params": {"requestId": req_id},
                }
                self._ws.send_text(json.dumps(cont_payload))

    def _alloc_id(self) -> int:
        cur = self._next_id
        self._next_id += 1
        return cur

    def send(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        req_id = self._alloc_id()
        payload: dict[str, Any] = {"id": req_id, "method": method}
        if params:
            payload["params"] = params
        self._ws.send_text(json.dumps(payload))

        while True:
            raw = self._ws.recv_text()
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    err = msg["error"]
                    raise LoginError(f"Lỗi CDP {method}: {err.get('message', err)}")
                result = msg.get("result")
                return result if isinstance(result, dict) else {}
            if "method" in msg:
                self._handle_event(msg)

    def pump_events(self, duration: float = 0.25) -> None:
        """Xử lý các sự kiện CDP chờ (ví dụ `Fetch.authRequired`) trong khoảng thời gian ngắn."""
        if not self._proxy_auth:
            return
        deadline = time.monotonic() + max(0.0, duration)
        orig_timeout = self._ws._sock.gettimeout()
        try:
            while time.monotonic() < deadline:
                rem = max(0.05, deadline - time.monotonic())
                self._ws._sock.settimeout(rem)
                try:
                    raw = self._ws.recv_text()
                except socket.timeout:
                    break
                msg = json.loads(raw)
                if "method" in msg:
                    self._handle_event(msg)
        finally:
            self._ws._sock.settimeout(orig_timeout)

    def get_cookies_for_host(self, host: str) -> dict[str, str]:
        try:
            res = self.send("Storage.getCookies")
            raw_cookies = res.get("cookies") or []
        except LoginError:
            res = self.send("Network.getAllCookies")
            raw_cookies = res.get("cookies") or []
        return _filter_cookies_for_host(raw_cookies, host)

    def close(self) -> None:
        self._ws.close()


def _wait_for_cdp_ws_url(
    port: int,
    proc: subprocess.Popen,
    *,
    timeout: float = 15.0,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    deadline = time.monotonic() + timeout
    list_url = f"http://127.0.0.1:{port}/json/list"
    version_url = f"http://127.0.0.1:{port}/json/version"
    while time.monotonic() < deadline:
        if cancel_event is not None and cancel_event.is_set():
            raise BrowserLoginCancelledError("Đã hủy đăng nhập trình duyệt.")
        if proc.poll() is not None:
            raise BrowserLoginCancelledError("Trình duyệt đã đóng ngay khi khởi chạy.")
        try:
            targets = _read_http_json_local(list_url, timeout=1.5)
            if isinstance(targets, list):
                for t in targets:
                    if isinstance(t, dict) and t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        return str(t["webSocketDebuggerUrl"])
                for t in targets:
                    if isinstance(t, dict) and t.get("webSocketDebuggerUrl"):
                        return str(t["webSocketDebuggerUrl"])
        except Exception:
            pass
        try:
            ver = _read_http_json_local(version_url, timeout=1.0)
            if isinstance(ver, dict) and ver.get("webSocketDebuggerUrl"):
                return str(ver["webSocketDebuggerUrl"])
        except Exception:
            pass
        time.sleep(0.25)
    raise LoginError("Không kết nối được cổng DevTools (CDP) của trình duyệt vừa mở.")


def _terminate_browser(proc: Optional[subprocess.Popen], cdp: Optional[_CDPClient]) -> None:
    if cdp is not None:
        try:
            cdp.send("Browser.close")
        except Exception:
            pass
        try:
            cdp.close()
        except Exception:
            pass
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=3.0)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except Exception:
                pass


def login_via_browser(
    *,
    base_url: str = DEFAULT_BASE_URL,
    server_id: str = "S1",
    expected_username: str = "",
    profile_dir: Optional[Path] = None,
    proxy: str = "",
    proxy_user: str = "",
    proxy_pass: str = "",
    browser_path: Optional[str] = None,
    timeout_seconds: float = 300.0,
    poll_interval: float = 1.5,
    cancel_event: Optional[threading.Event] = None,
    on_status: Optional[Callable[[str], None]] = None,
) -> BrowserLoginResult:
    """Mở Chrome/Edge thật để user đăng nhập & tự trích xuất cookie hợp lệ."""
    def _emit(msg: str) -> None:
        if on_status is not None:
            on_status(msg)

    binary = find_chromium_binary(browser_path)
    proxy_server, proxy_auth = prepare_browser_proxy(proxy, username=proxy_user, password=proxy_pass)

    port = _pick_free_port()
    if profile_dir is None:
        raise ValueError("Cần chỉ định profile_dir để khởi chạy trình duyệt riêng cho tài khoản.")
    profile_dir = Path(profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)

    clean_base = base_url.rstrip("/")
    host = urlsplit(clean_base).hostname or ""

    cmd = [
        binary,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
    ]
    if proxy_server:
        cmd.append(f"--proxy-server={proxy_server}")
    cmd.append(clean_base)

    _emit("Đang mở trình duyệt để đăng nhập...")
    proc: Optional[subprocess.Popen] = None
    cdp: Optional[_CDPClient] = None
    try:
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        proc = subprocess.Popen(cmd, **popen_kwargs)
        ws_url = _wait_for_cdp_ws_url(port, proc, cancel_event=cancel_event)
        cdp = _CDPClient(ws_url, proxy_auth=proxy_auth, timeout=10.0)

        if proxy_auth:
            try:
                cdp.send("Fetch.enable", {"handleAuthRequests": True})
            except LoginError:
                pass

        _emit("Vui lòng đăng nhập (và hoàn tất Turnstile nếu có) trên cửa sổ trình duyệt...")
        deadline = time.monotonic() + max(5.0, float(timeout_seconds))
        last_failed_signature = ""

        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                raise BrowserLoginCancelledError("Đã hủy đăng nhập trình duyệt.")
            if proc.poll() is not None:
                raise BrowserLoginCancelledError("Cửa sổ trình duyệt đã bị đóng trước khi hoàn tất đăng nhập.")

            if proxy_auth:
                try:
                    cdp.pump_events(0.25)
                except (ConnectionError, OSError):
                    raise BrowserLoginCancelledError("Cửa sổ trình duyệt đã bị đóng trước khi hoàn tất đăng nhập.")

            try:
                cookies = cdp.get_cookies_for_host(host)
            except (ConnectionError, OSError) as exc:
                if proc.poll() is not None or (cancel_event is not None and cancel_event.is_set()):
                    raise BrowserLoginCancelledError("Cửa sổ trình duyệt đã bị đóng trước khi hoàn tất đăng nhập.") from exc
                time.sleep(min(poll_interval, 0.5))
                continue

            if cookies:
                cookie_header = format_cookie_header(cookies)
                if cookie_header != last_failed_signature:
                    sess = requests.Session()
                    if proxy:
                        apply_proxy_to_session(sess, proxy, proxy_user, proxy_pass)
                    for name, value in cookies.items():
                        sess.cookies.set(name, value, domain=host, path="/")
                    try:
                        info = fetch_account_me(sess, base_url=clean_base, server_id=server_id, timeout=15.0)
                    except LoginError:
                        info = None
                    if info is not None and info.user_id:
                        expected_clean = str(expected_username or "").strip().lower()
                        actual_clean = str(info.login or "").strip().lower()
                        if expected_clean and actual_clean and actual_clean != expected_clean:
                            raise AccountMismatchError(
                                f"Tài khoản đăng nhập trên trình duyệt ({info.login}) không khớp "
                                f"với tài khoản đã chọn ({expected_username})."
                            )
                        if not info.play:
                            _emit(f"Đã nhận diện tài khoản {info.login or info.user_id}, đang vào máy chủ {server_id}...")
                            info = ensure_gameplay_session(
                                sess,
                                info,
                                base_url=clean_base,
                                server_id=server_id,
                                timeout=20.0,
                            )
                        merged = dict(cookies)
                        for c in sess.cookies:
                            c_dom = str(getattr(c, "domain", "") or "")
                            if not c_dom or _domain_matches(c_dom, host):
                                merged[str(c.name)] = str(c.value if c.value is not None else "")
                        final_header = format_cookie_header(merged)
                        _emit(f"Đăng nhập thành công: {info.login or info.user_id} ({server_id}).")
                        return BrowserLoginResult(
                            cookie_header=final_header,
                            session_info=info,
                            cookies=merged,
                            browser_path=binary,
                        )
                    last_failed_signature = cookie_header

            # Ngủ chia nhỏ để phản hồi nút Hủy / đóng trình duyệt tức thì
            sleep_end = time.monotonic() + max(0.1, float(poll_interval))
            while time.monotonic() < sleep_end:
                if cancel_event is not None and cancel_event.is_set():
                    raise BrowserLoginCancelledError("Đã hủy đăng nhập trình duyệt.")
                if proc.poll() is not None:
                    raise BrowserLoginCancelledError("Cửa sổ trình duyệt đã bị đóng trước khi hoàn tất đăng nhập.")
                time.sleep(min(0.25, max(0.05, sleep_end - time.monotonic())))

        raise BrowserLoginTimeoutError(
            f"Hết thời gian chờ đăng nhập trình duyệt ({int(timeout_seconds)} giây)."
        )
    finally:
        _terminate_browser(proc, cdp)
