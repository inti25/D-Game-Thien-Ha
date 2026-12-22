"""Kho lưu trữ cookie phiên cục bộ (`session_store.json`), tách biệt khỏi `gui_settings.json`.

- Trên Windows: mã hóa từng chuỗi cookie bằng Windows DPAPI (`CryptProtectData` /
  `CryptUnprotectData` qua `ctypes`, không thêm thư viện ngoài).
- Trên hệ điều hành khác: mã hóa Base64 với quyền tệp `0600`.
"""

import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Optional

from .paths import atomic_write_text, session_store_path

SESSION_STORE_VERSION = 1
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


if sys.platform == "win32":

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]


    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL

    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL


    def protect_bytes(raw: bytes) -> tuple[str, str]:
        if not raw:
            return "dpapi", ""
        buf = ctypes.create_string_buffer(raw, len(raw))
        in_blob = _DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "DThienHaSession",
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError(f"CryptProtectData thất bại (err={ctypes.GetLastError()}).")
        try:
            encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            if out_blob.pbData:
                _kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
        return "dpapi", base64.b64encode(encrypted).decode("ascii")


    def unprotect_bytes(encoding: str, payload: str) -> bytes:
        if not payload:
            return b""
        data = base64.b64decode(payload.encode("ascii"))
        if encoding == "plain":
            return data
        if encoding != "dpapi":
            raise ValueError(f"Định dạng mã hóa cookie không được hỗ trợ: {encoding}")
        buf = ctypes.create_string_buffer(data, len(data))
        in_blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError(f"CryptUnprotectData thất bại (err={ctypes.GetLastError()}).")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            if out_blob.pbData:
                _kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))

else:

    def protect_bytes(raw: bytes) -> tuple[str, str]:
        return "plain", base64.b64encode(raw).decode("ascii")


    def unprotect_bytes(encoding: str, payload: str) -> bytes:
        if not payload:
            return b""
        if encoding != "plain":
            raise ValueError(f"Không thể giải mã định dạng '{encoding}' trên nền tảng {sys.platform}.")
        return base64.b64decode(payload.encode("ascii"))


class SessionCookieStore:
    """Lưu/đọc/xóa cookie phiên theo `canonical_key` (`username @ SERVER`)."""

    def __init__(self, base_dir: Optional[Path] = None):
        self.path = session_store_path(base_dir)
        self._lock = threading.RLock()

    def _read_raw(self) -> dict:
        if not self.path.is_file():
            return {"version": SESSION_STORE_VERSION, "sessions": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {"version": SESSION_STORE_VERSION, "sessions": {}}
        if not isinstance(data, dict) or not isinstance(data.get("sessions"), dict):
            return {"version": SESSION_STORE_VERSION, "sessions": {}}
        return {"version": SESSION_STORE_VERSION, "sessions": dict(data["sessions"])}

    def _write_raw(self, data: dict) -> Path:
        content = json.dumps(data, ensure_ascii=False, indent=2)
        atomic_write_text(self.path, content)
        if sys.platform != "win32":
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        return self.path

    def list_keys(self) -> list[str]:
        with self._lock:
            return list(self._read_raw()["sessions"].keys())

    def load_cookie(self, key: str) -> str:
        clean_key = str(key or "").strip()
        if not clean_key:
            return ""
        with self._lock:
            entry = self._read_raw()["sessions"].get(clean_key)
        if not isinstance(entry, dict):
            return ""
        encoding = str(entry.get("encoding") or "")
        payload = str(entry.get("payload") or "")
        if not encoding or not payload:
            return ""
        try:
            return unprotect_bytes(encoding, payload).decode("utf-8")
        except Exception:
            return ""

    def save_cookie(self, key: str, cookie: str) -> Path:
        clean_key = str(key or "").strip()
        clean_cookie = str(cookie or "").strip()
        if not clean_key:
            raise ValueError("Khóa tài khoản không được để trống khi lưu phiên.")
        if not clean_cookie:
            self.delete_cookie(clean_key)
            return self.path
        encoding, payload = protect_bytes(clean_cookie.encode("utf-8"))
        with self._lock:
            data = self._read_raw()
            data["sessions"][clean_key] = {
                "encoding": encoding,
                "payload": payload,
                "updated_at": int(time.time()),
            }
            return self._write_raw(data)

    def delete_cookie(self, key: str) -> bool:
        clean_key = str(key or "").strip()
        if not clean_key:
            return False
        with self._lock:
            data = self._read_raw()
            if clean_key not in data["sessions"]:
                return False
            data["sessions"].pop(clean_key, None)
            self._write_raw(data)
            return True
