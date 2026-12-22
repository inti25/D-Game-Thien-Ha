"""Tests for dthienha.session_store."""

import json
import sys

from dthienha.session_store import SessionCookieStore


def test_session_cookie_store_roundtrip_and_delete(tmp_path):
    store = SessionCookieStore(base_dir=tmp_path)
    assert store.list_keys() == []
    assert store.load_cookie("quilia @ S1") == ""

    secret_cookie = "sid=super-secret-value-12345; pref=vi"
    store.save_cookie("quilia @ S1", secret_cookie)
    assert store.list_keys() == ["quilia @ S1"]
    assert store.load_cookie("quilia @ S1") == secret_cookie

    raw_text = store.path.read_text(encoding="utf-8")
    parsed = json.loads(raw_text)
    entry = parsed["sessions"]["quilia @ S1"]
    assert "super-secret-value-12345" not in raw_text
    if sys.platform == "win32":
        assert entry["encoding"] == "dpapi"
    else:
        assert entry["encoding"] == "plain"

    assert store.delete_cookie("quilia @ S1") is True
    assert store.delete_cookie("quilia @ S1") is False
    assert store.load_cookie("quilia @ S1") == ""
    assert store.list_keys() == []


def test_session_cookie_store_handles_corrupt_json(tmp_path):
    store = SessionCookieStore(base_dir=tmp_path)
    store.path.write_text("{not valid json", encoding="utf-8")
    assert store.list_keys() == []
    assert store.load_cookie("quilia @ S1") == ""

    store.save_cookie("quilia @ S1", "sid=recovered")
    assert store.load_cookie("quilia @ S1") == "sid=recovered"
