"""Lõi điều phối Headless (AccountSession & WorkspaceManager) dùng chung cho CLI, Web và GUI."""

from collections import deque
from pathlib import Path
import threading
import time
from typing import Any, Optional

import requests

from .accounts import AccountEntry, AccountRegistry, AccountRegistryStore
from .auth import (
    LoginError,
    SessionInfo,
    TurnstileRequiredError,
    apply_proxy_to_session,
    login_with_connect_token,
    login_with_cookie,
    login_with_credentials,
)
from .catalog import (
    BUILDING_LABELS,
    CAMPAIGN_CATALOG,
    DEFAULT_BASE_URL,
    FORMATIONS,
    TACTICS,
    TECH_LABELS,
)
from .engine import AutomationEngine
from .gateway import DThienHaGateway, GatewayError
from .logger import setup_logger
from .profile import Profile, ProfileStore
from .tasks.building import BuildingTask
from .tasks.research import ResearchTask
from .tasks.thao_phat import ThaoPhatTask, determine_campaign_phase, get_active_campaign_runs
from .tasks.base import is_army_combat_ready, now_ms_from_state

TASK_IDS = ("building", "research", "thaophat")


class AccountSession:
    def __init__(self, entry: AccountEntry, *, base_dir: Optional[Path] = None):
        self.entry = entry
        self.base_dir = base_dir
        self.key = entry.canonical_key
        self.logger = setup_logger(f"dthienha.acc.{entry.username}", account_key=self.key, base_dir=base_dir)
        self.session: Optional[requests.Session] = None
        self.session_info: Optional[SessionInfo] = None
        self.gateway: Optional[DThienHaGateway] = None
        self.logged_in: bool = False
        self.last_error: str = ""
        self.last_state: Optional[dict[str, Any]] = None

        self.profile_store = ProfileStore(entry.username, entry.server_id, base_dir=base_dir)
        self.profile: Profile = self.profile_store.load()

        self._log_lock = threading.Lock()
        self._logs: deque[dict[str, Any]] = deque(maxlen=500)
        self._log_seq = 0
        self.engine = AutomationEngine(log_cb=self._on_task_log, status_cb=self._on_task_status)

    def _append_log(self, channel: str, message: str) -> None:
        with self._log_lock:
            self._log_seq += 1
            self._logs.append(
                {
                    "seq": self._log_seq,
                    "ts": time.strftime("%H:%M:%S"),
                    "channel": channel,
                    "message": str(message),
                }
            )
        self.logger.info(f"[{channel}] {message}")

    def _on_task_log(self, task_id: str, msg: str) -> None:
        self._append_log(task_id, msg)

    def _on_task_status(self, task_id: str, status: str) -> None:
        self._append_log("system", f"Trạng thái {task_id}: {status}")

    def get_logs(self, *, channel: Optional[str] = None, limit: int = 200) -> list[dict[str, Any]]:
        with self._log_lock:
            items = list(self._logs)
        if channel:
            items = [i for i in items if i["channel"] == channel]
        return items[-max(1, int(limit)) :]

    def clear_logs(self) -> None:
        with self._log_lock:
            self._logs.clear()

    def _new_http_session(self) -> requests.Session:
        sess = requests.Session()
        if self.entry.proxy:
            apply_proxy_to_session(sess, self.entry.proxy, self.entry.proxy_user, self.entry.proxy_pass)
        return sess

    def _finalize_login(self, sess: requests.Session, info: SessionInfo) -> SessionInfo:
        self.session = sess
        self.session_info = info
        self.gateway = DThienHaGateway(sess, info.user_id, base_url=self.entry.base_url)
        self.logged_in = True
        self.last_error = ""
        self._append_log("system", f"Đã đăng nhập: {info.login or self.entry.username} (id={info.user_id}, server={self.entry.server_id}).")
        return info

    def login(
        self,
        *,
        cookie: str = "",
        connect_url: str = "",
        password: str = "",
        captcha_token: str = "",
    ) -> SessionInfo:
        sess = self._new_http_session()
        try:
            if cookie.strip():
                info = login_with_cookie(
                    sess,
                    cookie,
                    base_url=self.entry.base_url,
                    server_id=self.entry.server_id,
                )
            elif connect_url.strip():
                info = login_with_connect_token(
                    sess,
                    connect_url,
                    base_url=self.entry.base_url,
                    server_id=self.entry.server_id,
                )
            elif password:
                info = login_with_credentials(
                    sess,
                    self.entry.username,
                    password,
                    server_id=self.entry.server_id,
                    captcha_token=captcha_token or None,
                    base_url=self.entry.base_url,
                )
            else:
                raise LoginError("Vui lòng nhập Cookie, Connect URL (64-hex), hoặc mật khẩu.")
        except (LoginError, TurnstileRequiredError) as exc:
            self.last_error = str(exc)
            raise
        return self._finalize_login(sess, info)

    def logout(self) -> None:
        self.engine.stop_all()
        self.logged_in = False
        self.gateway = None
        self.session = None
        self.session_info = None
        self.last_state = None
        self._append_log("system", "Đã đăng xuất phiên.")

    def save_profile(self, profile: Optional[Profile] = None) -> Profile:
        if profile is not None:
            self.profile = profile
        self.profile_store.save(self.profile)
        return self.profile

    def fetch_state(self, city_id: Optional[str] = None, *, full_sync: bool = False) -> dict[str, Any]:
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Tài khoản chưa đăng nhập.")
        state = self.gateway.get_state(city_id=city_id or None, full_sync=full_sync)
        self.last_state = state
        return state

    def summarize_state(self, city_id: Optional[str] = None) -> dict[str, Any]:
        state = self.fetch_state(city_id=city_id)
        city = state.get("city") or {}
        resources = state.get("resources") or {}
        services = state.get("services") or {}
        military = services.get("military") or {}
        missions = services.get("missions") or {}
        now_ms = now_ms_from_state(state)

        cities = [
            {
                "id": str(c.get("id") or ""),
                "title": str(c.get("title") or c.get("id") or ""),
                "level": int(c.get("level") or 1),
                "main": bool(c.get("main", True)),
            }
            for c in DThienHaGateway.list_cities(state)
        ]

        buildings = [
            {
                "type": str(b.get("type") or ""),
                "label": BUILDING_LABELS.get(str(b.get("type") or ""), str(b.get("type") or "")),
                "copy": int(b.get("copy") or 1),
                "level": int(b.get("level") or 0),
                "upgrade_reason": str((b.get("upgrade") or {}).get("reason") or ""),
                "upgrade_target": (b.get("upgrade") or {}).get("target"),
                "queueable": bool((b.get("upgrade") or {}).get("queueable")),
            }
            for b in (city.get("buildings") or [])
        ]

        tech_map = services.get("technology") or {}
        learned_map = services.get("learned") or {}
        technologies = [
            {
                "subject": subj,
                "label": label,
                "level": int(tech_map.get(subj, 0) or 0),
                "learned": int(learned_map.get(subj, tech_map.get(subj, 0)) or 0),
            }
            for subj, label in TECH_LABELS.items()
        ]

        armies = [
            {
                "id": str(a.get("id") or ""),
                "officerTitle": str(a.get("officerTitle") or ""),
                "units": int(a.get("units") or 0),
                "morale": round(float(a.get("morale") or 0)),
                "status": str(a.get("status") or ""),
                "ready": is_army_combat_ready(a),
            }
            for a in (military.get("armies") or [])
            if isinstance(a, dict)
        ]

        camps = missions.get("camps") or {}
        campaigns = []
        for cid, meta in CAMPAIGN_CATALOG.items():
            info = camps.get(cid) if isinstance(camps.get(cid), dict) else {}
            campaigns.append(
                {
                    "id": cid,
                    "title": meta["title"],
                    "cleared": int(info.get("cleared") or 0),
                    "unlocked": bool(info.get("unlocked", cid == "grass-bandits")),
                }
            )

        active_runs = [
            {
                "command": str(r.get("command") or ""),
                "camp": str(r.get("camp") or ""),
                "level": int(r.get("level") or 0),
                "phase": determine_campaign_phase(r, now_ms),
            }
            for r in get_active_campaign_runs(missions)
        ]

        return {
            "city": {
                "id": str(city.get("id") or ""),
                "title": str(city.get("title") or ""),
                "level": int(city.get("level") or 1),
                "main": city.get("main") is not False,
                "anger": float(((city.get("survival") or {}).get("anger")) or 0),
                "available_pop": int(city.get("available") or 0),
                "works": list(city.get("works") or []),
                "queued": list(city.get("queued") or []),
            },
            "cities": cities,
            "resources": {
                "grain": resources.get("grain", 0),
                "wood": resources.get("wood", 0),
                "stone": resources.get("stone", 0),
                "iron": resources.get("iron", 0),
                "gold": resources.get("gold", 0),
            },
            "coin": int((((state.get("lord") or {}).get("funds")) or {}).get("coin") or (state.get("lord") or {}).get("coin") or 0),
            "buildings": buildings,
            "technologies": technologies,
            "research_active": list(services.get("research") or []),
            "research_slots": int(services.get("researchSlots") or 1),
            "armies": armies,
            "campaigns": campaigns,
            "active_runs": active_runs,
        }

    def start_task(self, task_id: str) -> bool:
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi khởi chạy tác vụ.")
        if task_id not in TASK_IDS:
            raise ValueError(f"Tác vụ không hợp lệ: {task_id}")

        if task_id == "building":
            bp = self.profile.building
            tasks: list[BuildingTask] = []
            for cid, cfg in bp.cities.items():
                if cfg.enabled and cfg.plans:
                    tasks.append(
                        BuildingTask(
                            self.gateway,
                            cid,
                            cfg.plans,
                            even_upgrade=bp.even_upgrade,
                            use_queue=bp.use_queue,
                            auto_speedup=bp.auto_speedup,
                            speedup_mode=bp.speedup_mode,
                            speedup_min_seconds=bp.speedup_min_seconds,
                            speedup_min_coin=bp.speedup_min_coin,
                            auto_build_pass=bp.auto_build_pass,
                            auto_civic_aid=bp.auto_civic_aid,
                            civic_aid_id=bp.civic_aid_id,
                            civic_aid_anger_threshold=bp.civic_aid_anger_threshold,
                            notify=lambda m: self._append_log("building", m),
                        )
                    )
            if not tasks:
                raise ValueError("Chưa có quy hoạch công trình nào được bật.")
            return self.engine.start("building", tasks if len(tasks) > 1 else tasks[0], interval=bp.interval_seconds)

        if task_id == "research":
            rp = self.profile.research
            if not any(p.enabled for p in rp.plans):
                raise ValueError("Chưa có khoa kỹ nào trong quy hoạch nghiên cứu.")
            task = ResearchTask(
                self.gateway,
                rp.city_id,
                rp.plans,
                even_research=rp.even_research,
                use_queue=rp.use_queue,
                notify=lambda m: self._append_log("research", m),
            )
            return self.engine.start("research", task, interval=rp.interval_seconds)

        tp = self.profile.thao_phat
        task_tp = ThaoPhatTask(
            self.gateway,
            tp.city_id,
            camp_id=tp.camp_id,
            stage_mode=tp.stage_mode,
            stage_level=tp.stage_level,
            army_ids=tp.army_ids,
            formation=tp.formation,
            tactic=tp.tactic,
            plan=tp.plan,
            retreat_below=tp.retreat_below,
            min_morale=tp.min_morale,
            auto_train_morale=tp.auto_train_morale,
            train_morale_goal=tp.train_morale_goal,
            auto_counter_formation=tp.auto_counter_formation,
            use_advisor_plan=tp.use_advisor_plan,
            auto_recruit=tp.auto_recruit,
            recruit_unit_id=tp.recruit_unit_id,
            recruit_target_count=tp.recruit_target_count,
            max_runs=tp.max_runs,
            notify=lambda m: self._append_log("thaophat", m),
        )
        return self.engine.start("thaophat", task_tp, interval=tp.interval_seconds)

    def stop_task(self, task_id: str) -> bool:
        return self.engine.stop(task_id)

    def stop_all(self) -> None:
        self.engine.stop_all()

    def to_summary(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "username": self.entry.username,
            "server_id": self.entry.server_id,
            "base_url": self.entry.base_url,
            "proxy": self.entry.proxy,
            "logged_in": self.logged_in,
            "user_id": self.session_info.user_id if self.session_info else "",
            "last_error": self.last_error,
            "tasks": self.engine.snapshot_statuses(list(TASK_IDS)),
        }


class WorkspaceManager:
    """Quản lý tập trung nhiều tài khoản D-Game: Thiên Hạ."""

    def __init__(self, base_dir: Optional[Path] = None):
        self.base_dir = base_dir
        self._lock = threading.RLock()
        self.registry_store = AccountRegistryStore(base_dir=base_dir)
        self.registry: AccountRegistry = self.registry_store.load()
        self.sessions: dict[str, AccountSession] = {}
        for key, entry in self.registry.accounts.items():
            self.sessions[key] = AccountSession(entry, base_dir=base_dir)

    def list_accounts(self) -> list[dict[str, Any]]:
        with self._lock:
            return [sess.to_summary() for sess in self.sessions.values()]

    def get_session(self, key: str) -> Optional[AccountSession]:
        with self._lock:
            return self.sessions.get(key)

    def upsert_account(
        self,
        username: str,
        server_id: str = "S1",
        *,
        proxy: str = "",
        proxy_user: str = "",
        proxy_pass: str = "",
        base_url: str = DEFAULT_BASE_URL,
    ) -> AccountSession:
        entry = AccountEntry(
            username=username,
            server_id=server_id,
            proxy=proxy,
            proxy_user=proxy_user,
            proxy_pass=proxy_pass,
            base_url=base_url,
        )
        if not entry.is_valid():
            raise ValueError("Username và server_id không được để trống.")
        key = entry.canonical_key
        with self._lock:
            existing = self.sessions.get(key)
            if existing is not None:
                existing.entry = entry
                sess = existing
            else:
                sess = AccountSession(entry, base_dir=self.base_dir)
                self.sessions[key] = sess
            self.registry.accounts[key] = entry
            self.registry.last_account = key
            self.registry_store.save(self.registry)
            return sess

    def remove_account(self, key: str) -> bool:
        with self._lock:
            sess = self.sessions.pop(key, None)
            if sess is None:
                return False
            sess.logout()
            self.registry.accounts.pop(key, None)
            if self.registry.last_account == key:
                self.registry.last_account = next(iter(self.registry.accounts.keys()), "")
            self.registry_store.save(self.registry)
            return True

    def stop_all(self) -> None:
        with self._lock:
            sessions = list(self.sessions.values())
        for sess in sessions:
            sess.stop_all()

    @staticmethod
    def catalogs() -> dict[str, Any]:
        return {
            "buildings": BUILDING_LABELS,
            "technologies": TECH_LABELS,
            "campaigns": {k: v["title"] for k, v in CAMPAIGN_CATALOG.items()},
            "formations": FORMATIONS,
            "tactics": TACTICS,
        }
