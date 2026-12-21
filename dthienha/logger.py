"""Cấu hình nhật ký (logging) riêng cho từng tài khoản và đọc lại log tail."""

from collections import deque
import logging
from pathlib import Path
from typing import Optional

from .paths import logs_dir, safe_filename_part

_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def setup_logger(
    name: str = "dthienha",
    *,
    account_key: Optional[str] = None,
    level: int = logging.INFO,
    base_dir: Optional[Path] = None,
) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.setLevel(level)

    if not logger.handlers:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(logging.Formatter(_LOG_FORMAT))
        logger.addHandler(stream_handler)

    if account_key:
        log_file = logs_dir(base_dir) / f"{safe_filename_part(account_key)}.log"
        already = any(
            isinstance(h, logging.FileHandler) and Path(h.baseFilename) == log_file
            for h in logger.handlers
        )
        if not already:
            file_handler = logging.FileHandler(log_file, encoding="utf-8")
            file_handler.setFormatter(logging.Formatter(_LOG_FORMAT))
            logger.addHandler(file_handler)

    return logger


def list_log_files(base_dir: Optional[Path] = None) -> list[str]:
    directory = logs_dir(base_dir)
    return sorted(p.name for p in directory.glob("*.log") if p.is_file())


def read_log_tail(filename: str, max_lines: int = 200, base_dir: Optional[Path] = None) -> str:
    safe_name = Path(filename).name
    target = logs_dir(base_dir) / safe_name
    if not target.is_file():
        return ""
    lines: deque[str] = deque(maxlen=max(1, int(max_lines)))
    with target.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            lines.append(line.rstrip("\r\n"))
    return "\n".join(lines)
