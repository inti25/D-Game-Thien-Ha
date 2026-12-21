"""Kho lưu trữ danh bạ tài khoản (`gui_settings.json`, không lưu mật khẩu hay cookie)."""

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
from typing import Any, Optional

from .paths import atomic_write_text, settings_path

ACCOUNT_REGISTRY_VERSION = 1


@dataclass
class AccountEntry:
    username: str
    server_id: str = "S1"
    proxy: str = ""
    proxy_user: str = ""
    proxy_pass: str = ""
    base_url: str = "https://play.dgamethienha.xyz"

    def __post_init__(self) -> None:
        self.username = str(self.username or "").strip()
        self.server_id = str(self.server_id or "S1").strip().upper()
        self.proxy = str(self.proxy or "").strip()
        self.proxy_user = str(self.proxy_user or "").strip()
        self.proxy_pass = str(self.proxy_pass or "")
        self.base_url = str(self.base_url or "https://play.dgamethienha.xyz").rstrip("/")

    @property
    def canonical_key(self) -> str:
        return f"{self.username} @ {self.server_id}"

    def is_valid(self) -> bool:
        return bool(self.username and self.server_id)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> Optional["AccountEntry"]:
        if not isinstance(data, dict):
            return None
        entry = cls(
            username=str(data.get("username") or ""),
            server_id=str(data.get("server_id") or "S1"),
            proxy=str(data.get("proxy") or ""),
            proxy_user=str(data.get("proxy_user") or ""),
            proxy_pass=str(data.get("proxy_pass") or ""),
            base_url=str(data.get("base_url") or "https://play.dgamethienha.xyz"),
        )
        return entry if entry.is_valid() else None


@dataclass
class AccountRegistry:
    version: int = ACCOUNT_REGISTRY_VERSION
    last_account: str = ""
    accounts: dict[str, AccountEntry] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        valid = {k: v.to_dict() for k, v in self.accounts.items() if v.is_valid()}
        last = self.last_account if self.last_account in valid else next(iter(valid.keys()), "")
        return {"version": self.version, "last_account": last, "accounts": valid}

    @classmethod
    def from_dict(cls, data: Any) -> "AccountRegistry":
        if not isinstance(data, dict):
            return cls()
        accounts: dict[str, AccountEntry] = {}
        raw = data.get("accounts")
        if isinstance(raw, dict):
            for key, item in raw.items():
                entry = AccountEntry.from_dict(item)
                if entry is not None:
                    accounts[str(key)] = entry
        last = str(data.get("last_account") or "")
        if last not in accounts:
            last = next(iter(accounts.keys()), "")
        return cls(version=ACCOUNT_REGISTRY_VERSION, last_account=last, accounts=accounts)


class AccountRegistryStore:
    def __init__(self, base_dir: Optional[Path] = None):
        self.path = settings_path(base_dir)

    def load(self) -> AccountRegistry:
        if not self.path.is_file():
            return AccountRegistry()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return AccountRegistry()
        return AccountRegistry.from_dict(data)

    def save(self, registry: AccountRegistry) -> Path:
        atomic_write_text(self.path, json.dumps(registry.to_dict(), ensure_ascii=False, indent=2))
        return self.path
