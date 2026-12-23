"""Kho lưu trữ trạng thái các tác vụ nền đang chạy (`running_tasks.json`).

Tách biệt hoàn toàn khỏi tệp hồ sơ cấu hình (`auto_profile_*.json`) để việc lưu/xuất/nhập
cấu hình không làm mất hoặc ghi đè trạng thái tác vụ đang chạy khi dịch vụ khởi động lại.
"""

import json
from pathlib import Path
import threading
import time
from typing import Iterable, Optional

from .paths import atomic_write_text, running_tasks_path

TASK_STATE_STORE_VERSION = 1


class TaskStateStore:
    """Lưu/đọc/cập nhật danh sách tác vụ cần tự chạy lại theo `canonical_key`."""

    def __init__(self, base_dir: Optional[Path] = None):
        self.path = running_tasks_path(base_dir)
        self._lock = threading.RLock()

    def _read_raw(self) -> dict:
        if not self.path.is_file():
            return {"version": TASK_STATE_STORE_VERSION, "accounts": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {"version": TASK_STATE_STORE_VERSION, "accounts": {}}
        if not isinstance(data, dict) or not isinstance(data.get("accounts"), dict):
            return {"version": TASK_STATE_STORE_VERSION, "accounts": {}}
        return {"version": TASK_STATE_STORE_VERSION, "accounts": dict(data["accounts"])}

    def _write_raw(self, data: dict) -> Path:
        content = json.dumps(data, ensure_ascii=False, indent=2)
        atomic_write_text(self.path, content)
        return self.path

    @staticmethod
    def _normalize_tasks(
        task_ids: Iterable[str],
        allowed: Optional[Iterable[str]] = None,
    ) -> list[str]:
        allowed_set = set(allowed) if allowed is not None else None
        out: list[str] = []
        seen: set[str] = set()
        for raw in task_ids:
            tid = str(raw or "").strip()
            if not tid or tid in seen:
                continue
            if allowed_set is not None and tid not in allowed_set:
                continue
            seen.add(tid)
            out.append(tid)
        return out

    def load_tasks(self, key: str, *, allowed: Optional[Iterable[str]] = None) -> list[str]:
        clean_key = str(key or "").strip()
        if not clean_key:
            return []
        with self._lock:
            entry = self._read_raw()["accounts"].get(clean_key)
        if not isinstance(entry, dict):
            return []
        raw_tasks = entry.get("tasks")
        if not isinstance(raw_tasks, list):
            return []
        return self._normalize_tasks(raw_tasks, allowed=allowed)

    def save_tasks(
        self,
        key: str,
        task_ids: Iterable[str],
        *,
        allowed: Optional[Iterable[str]] = None,
    ) -> Path:
        clean_key = str(key or "").strip()
        if not clean_key:
            raise ValueError("Khóa tài khoản không được để trống khi lưu trạng thái tác vụ.")
        cleaned = self._normalize_tasks(task_ids, allowed=allowed)
        with self._lock:
            data = self._read_raw()
            if not cleaned:
                if clean_key in data["accounts"]:
                    data["accounts"].pop(clean_key, None)
                    return self._write_raw(data)
                return self.path
            data["accounts"][clean_key] = {
                "tasks": cleaned,
                "updated_at": int(time.time()),
            }
            return self._write_raw(data)

    def add_task(self, key: str, task_id: str) -> Path:
        clean_key = str(key or "").strip()
        tid = str(task_id or "").strip()
        if not clean_key:
            raise ValueError("Khóa tài khoản không được để trống khi lưu trạng thái tác vụ.")
        if not tid:
            return self.path
        with self._lock:
            data = self._read_raw()
            entry = data["accounts"].get(clean_key)
            existing = list(entry.get("tasks", [])) if isinstance(entry, dict) and isinstance(entry.get("tasks"), list) else []
            cleaned = self._normalize_tasks([*existing, tid])
            data["accounts"][clean_key] = {
                "tasks": cleaned,
                "updated_at": int(time.time()),
            }
            return self._write_raw(data)

    def remove_task(self, key: str, task_id: str) -> bool:
        clean_key = str(key or "").strip()
        tid = str(task_id or "").strip()
        if not clean_key or not tid:
            return False
        with self._lock:
            data = self._read_raw()
            entry = data["accounts"].get(clean_key)
            if not isinstance(entry, dict) or not isinstance(entry.get("tasks"), list):
                return False
            existing = self._normalize_tasks(entry["tasks"])
            if tid not in existing:
                return False
            remaining = [item for item in existing if item != tid]
            if remaining:
                data["accounts"][clean_key] = {
                    "tasks": remaining,
                    "updated_at": int(time.time()),
                }
            else:
                data["accounts"].pop(clean_key, None)
            self._write_raw(data)
            return True

    def delete_account(self, key: str) -> bool:
        clean_key = str(key or "").strip()
        if not clean_key:
            return False
        with self._lock:
            data = self._read_raw()
            if clean_key not in data["accounts"]:
                return False
            data["accounts"].pop(clean_key, None)
            self._write_raw(data)
            return True
