"""Tests for dthienha.auth."""

import pytest

from dthienha.auth import (
    LoginError,
    TurnstileRequiredError,
    extract_connect_token,
    login_with_connect_token,
    login_with_cookie,
    login_with_credentials,
    normalize_proxy_url,
    parse_cookie_header,
)


class _FakeResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _FakeCookies:
    def __init__(self):
        self.items = {}

    def set(self, name, value, domain="", path="/"):
        self.items[name] = (value, domain, path)


class _FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.cookies = _FakeCookies()
        self.proxies = {}

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json, headers))
        return self.responses.pop(0)


def test_parse_cookie_header():
    cookies = parse_cookie_header("Cookie: sid=abc=123; theme=dark; ")
    assert cookies == {"sid": "abc=123", "theme": "dark"}


def test_extract_connect_token():
    tok = "a" * 64
    assert extract_connect_token(f"https://play.dgamethienha.xyz/connect#{tok}") == tok
    assert extract_connect_token(tok.upper()) == tok
    with pytest.raises(LoginError):
        extract_connect_token("not-a-token")


def test_normalize_proxy_url():
    assert normalize_proxy_url("socks5://1.2.3.4:1080") == "socks5h://1.2.3.4:1080"
    assert normalize_proxy_url("1.2.3.4:8080:u:p") == "http://u:p@1.2.3.4:8080"
    assert normalize_proxy_url("") is None


def test_login_with_cookie_success():
    sess = _FakeSession(
        [_FakeResp(200, {"user": {"id": "u1", "login": "quilia"}, "play": True, "servers": [{"id": "S1"}]})]
    )
    info = login_with_cookie(sess, "session=xyz123")
    assert info.user_id == "u1"
    assert info.login == "quilia"
    assert info.play is True
    assert "session" in sess.cookies.items
    assert sess.calls[0][1] == {"op": "me"}


def test_login_with_connect_token_exchanges_then_fetches_me():
    tok = "f" * 64
    sess = _FakeSession(
        [
            _FakeResp(200, {"ok": True}),
            _FakeResp(200, {"user": {"id": "u2", "login": "quilia"}, "play": True}),
        ]
    )
    info = login_with_connect_token(sess, f"https://play.dgamethienha.xyz/connect#{tok}")
    assert info.user_id == "u2"
    assert sess.calls[0][1] == {"op": "exchange", "token": tok}
    assert sess.calls[1][1] == {"op": "me"}


def test_login_with_credentials_raises_turnstile_when_required():
    sess = _FakeSession(
        [_FakeResp(200, {"user": None, "turnstileKey": "0x4AAAAAAGw0ZuFvxz_HXEJA"})]
    )
    with pytest.raises(TurnstileRequiredError) as exc_info:
        login_with_credentials(sess, "quilia", "123456aA")
    assert exc_info.value.turnstile_key == "0x4AAAAAAGw0ZuFvxz_HXEJA"
    assert len(sess.calls) == 1  # Never sends op=login without token


def test_login_with_credentials_succeeds_without_turnstile():
    sess = _FakeSession(
        [
            _FakeResp(200, {"user": None, "turnstileKey": ""}),
            _FakeResp(200, {"ok": True}),
            _FakeResp(200, {"user": {"id": "u3", "login": "quilia"}, "play": True}),
        ]
    )
    info = login_with_credentials(sess, "Quilia", "123456aA")
    assert info.user_id == "u3"
    assert sess.calls[1][1]["op"] == "login"
    assert sess.calls[1][1]["login"] == "quilia"
