"""Tests for dthienha.browser_login."""

import base64
import hashlib
import json
import socket
import struct
import threading
import pytest

from dthienha import browser_login
from dthienha.auth import LoginError, SessionInfo
from dthienha.browser_login import (
    AccountMismatchError,
    BrowserLoginCancelledError,
    BrowserLoginTimeoutError,
    _CDPClient,
    login_via_browser,
    prepare_browser_proxy,
)

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _ws_read_exact(conn: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("EOF")
        buf.extend(chunk)
    return bytes(buf)


def _ws_recv_text(conn: socket.socket) -> str:
    b1, b2 = _ws_read_exact(conn, 2)
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", _ws_read_exact(conn, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _ws_read_exact(conn, 8))[0]
    mask = _ws_read_exact(conn, 4) if masked else b""
    payload = _ws_read_exact(conn, length)
    if masked:
        payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    return payload.decode("utf-8")


def _ws_send_text(conn: socket.socket, text: str) -> None:
    payload = text.encode("utf-8")
    header = bytearray([0x81])
    if len(payload) < 126:
        header.append(len(payload))
    elif len(payload) < 65536:
        header.append(126)
        header.extend(struct.pack("!H", len(payload)))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", len(payload)))
    conn.sendall(bytes(header) + payload)


def test_prepare_browser_proxy():
    assert prepare_browser_proxy("") == (None, None)
    assert prepare_browser_proxy("http://1.2.3.4:8080") == ("http://1.2.3.4:8080", None)
    assert prepare_browser_proxy("1.2.3.4:8080:user1:pass1") == (
        "http://1.2.3.4:8080",
        ("user1", "pass1"),
    )
    assert prepare_browser_proxy("socks5://1.2.3.4:1080") == ("socks5://1.2.3.4:1080", None)
    with pytest.raises(LoginError):
        prepare_browser_proxy("socks5://user:pass@1.2.3.4:1080")


def test_cdp_client_websocket_and_proxy_auth():
    received_auth = {}
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def _serve():
        conn, _ = server.accept()
        with conn:
            req = b""
            while b"\r\n\r\n" not in req:
                req += conn.recv(4096)
            headers = req.decode("iso-8859-1").split("\r\n")
            ws_key = ""
            for h in headers[1:]:
                if h.lower().startswith("sec-websocket-key:"):
                    ws_key = h.split(":", 1)[1].strip()
            accept = base64.b64encode(hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
            conn.sendall(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode("ascii")
            )
            msg = json.loads(_ws_recv_text(conn))
            assert msg["method"] == "Storage.getCookies"
            # Gửi sự kiện Fetch.authRequired trước khi trả kết quả lệnh
            _ws_send_text(
                conn,
                json.dumps({"method": "Fetch.authRequired", "params": {"requestId": "req-42"}}),
            )
            auth_msg = json.loads(_ws_recv_text(conn))
            received_auth.update(auth_msg)
            # Trả payload > 125 bytes để kiểm tra frame 16-bit
            big_val = "v" * 220
            _ws_send_text(
                conn,
                json.dumps(
                    {
                        "id": msg["id"],
                        "result": {
                            "cookies": [
                                {"name": "sid", "value": big_val, "domain": ".dgamethienha.xyz"},
                                {"name": "other", "value": "ignore", "domain": "example.com"},
                            ]
                        },
                    }
                ),
            )

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
    try:
        client = _CDPClient(f"ws://127.0.0.1:{port}/devtools/page/1", proxy_auth=("u", "p"))
        cookies = client.get_cookies_for_host("play.dgamethienha.xyz")
        client.close()
        t.join(timeout=3.0)
    finally:
        server.close()

    assert cookies == {"sid": "v" * 220}
    assert received_auth["method"] == "Fetch.continueWithAuth"
    assert received_auth["params"]["requestId"] == "req-42"
    assert received_auth["params"]["authChallengeResponse"]["username"] == "u"
    assert received_auth["params"]["authChallengeResponse"]["password"] == "p"


class _FakeProc:
    def __init__(self, exit_code=None):
        self._exit_code = exit_code
        self.terminated = False

    def poll(self):
        return self._exit_code

    def terminate(self):
        self.terminated = True
        self._exit_code = 0

    def wait(self, timeout=None):
        return self._exit_code or 0

    def kill(self):
        self.terminated = True
        self._exit_code = -9


class _FakeCDP:
    def __init__(self, cookie_sequence):
        self._seq = list(cookie_sequence)
        self.closed = False
        self.sent = []

    def send(self, method, params=None):
        self.sent.append((method, params))
        return {}

    def pump_events(self, duration=0.25):
        return None

    def get_cookies_for_host(self, host):
        if self._seq:
            return self._seq.pop(0)
        return {}

    def close(self):
        self.closed = True


def _patch_browser_env(monkeypatch, proc, cdp, captured_cmd=None):
    monkeypatch.setattr(browser_login, "find_chromium_binary", lambda _p=None: "C:\\Fake\\chrome.exe")

    def _fake_popen(cmd, **_kwargs):
        if captured_cmd is not None:
            captured_cmd.extend(cmd)
        return proc

    monkeypatch.setattr(browser_login.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(browser_login, "_wait_for_cdp_ws_url", lambda *_a, **_kw: "ws://127.0.0.1:9222/page")
    monkeypatch.setattr(browser_login, "_CDPClient", lambda *_a, **_kw: cdp)


def test_login_via_browser_happy_path_enters_server(monkeypatch, tmp_path):
    proc = _FakeProc()
    cdp = _FakeCDP([{}, {"sid": "abc"}])
    captured_cmd = []
    _patch_browser_env(monkeypatch, proc, cdp, captured_cmd)

    entered = []
    monkeypatch.setattr(
        browser_login,
        "fetch_account_me",
        lambda *_a, **_kw: SessionInfo(user_id="u1", login="quilia", play=False),
    )

    def _fake_ensure(sess, info, **kw):
        entered.append(kw.get("server_id"))
        sess.cookies.set("game_sid", "g999", domain="play.dgamethienha.xyz", path="/")
        return SessionInfo(user_id="u1", login="quilia", server_id=kw.get("server_id", "S1"), play=True)

    monkeypatch.setattr(browser_login, "ensure_gameplay_session", _fake_ensure)

    res = login_via_browser(
        server_id="S2",
        expected_username="quilia",
        profile_dir=tmp_path / "prof",
        poll_interval=0.1,
    )
    assert res.session_info.play is True
    assert entered == ["S2"]
    assert "sid=abc" in res.cookie_header
    assert "game_sid=g999" in res.cookie_header
    assert proc.terminated is True
    assert cdp.closed is True
    # Không được gắn cờ automation
    assert not any("enable-automation" in arg or "headless" in arg for arg in captured_cmd)


def test_login_via_browser_account_mismatch(monkeypatch, tmp_path):
    proc = _FakeProc()
    cdp = _FakeCDP([{"sid": "abc"}])
    _patch_browser_env(monkeypatch, proc, cdp)
    monkeypatch.setattr(
        browser_login,
        "fetch_account_me",
        lambda *_a, **_kw: SessionInfo(user_id="u9", login="other_user", play=True),
    )

    with pytest.raises(AccountMismatchError):
        login_via_browser(
            server_id="S1",
            expected_username="quilia",
            profile_dir=tmp_path / "prof",
            poll_interval=0.1,
        )
    assert proc.terminated is True


def test_login_via_browser_cancelled_and_closed(monkeypatch, tmp_path):
    proc = _FakeProc()
    cdp = _FakeCDP([{}])
    _patch_browser_env(monkeypatch, proc, cdp)
    ev = threading.Event()
    ev.set()
    with pytest.raises(BrowserLoginCancelledError):
        login_via_browser(profile_dir=tmp_path / "p1", cancel_event=ev, poll_interval=0.1)

    closed_proc = _FakeProc(exit_code=0)
    _patch_browser_env(monkeypatch, closed_proc, _FakeCDP([{}]))
    with pytest.raises(BrowserLoginCancelledError):
        login_via_browser(profile_dir=tmp_path / "p2", poll_interval=0.1)


def test_login_via_browser_timeout(monkeypatch, tmp_path):
    proc = _FakeProc()
    cdp = _FakeCDP([{}])
    _patch_browser_env(monkeypatch, proc, cdp)

    ticks = iter([0.0, 0.0, 10.0, 20.0])
    monkeypatch.setattr(browser_login.time, "monotonic", lambda: next(ticks, 20.0))

    with pytest.raises(BrowserLoginTimeoutError):
        login_via_browser(profile_dir=tmp_path / "p3", timeout_seconds=5.0, poll_interval=0.1)
    assert proc.terminated is True
