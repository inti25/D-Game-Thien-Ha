"""Xác thực Phiên Quản Trị Web (Single-Admin) cho Bảng Điều Khiển Web D-Game: Thiên Hạ."""

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import time
from typing import Optional

from .paths import atomic_write_text, web_auth_path

WEB_USERNAME_ENV = "DTHIENHA_WEB_USERNAME"
WEB_PASSWORD_ENV = "DTHIENHA_WEB_PASSWORD"
WEB_SECRET_ENV = "DTHIENHA_WEB_SECRET"
WEB_COOKIE_SECURE_ENV = "DTHIENHA_WEB_COOKIE_SECURE"

DEFAULT_WEB_USERNAME = "admin"
SESSION_COOKIE_NAME = "dthienha_admin_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600


def is_loopback_host(host: str) -> bool:
    """Kiểm tra địa chỉ bind có phải loopback nội bộ hay không."""
    h = (host or "").strip().lower()
    return h in {"127.0.0.1", "localhost", "::1"}


def _hash_password_pbkdf2(
    password: str,
    salt: Optional[bytes] = None,
    iterations: int = 200_000,
) -> dict:
    raw_salt = salt if salt is not None else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw_salt, iterations)
    return {
        "scheme": "pbkdf2_sha256",
        "iterations": iterations,
        "salt": base64.b64encode(raw_salt).decode("ascii"),
        "hash": base64.b64encode(dk).decode("ascii"),
    }


def _verify_password_pbkdf2(password: str, record: dict) -> bool:
    try:
        if record.get("scheme") != "pbkdf2_sha256":
            return False
        iterations = int(record["iterations"])
        salt = base64.b64decode(record["salt"])
        expected = base64.b64decode(record["hash"])
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


@dataclass
class AuthStartupInfo:
    auth_enabled: bool
    username: str
    generated_password: Optional[str] = None
    password_from_env: bool = False


class WebAdminAuth:
    """Quản lý xác thực Phiên Quản Trị Web (Single-Admin)."""

    def __init__(
        self,
        base_dir: Optional[Path] = None,
        *,
        host: str = "127.0.0.1",
        allow_no_auth: bool = False,
        env_username: Optional[str] = None,
        env_password: Optional[str] = None,
        session_secret: Optional[str] = None,
    ):
        self.base_dir = base_dir
        self.path = web_auth_path(base_dir)
        self.host = host
        self._env_username = (
            env_username if env_username is not None else os.environ.get(WEB_USERNAME_ENV, "")
        ).strip()
        self._env_password = (
            env_password if env_password is not None else os.environ.get(WEB_PASSWORD_ENV, "")
        )
        self._env_secret = (
            session_secret if session_secret is not None else os.environ.get(WEB_SECRET_ENV, "")
        ).strip()

        # Chỉ cho phép tắt xác thực khi bind thuần loopback (127.0.0.1 / localhost / ::1)
        self.auth_enabled = not (allow_no_auth and is_loopback_host(host))
        self.password_from_env = bool(self._env_password)
        self.username = self._env_username or DEFAULT_WEB_USERNAME
        self._password_record: Optional[dict] = None
        self._secret_key: bytes = b""
        self.generated_password: Optional[str] = None

        self._initialize()

    def _initialize(self) -> None:
        stored: dict = {}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    stored = loaded
            except Exception:
                stored = {}

        if not self._env_username and isinstance(stored.get("username"), str) and stored["username"].strip():
            self.username = stored["username"].strip()

        secret_str = self._env_secret or str(stored.get("session_secret", "") or "")
        need_save = False
        if not secret_str:
            secret_str = secrets.token_urlsafe(32)
            need_save = True
        self._secret_key = secret_str.encode("utf-8")

        if not self.auth_enabled:
            if need_save:
                self._persist_auth_file(stored.get("password_record"), secret_str)
            return

        if self._env_password:
            self._password_record = _hash_password_pbkdf2(self._env_password)
        elif isinstance(stored.get("password_record"), dict):
            self._password_record = stored["password_record"]
        else:
            # Tự sinh mật khẩu ngẫu nhiên an toàn cho lần khởi động đầu tiên
            gen_pwd = secrets.token_urlsafe(14)
            self.generated_password = gen_pwd
            self._password_record = _hash_password_pbkdf2(gen_pwd)
            need_save = True

        if need_save and not self._env_password:
            self._persist_auth_file(self._password_record, secret_str)
        elif need_save:
            self._persist_auth_file(stored.get("password_record"), secret_str)

    def _persist_auth_file(self, password_record: Optional[dict], secret_str: str) -> None:
        data: dict = {
            "version": 1,
            "username": self.username,
            "session_secret": secret_str,
        }
        if password_record:
            data["password_record"] = password_record
        atomic_write_text(self.path, json.dumps(data, indent=2), mode=0o600)

    def startup_info(self) -> AuthStartupInfo:
        return AuthStartupInfo(
            auth_enabled=self.auth_enabled,
            username=self.username,
            generated_password=self.generated_password,
            password_from_env=self.password_from_env,
        )

    def verify_credentials(self, username: str, password: str) -> bool:
        if not self.auth_enabled:
            return True
        if not hmac.compare_digest((username or "").strip(), self.username):
            return False
        if not self._password_record:
            return False
        return _verify_password_pbkdf2(password or "", self._password_record)

    def change_password(self, new_password: str, new_username: Optional[str] = None) -> None:
        if not new_password or len(new_password) < 6:
            raise ValueError("Mật khẩu quản trị Web phải có ít nhất 6 ký tự.")
        if new_username and new_username.strip():
            self.username = new_username.strip()
        self._password_record = _hash_password_pbkdf2(new_password)
        self.generated_password = None
        self._persist_auth_file(self._password_record, self._secret_key.decode("utf-8"))

    def create_session_token(self, ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
        exp = int(time.time()) + ttl_seconds
        nonce = secrets.token_hex(8)
        payload = f"{self.username}|{exp}|{nonce}"
        sig = hmac.new(self._secret_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        raw = f"{payload}|{sig}"
        return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")

    def verify_session_token(self, token: Optional[str]) -> bool:
        if not self.auth_enabled:
            return True
        if not token:
            return False
        try:
            raw_bytes = base64.urlsafe_b64decode(token.encode("ascii"))
            if base64.urlsafe_b64encode(raw_bytes).decode("ascii") != token:
                return False
            decoded = raw_bytes.decode("utf-8")
            user, exp_str, nonce, sig = decoded.split("|", 3)
            if not hmac.compare_digest(user, self.username):
                return False
            if int(exp_str) < int(time.time()):
                return False
            payload = f"{user}|{exp_str}|{nonce}"
            expected = hmac.new(self._secret_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
            return hmac.compare_digest(sig, expected)
        except Exception:
            return False
