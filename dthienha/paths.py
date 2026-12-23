"""Quản lý đường dẫn dữ liệu và ghi tệp nguyên tử (atomic write)."""

import os
from pathlib import Path
import re
import tempfile

ENV_DATA_DIR = "DTHIENHA_DATA_DIR"


def get_data_dir() -> Path:
    raw = os.environ.get(ENV_DATA_DIR, "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return Path.cwd().resolve()


def ensure_data_dir(base: Path | None = None) -> Path:
    target = (base or get_data_dir()).resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target


def logs_dir(base: Path | None = None) -> Path:
    target = ensure_data_dir(base) / "logs"
    target.mkdir(parents=True, exist_ok=True)
    return target


def settings_path(base: Path | None = None) -> Path:
    return ensure_data_dir(base) / "gui_settings.json"


def session_store_path(base: Path | None = None) -> Path:
    return ensure_data_dir(base) / "session_store.json"


def web_auth_path(base: Path | None = None) -> Path:
    return ensure_data_dir(base) / "web_auth.json"


def running_tasks_path(base: Path | None = None) -> Path:
    return ensure_data_dir(base) / "running_tasks.json"


def safe_filename_part(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(raw or "").strip())
    return cleaned.strip("._") or "account"


def browser_profile_dir(username: str, server_id: str = "S1", base: Path | None = None) -> Path:
    u = safe_filename_part(username or "default")
    s = safe_filename_part(server_id or "S1")
    target = ensure_data_dir(base) / "browser_profiles" / f"{u}_{s}"
    target.mkdir(parents=True, exist_ok=True)
    return target


def ephemeral_browser_profile_dir(server_id: str = "S1", base: Path | None = None) -> Path:
    s = safe_filename_part(server_id or "S1")
    root = ensure_data_dir(base) / "browser_profiles" / "_quick_tmp"
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"quick_{s}_", dir=str(root)))


def profile_path(username: str, server_id: str, base: Path | None = None) -> Path:
    u = safe_filename_part(username)
    s = safe_filename_part(server_id or "S1")
    return ensure_data_dir(base) / f"auto_profile_{u}_{s}.json"


def atomic_write_text(
    path: Path,
    content: str,
    encoding: str = "utf-8",
    *,
    mode: int | None = None,
) -> None:
    """Ghi tệp nguyên tử thông qua tệp tạm cùng thư mục để tránh hỏng dữ liệu."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding=encoding) as fh:
            fh.write(content)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        if mode is not None:
            try:
                os.chmod(tmp_name, mode)
            except OSError:
                pass
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
