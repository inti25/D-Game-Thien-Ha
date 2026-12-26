"""Lõi điều phối Headless (AccountSession & WorkspaceManager) dùng chung cho CLI, Web và GUI."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import threading
import time
from typing import Any, Callable, Optional
import uuid

import requests

from .accounts import AccountEntry, AccountRegistry, AccountRegistryStore
from .arena import ArenaTask, lineups_equal, summarize_arena_state
from .auth import (
    LoginError,
    SessionInfo,
    TurnstileRequiredError,
    apply_proxy_to_session,
    ensure_gameplay_session,
    fetch_account_me,
    format_cookie_header,
    get_current_session_expiry_ms,
    install_response_cookie_hook,
    login_with_connect_token,
    login_with_cookie,
    login_with_credentials,
    parse_cookie_header,
    renew_gameplay_session,
    watch_session,
)
from .battle import (
    BattleMonitorTask,
    BattleTacticsConfig,
    OrderGuard,
    apply_manual_formation,
    determine_campaign_phase,
    extract_capture_context,
    get_active_campaign_runs,
    retreat_battle,
    summarize_battle_snapshot,
)
from .browser_login import (
    AccountMismatchError,
    BrowserLoginCancelledError,
    BrowserLoginResult,
    login_via_browser,
)
from .catalog import (
    ADVISOR_PLAN_OPTIONS,
    ARENA_ADVISOR_PLANS,
    ARENA_DEFAULT_PLAN_OPTIONS,
    ARENA_FORMATIONS,
    ARENA_GEARS,
    ARENA_LIVE_STATUS_LABELS,
    ARENA_MAIN_GEAR_TYPE,
    ARENA_MAX_PLAYERS,
    ARENA_MAX_ROUNDS,
    ARENA_MAX_TROOPS,
    ARENA_PHASE_LABELS,
    ARENA_SESSIONS,
    ARENA_TACTICS,
    ARENA_TROOP_KINDS,
    ARMY_DEFAULT_PLAN_OPTIONS,
    ARMY_FORMATIONS,
    ARMY_RETREAT_OPTIONS,
    ARMY_TACTICS,
    BATTLE_PHASE_LABELS,
    BUILDING_LABELS,
    CAMPAIGN_CATALOG,
    CAMPAIGN_LABELS,
    CIVIC_AID_LABELS,
    DEFAULT_BASE_URL,
    DEFAULT_GOI_MAN_AVOID_OTHER_RADIUS,
    DEFAULT_GOI_MAN_NEAR_RADIUS,
    FORMATIONS,
    GEAR_CATALOG,
    GEAR_ORDER,
    GOI_MAN_AVOID_MIN_CITY_LEVEL,
    LOG_CHANNEL_LABELS,
    MAN_CATALOG,
    MAN_LABELS,
    MAN_ORDER,
    MAN_TOKENS,
    MAN_TOKEN_ORDER,
    MAX_CAMPAIGN_ARMIES,
    MAX_GOI_MAN_AVOID_OTHER_RADIUS,
    MAX_GOI_MAN_NEAR_RADIUS,
    MIN_GOI_MAN_AVOID_OTHER_RADIUS,
    MIN_GOI_MAN_NEAR_RADIUS,
    REFILL_MODES,
    read_man_token_stock,
    SHARED_TROOP_ORDER,
    SPEED_BUILD_MODES,
    STAGE_MODES,
    TACTICS,
    TARGET_MODES,
    TASK_LABELS,
    TECH_LABELS,
    TRAIN_MORALE_GOALS,
    TROOP_KINDS,
    TROOP_LOAD_WEIGHT,
    TROOP_MAIN_GEAR_TYPE,
    TROOP_ORDER,
    TUTORIAL_CONFLICT_TASKS,
    WORKSHOP_LABELS,
    calc_craft_max_affordable,
    calc_craft_quote,
    is_gear_unlocked,
)
from .engine import AutomationEngine, TaskStatus
from .gateway import DThienHaGateway, GatewayError, SessionExpiredError
from .logger import setup_logger
from .military import (
    balance_selected_squads,
    equip_army_gear,
    parse_officer_injury,
    recruit_troops,
    refill_selected_squads,
    release_army,
    save_army,
    summarize_military_state,
    train_army_morale,
    transfer_troops,
)
from .paths import browser_profile_dir, ephemeral_browser_profile_dir, safe_filename_part
from .profile import (
    BuildingCityConfig,
    CraftCityConfig,
    Profile,
    ProfileStore,
    merge_binh_man_bases,
    merge_city_building_plans,
    merge_city_craft_plans,
    merge_goi_man_bases,
    merge_research_plans,
    normalize_shared_targets,
)
from .session_store import SessionCookieStore
from .task_state_store import TaskStateStore
from .tasks.binh_man import (
    BinhManTask,
    FestivalQuotaTracker,
    ManMapScanner,
    TargetLockRegistry,
    claim_ready_man_emblems,
    normalize_friendly_logins,
    scan_man_sites_for_base,
    summarize_festival_status,
)
from .tasks.goi_man import (
    GoiManTask,
    scan_goi_man_sites_for_base,
)
from .tasks.building import BuildingTask
from .tasks.craft import (
    CraftTask,
    build_craft_tasks,
    cancel_craft_job,
    collect_city_gear_state,
    start_craft_order,
)
from .tasks.research import ResearchTask
from .tasks.thao_phat import ThaoPhatTask
from .tasks.tutorial import TutorialTask, summarize_tutorial_state
from .tasks.welfare import WelfareTask, summarize_festival_journey
from .tasks.base import is_army_combat_ready, now_ms_from_state

TASK_IDS = ("building", "research", "craft", "thaophat", "binhman", "goiman", "battle", "arena", "welfare", "tutorial")
RESUMABLE_TASK_IDS = tuple(tid for tid in TASK_IDS if tid != "welfare")
_VN_TZ = timezone(timedelta(hours=7))
_PROACTIVE_RENEW_COOLDOWN_S = 600.0


def _format_expiry_vn(ts_ms: Optional[int]) -> str:
    if not ts_ms or ts_ms <= 0:
        return ""
    try:
        dt = datetime.fromtimestamp(int(ts_ms) / 1000.0, tz=_VN_TZ)
        return dt.strftime("%d/%m %H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


@dataclass
class BrowserLoginJob:
    job_id: str
    target_key: str = ""
    state: str = "running"  # running | succeeded | failed | cancelled
    message: str = "Đang khởi tạo..."
    account_key: str = ""
    user_id: str = ""
    login: str = ""
    error: str = ""
    cancel_event: threading.Event = field(default_factory=threading.Event)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "target_key": self.target_key,
            "state": self.state,
            "message": self.message,
            "account_key": self.account_key,
            "user_id": self.user_id,
            "login": self.login,
            "error": self.error,
        }


class AccountSession:
    def __init__(
        self,
        entry: AccountEntry,
        *,
        base_dir: Optional[Path] = None,
        cookie_store: Optional[SessionCookieStore] = None,
        task_state_store: Optional[TaskStateStore] = None,
        event_cb: Optional[Callable[[str, str, dict[str, Any]], None]] = None,
        caller_lookup_cb: Optional[Callable[[str, str], tuple[Optional[DThienHaGateway], str, str]]] = None,
        helper_candidates_cb: Optional[Callable[[str, str], list[dict[str, Any]]]] = None,
        friendly_logins_cb: Optional[Callable[[str], frozenset[str]]] = None,
    ):
        self.entry = entry
        self.base_dir = base_dir
        self.cookie_store = cookie_store
        self.task_state_store = task_state_store
        self._event_cb = event_cb
        self._caller_lookup_cb = caller_lookup_cb
        self._helper_candidates_cb = helper_candidates_cb
        self._friendly_logins_cb = friendly_logins_cb
        self.key = entry.canonical_key
        self.logger = setup_logger(
            f"dthienha.acc.{safe_filename_part(self.key)}",
            account_key=self.key,
            base_dir=base_dir,
        )
        self.session: Optional[requests.Session] = None
        self.session_info: Optional[SessionInfo] = None
        self.gateway: Optional[DThienHaGateway] = None
        self.logged_in: bool = False
        self.session_expired: bool = False
        self.session_expires_at: Optional[int] = None
        self.last_renew_at: Optional[int] = None
        self.last_error: str = ""
        self.last_state: Optional[dict[str, Any]] = None

        self.profile_store = ProfileStore(entry.username, entry.server_id, base_dir=base_dir)
        self.profile: Profile = self.profile_store.load()

        self._log_lock = threading.Lock()
        self._logs: deque[dict[str, Any]] = deque(maxlen=500)
        self._log_seq = 0
        self._renew_lock = threading.RLock()
        self._session_gen: int = 0
        self._last_saved_cookie: str = ""
        self._last_proactive_renew_mono: Optional[float] = None
        self._last_renew_ok_mono: Optional[float] = None
        self._shutting_down: bool = False
        self._resume_tasks: list[str] = (
            self.task_state_store.load_tasks(self.key, allowed=RESUMABLE_TASK_IDS)
            if self.task_state_store is not None
            else []
        )
        self._expire_stop_thread: Optional[threading.Thread] = None
        self._keepalive_stop = threading.Event()
        self._keepalive_thread: Optional[threading.Thread] = None
        self.order_guard = OrderGuard()
        self.man_locks = TargetLockRegistry()
        self._man_scanner: Optional[ManMapScanner] = None
        self._festival_tracker: Optional[FestivalQuotaTracker] = None
        self._tutorial_waiting_reason: str = ""
        self._tutorial_summary: Optional[dict[str, Any]] = None
        self._festival_journey_summary: Optional[dict[str, Any]] = None
        self.engine = AutomationEngine(log_cb=self._on_task_log, status_cb=self._on_task_status)

    def _set_tutorial_waiting_reason(self, reason: str, *, force: bool = False) -> None:
        clean = str(reason or "").strip()
        with self._renew_lock:
            if not force and clean and not self.engine.is_running("tutorial"):
                return
            if clean == self._tutorial_waiting_reason:
                return
            self._tutorial_waiting_reason = clean
        self._emit("status_changed", self.to_summary())

    def _set_tutorial_progress(self, summary: dict[str, Any], *, emit: bool = True) -> None:
        if not isinstance(summary, dict):
            return
        clean = dict(summary)
        with self._renew_lock:
            if clean == self._tutorial_summary:
                return
            self._tutorial_summary = clean
        if emit:
            self._emit("status_changed", self.to_summary())

    def _set_festival_journey(self, summary: Optional[dict[str, Any]], *, emit: bool = True) -> None:
        if summary is not None and not isinstance(summary, dict):
            return
        clean = dict(summary) if summary is not None else None
        with self._renew_lock:
            if clean == self._festival_journey_summary:
                return
            self._festival_journey_summary = clean
        if emit:
            self._emit("status_changed", self.to_summary())

    def _shared_man_helpers(self) -> tuple[ManMapScanner, FestivalQuotaTracker]:
        """Trả cặp (ManMapScanner, FestivalQuotaTracker) dùng chung giữa Bình Man và Gọi Man."""
        if self.gateway is None:
            raise GatewayError("Chưa khởi tạo gateway.")
        if self._man_scanner is None or self._man_scanner.gateway is not self.gateway:
            self._man_scanner = ManMapScanner(self.gateway)
        if self._festival_tracker is None or self._festival_tracker.gateway is not self.gateway:
            self._festival_tracker = FestivalQuotaTracker(self.gateway)
        return self._man_scanner, self._festival_tracker

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        cb = self._event_cb
        if cb is None:
            return
        try:
            cb(self.key, event_type, payload)
        except Exception:
            pass

    def _append_log(self, channel: str, message: str) -> None:
        with self._log_lock:
            self._log_seq += 1
            entry = {
                "seq": self._log_seq,
                "ts": time.strftime("%H:%M:%S"),
                "channel": channel,
                "message": str(message),
            }
            self._logs.append(entry)
        self.logger.info(f"[{channel}] {message}")
        self._emit("log", entry)

    def _on_task_log(self, task_id: str, msg: str) -> None:
        self._append_log(task_id, msg)

    def _on_task_status(self, task_id: str, status: str) -> None:
        if status == TaskStatus.SESSION_EXPIRED and not self.session_expired:
            self._append_log("system", f"Trạng thái {task_id}: {status}")
            self._mark_session_expired("Phiên đăng nhập đã hết hạn.", replaced=False)
            return
        if status == TaskStatus.COMPLETED and task_id in RESUMABLE_TASK_IDS:
            self._remove_persisted_task(task_id)
        if task_id == "tutorial" and status in (TaskStatus.COMPLETED, TaskStatus.STOPPED):
            with self._renew_lock:
                self._tutorial_waiting_reason = ""
        if task_id == "welfare":
            return
        self._append_log("system", f"Trạng thái {task_id}: {status}")
        self._emit("status_changed", self.to_summary())

    def _record_persisted_task(self, task_id: str) -> None:
        if self.task_state_store is None or self._shutting_down or task_id not in RESUMABLE_TASK_IDS:
            return
        try:
            self.task_state_store.add_task(self.key, task_id)
        except OSError:
            pass

    def _remove_persisted_task(self, task_id: str) -> None:
        if self.task_state_store is None or self._shutting_down or task_id not in RESUMABLE_TASK_IDS:
            return
        try:
            self.task_state_store.remove_task(self.key, task_id)
        except OSError:
            pass

    def _save_persisted_tasks(self, task_ids: list[str]) -> None:
        if self.task_state_store is None or self._shutting_down:
            return
        try:
            self.task_state_store.save_tasks(self.key, task_ids, allowed=RESUMABLE_TASK_IDS)
        except OSError:
            pass

    def _clear_persisted_tasks(self) -> None:
        if self.task_state_store is None:
            return
        try:
            self.task_state_store.delete_account(self.key)
        except OSError:
            pass

    def get_logs(self, *, channel: Optional[str] = None, limit: int = 200) -> list[dict[str, Any]]:
        with self._log_lock:
            items = list(self._logs)
        if channel:
            items = [i for i in items if i["channel"] == channel]
        return items[-max(1, int(limit)) :]

    def clear_logs(self, channel: Optional[str] = None) -> None:
        with self._log_lock:
            if not channel:
                self._logs.clear()
            else:
                kept = [item for item in self._logs if item.get("channel") != channel]
                self._logs.clear()
                self._logs.extend(kept)
        self._emit("logs_cleared", {"channel": channel or ""})

    def _new_http_session(self) -> requests.Session:
        sess = requests.Session()
        if self.entry.proxy:
            apply_proxy_to_session(sess, self.entry.proxy, self.entry.proxy_user, self.entry.proxy_pass)
        return sess

    def _persist_cookies(self, seed_cookie: str = "", *, expected_gen: Optional[int] = None) -> None:
        with self._renew_lock:
            if self.cookie_store is None or not self.logged_in or self.session is None:
                return
            if expected_gen is not None and self._session_gen != expected_gen:
                return
            merged: dict[str, str] = {}
            if seed_cookie:
                merged.update(parse_cookie_header(seed_cookie))
            elif self._last_saved_cookie:
                merged.update(parse_cookie_header(self._last_saved_cookie))
            try:
                jar_header = format_cookie_header(getattr(self.session, "cookies", None))
            except RuntimeError:
                jar_header = ""
            if jar_header:
                merged.update(parse_cookie_header(jar_header))
            final_cookie = format_cookie_header(merged)
            if not final_cookie or final_cookie == self._last_saved_cookie:
                return
            try:
                self.cookie_store.save_cookie(self.key, final_cookie)
                self._last_saved_cookie = final_cookie
            except OSError:
                pass

    def refresh_session_expiry(self) -> Optional[int]:
        with self._renew_lock:
            sess = self.session
            gen = self._session_gen
            if sess is None or not self.logged_in:
                return None
        try:
            exp_ms = get_current_session_expiry_ms(sess, base_url=self.entry.base_url, timeout=5.0)
        except Exception:
            return None
        with self._renew_lock:
            if self._session_gen != gen or not self.logged_in:
                return None
            if exp_ms:
                self.session_expires_at = exp_ms
            self._persist_cookies(expected_gen=gen)
            return exp_ms

    def _maybe_resume_tasks(self) -> None:
        with self._renew_lock:
            to_resume = list(self._resume_tasks)
            self._resume_tasks.clear()
            stop_t = self._expire_stop_thread
            self._expire_stop_thread = None
        if stop_t is not None and stop_t.is_alive() and stop_t is not threading.current_thread():
            stop_t.join(timeout=3.0)
        if not to_resume:
            return
        if not self.profile.session.auto_resume_tasks:
            running_now = [tid for tid in RESUMABLE_TASK_IDS if self.engine.is_running(tid)]
            self._save_persisted_tasks(running_now)
            return
        resumed_ids: list[str] = []
        resumed: list[str] = []
        # Ưu tiên khởi chạy tutorial trước để tránh bật rồi tắt ngay các tác vụ xung đột
        ordered = (["tutorial"] + [t for t in to_resume if t != "tutorial"]) if "tutorial" in to_resume else to_resume
        for tid in ordered:
            if tid in TUTORIAL_CONFLICT_TASKS and self.engine.is_running("tutorial"):
                continue
            try:
                if self.start_task(tid):
                    resumed_ids.append(tid)
                    resumed.append(TASK_LABELS.get(tid, tid))
            except (ValueError, GatewayError) as exc:
                self._append_log("system", f"Không tự chạy lại tác vụ '{tid}': {exc}")
        final_ids = [tid for tid in RESUMABLE_TASK_IDS if tid in resumed_ids or self.engine.is_running(tid)]
        self._save_persisted_tasks(final_ids)
        if resumed:
            self._append_log("system", f"▶️ Đã tự chạy lại các tác vụ: {', '.join(resumed)}.")

    def renew_session(
        self,
        *,
        force_reenter: bool = True,
        reason: str = "",
        mark_expired_on_auth_error: bool = True,
    ) -> dict[str, Any]:
        with self._renew_lock:
            sess_obj = self.session
            gen = self._session_gen
            was_expired = self.session_expired
            if sess_obj is None:
                raise LoginError("Chưa có phiên đăng nhập để gia hạn. Vui lòng đăng nhập lại.")
            try:
                info = renew_gameplay_session(
                    sess_obj,
                    base_url=self.entry.base_url,
                    server_id=self.entry.server_id,
                    force_reenter=force_reenter,
                )
            except LoginError as exc:
                if (
                    mark_expired_on_auth_error
                    and self._session_gen == gen
                    and (exc.code in ("SESSION_REPLACED", "SESSION_EXPIRED") or exc.status == 401)
                ):
                    self._mark_session_expired(str(exc), replaced=(exc.code == "SESSION_REPLACED"))
                raise
            if self._session_gen != gen or self.session is not sess_obj:
                raise LoginError("Phiên đã đăng xuất.")
            self.session_info = info
            if self.gateway is not None:
                if info.user_id and info.user_id != self.gateway.account_id:
                    self.gateway.set_account(info.user_id)
                else:
                    self.gateway.clear_sync_cache()
            else:
                self.gateway = DThienHaGateway(
                    sess_obj,
                    info.user_id,
                    base_url=self.entry.base_url,
                    on_cookies_updated=self._persist_cookies,
                    on_session_expired=self._on_gateway_session_expired,
                    is_session_expired=lambda: self.session_expired,
                )
            self.logged_in = True
            self.session_expired = False
            self._shutting_down = False
            self.last_error = ""
            self.last_renew_at = int(time.time() * 1000)
            self._last_renew_ok_mono = time.monotonic()
            self._persist_cookies(expected_gen=gen)
            self.refresh_session_expiry()
            self._start_keepalive()
            suffix = f" ({reason})" if reason else ""
            exp_txt = _format_expiry_vn(self.session_expires_at)
            exp_suffix = f" · Hạn mới: {exp_txt}" if exp_txt else ""
            self._append_log("system", f"🔄 Đã gia hạn phiên thành công{suffix}{exp_suffix}.")
            summary = self.to_summary()
        if was_expired:
            self._maybe_resume_tasks()
            self.sync_welfare_task(initial_delay=self.profile.welfare.interval_seconds)
            summary = self.to_summary()
        self._emit("status_changed", summary)
        return {"ok": True, "account": summary}

    def _mark_session_expired(self, message: str, *, replaced: bool = False) -> None:
        with self._renew_lock:
            statuses = self.engine.snapshot_statuses(list(TASK_IDS))
            all_running = [tid for tid, st in statuses.items() if st.get("running")]
            resumable = [tid for tid in all_running if tid != "welfare"]
            for tid in resumable:
                if tid not in self._resume_tasks:
                    self._resume_tasks.append(tid)
            persisted_snapshot = list(self._resume_tasks)
            self._save_persisted_tasks(persisted_snapshot)
            already = self.session_expired
            self.session_expired = True
            self.last_error = message
            self._keepalive_stop.set()
            if all_running and (self._expire_stop_thread is None or not self._expire_stop_thread.is_alive()):
                stop_t = threading.Thread(
                    target=self.engine.stop_all,
                    name=f"dth-expire-stop-{self.entry.username}-{self.entry.server_id}",
                    daemon=True,
                )
                self._expire_stop_thread = stop_t
                stop_t.start()
        if not already:
            if replaced:
                self._append_log(
                    "system",
                    f"🟠 Phiên bị thay thế bởi thiết bị khác ({message}). Đã dừng an toàn — vui lòng đăng nhập lại.",
                )
            else:
                self._append_log(
                    "system",
                    f"🟠 Hết hạn phiên ({message}). Đã ghi nhớ {len(self._resume_tasks)} tác vụ — đăng nhập lại để tự chạy tiếp.",
                )
            self._emit("status_changed", self.to_summary())

    def _on_gateway_session_expired(self, exc: SessionExpiredError) -> bool:
        if exc.code == "SESSION_REPLACED":
            self._mark_session_expired(str(exc), replaced=True)
            return False
        with self._renew_lock:
            if self.session_expired or not self.logged_in or self.session is None:
                return False
            if not self.profile.session.auto_renew:
                self._mark_session_expired(str(exc), replaced=False)
                return False
            if self._last_renew_ok_mono is not None and (time.monotonic() - self._last_renew_ok_mono) < 5.0:
                return True
            try:
                self.renew_session(
                    force_reenter=True,
                    reason="tự phục hồi lỗi 401/403",
                    mark_expired_on_auth_error=False,
                )
                return True
            except (LoginError, GatewayError) as r_exc:
                is_replaced = isinstance(r_exc, LoginError) and r_exc.code == "SESSION_REPLACED"
                msg = str(r_exc) if is_replaced else f"{exc} (tự gia hạn thất bại: {r_exc})"
                self._mark_session_expired(msg, replaced=is_replaced)
                return False

    def _keepalive_step(self) -> str:
        with self._renew_lock:
            if not self.logged_in or self.session_expired or self.session is None:
                return "skipped"
            if not self.profile.session.auto_renew:
                return "skipped"
            sess = self.session
            gen = self._session_gen
        try:
            info = fetch_account_me(
                sess,
                base_url=self.entry.base_url,
                server_id=self.entry.server_id,
                timeout=15.0,
            )
            self._persist_cookies(expected_gen=gen)
        except LoginError as exc:
            low = str(exc).lower()
            is_replaced = exc.code == "SESSION_REPLACED" or (
                not exc.code and ("thiết bị khác" in low or "replaced" in low)
            )
            if is_replaced:
                self._mark_session_expired(str(exc), replaced=True)
                return "expired"
            if exc.status == 401 or exc.code == "SESSION_EXPIRED":
                ok = self._on_gateway_session_expired(
                    SessionExpiredError(str(exc), status=exc.status, code=exc.code)
                )
                return "recovered" if ok else "expired"
            return "error"
        except Exception:
            return "error"

        session_notice = str(info.raw.get("sessionNotice") or "").strip() if isinstance(info.raw, dict) else ""
        if not info.user_id:
            if session_notice:
                self._mark_session_expired(session_notice, replaced=True)
            else:
                self._mark_session_expired("Máy chủ trò chơi báo phiên đăng nhập đã hết hạn.", replaced=False)
            return "expired"
        if not info.play:
            if session_notice:
                self._mark_session_expired(session_notice, replaced=True)
                return "expired"
            ok = self._on_gateway_session_expired(
                SessionExpiredError(
                    "Phiên gameplay trên máy chủ trò chơi đã kết thúc.",
                    status=401,
                    code="SESSION_EXPIRED",
                )
            )
            return "recovered" if ok else "expired"
        return "ok"

    def _start_keepalive(self) -> None:
        self._stop_keepalive(wait=False)
        self._keepalive_stop = threading.Event()
        stop_ev = self._keepalive_stop

        def _loop() -> None:
            while not stop_ev.is_set():
                interval = max(30, int(self.profile.session.keepalive_interval_seconds or 300))
                if stop_ev.wait(timeout=interval):
                    break
                if stop_ev.is_set():
                    break
                self._keepalive_step()

        t = threading.Thread(
            target=_loop,
            name=f"dth-keepalive-{self.entry.username}-{self.entry.server_id}",
            daemon=True,
        )
        self._keepalive_thread = t
        t.start()

    def _stop_keepalive(self, *, wait: bool = False) -> None:
        self._keepalive_stop.set()
        t = self._keepalive_thread
        if wait and t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.0)
        self._keepalive_thread = None

    def _verify_account_identity(self, info: SessionInfo) -> None:
        expected_clean = self.entry.username.strip().lower()
        actual_clean = str(info.login or "").strip().lower()
        if expected_clean and actual_clean and actual_clean != expected_clean:
            raise AccountMismatchError(
                f"Phiên đăng nhập thuộc tài khoản '{info.login}', không khớp với '{self.entry.username}'."
            )

    def _finalize_login(
        self,
        sess: requests.Session,
        info: SessionInfo,
        *,
        seed_cookie: str = "",
        expected_start_gen: Optional[int] = None,
    ) -> Optional[SessionInfo]:
        with self._renew_lock:
            if expected_start_gen is not None and self._session_gen != expected_start_gen:
                try:
                    sess.close()
                except Exception:
                    pass
                return None
            self._session_gen += 1
            gen = self._session_gen
            self.session = sess
            self.session_info = info
            self.gateway = DThienHaGateway(
                sess,
                info.user_id,
                base_url=self.entry.base_url,
                on_cookies_updated=self._persist_cookies,
                on_session_expired=self._on_gateway_session_expired,
                is_session_expired=lambda: self.session_expired,
            )
            self.logged_in = True
            self.session_expired = False
            self._shutting_down = False
            self.last_error = ""
            self._last_saved_cookie = ""
            self._last_proactive_renew_mono = None
            self._last_renew_ok_mono = None
            install_response_cookie_hook(
                sess,
                base_url=self.entry.base_url,
                on_cookies_updated=self._persist_cookies,
            )
            self._persist_cookies(seed_cookie=seed_cookie, expected_gen=gen)
        self.refresh_session_expiry()
        self._start_keepalive()
        exp_txt = _format_expiry_vn(self.session_expires_at)
        exp_suffix = f", hết hạn {exp_txt}" if exp_txt else ""
        self._append_log("system", f"Đã đăng nhập: {info.login or self.entry.username} (id={info.user_id}, server={self.entry.server_id}{exp_suffix}).")
        self._maybe_resume_tasks()
        if self.engine.is_running("welfare"):
            self.engine.stop("welfare", timeout=2.0)
        self.sync_welfare_task(initial_delay=self.profile.welfare.interval_seconds)
        self._emit("status_changed", self.to_summary())
        return info

    def login(
        self,
        *,
        cookie: str = "",
        connect_url: str = "",
        password: str = "",
        captcha_token: str = "",
        _expected_start_gen: Optional[int] = None,
    ) -> Optional[SessionInfo]:
        sess = self._new_http_session()
        seed_cookie = ""
        try:
            if cookie.strip():
                seed_cookie = cookie.strip()
                info = login_with_cookie(
                    sess,
                    seed_cookie,
                    base_url=self.entry.base_url,
                    server_id=self.entry.server_id,
                )
                self._verify_account_identity(info)
                if not info.play:
                    info = ensure_gameplay_session(
                        sess,
                        info,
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
                self._verify_account_identity(info)
            elif password:
                info = login_with_credentials(
                    sess,
                    self.entry.username,
                    password,
                    server_id=self.entry.server_id,
                    captcha_token=captcha_token or None,
                    base_url=self.entry.base_url,
                )
                self._verify_account_identity(info)
            else:
                raise LoginError("Vui lòng nhập Cookie, Connect URL (64-hex), hoặc mật khẩu.")
        except (LoginError, TurnstileRequiredError) as exc:
            try:
                sess.close()
            except Exception:
                pass
            if _expected_start_gen is None or self._session_gen == _expected_start_gen:
                self.last_error = str(exc)
            raise
        except Exception:
            try:
                sess.close()
            except Exception:
                pass
            raise
        return self._finalize_login(
            sess,
            info,
            seed_cookie=seed_cookie,
            expected_start_gen=_expected_start_gen,
        )

    def login_with_browser(
        self,
        *,
        browser_path: Optional[str] = None,
        timeout_seconds: float = 300.0,
        cancel_event: Optional[threading.Event] = None,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> SessionInfo:
        pdir = browser_profile_dir(self.entry.username, self.entry.server_id, base=self.base_dir)
        res = login_via_browser(
            base_url=self.entry.base_url,
            server_id=self.entry.server_id,
            expected_username=self.entry.username,
            profile_dir=pdir,
            proxy=self.entry.proxy,
            proxy_user=self.entry.proxy_user,
            proxy_pass=self.entry.proxy_pass,
            browser_path=browser_path,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            on_status=on_status,
        )
        return self.login(cookie=res.cookie_header)

    def restore_saved_session(self) -> Optional[SessionInfo]:
        if self.cookie_store is None:
            return None
        with self._renew_lock:
            if self.logged_in and not self.session_expired:
                return self.session_info
            start_gen = self._session_gen
        saved = self.cookie_store.load_cookie(self.key)
        if not saved:
            return None
        try:
            info = self.login(cookie=saved, _expected_start_gen=start_gen)
            if info is None:
                return None
            self._append_log("system", "Đã tự động khôi phục phiên từ kho cục bộ.")
            return info
        except (LoginError, TurnstileRequiredError) as exc:
            if self._session_gen == start_gen:
                self.last_error = str(exc)
                self._append_log("system", f"Phiên đã lưu không còn hợp lệ ({exc}). Vui lòng đăng nhập lại.")
            return None

    def logout(self) -> None:
        with self._renew_lock:
            self._session_gen += 1
            self._stop_keepalive()
            self._resume_tasks.clear()
            self._clear_persisted_tasks()
            self._expire_stop_thread = None
            self.logged_in = False
            self.session_expired = False
            self.session_expires_at = None
            self.last_renew_at = None
            self._last_saved_cookie = ""
            self._last_proactive_renew_mono = None
            self._last_renew_ok_mono = None
            self.gateway = None
            self.session = None
            self.session_info = None
            self.last_state = None
            self._festival_journey_summary = None
            if self.cookie_store is not None:
                try:
                    self.cookie_store.delete_cookie(self.key)
                except OSError:
                    pass
        self.engine.stop_all()
        self._append_log("system", "Đã đăng xuất phiên.")
        self._emit("status_changed", self.to_summary())

    def save_profile(self, profile: Optional[Profile] = None) -> Profile:
        if profile is not None:
            self.profile = profile
        self.profile_store.save(self.profile)
        self.engine.update_interval("building", self.profile.building.interval_seconds)
        self.engine.update_interval("research", self.profile.research.interval_seconds)
        self.engine.update_interval("craft", self.profile.craft.interval_seconds)
        self.engine.update_interval("thaophat", self.profile.thao_phat.interval_seconds)
        self.engine.update_interval("binhman", self.profile.binh_man.interval_seconds)
        self.engine.update_interval("goiman", self.profile.goi_man.interval_seconds)
        self.engine.update_interval("battle", self.profile.battle.interval_seconds)
        self.engine.update_interval("arena", self.profile.arena.interval_seconds)
        self.engine.update_interval("welfare", max(10.0, float(self.profile.welfare.interval_seconds or 15.0)))
        self._emit("profile_updated", self.profile.to_dict())
        self.sync_welfare_task(initial_delay=0.0)
        return self.profile

    def _start_welfare_task(self, *, initial_delay: float = 0.0) -> bool:
        if not self.logged_in or self.session_expired or self.gateway is None:
            return False
        if not self.profile.welfare.enabled:
            return False
        task_wf = WelfareTask(
            self.gateway,
            lambda: self.profile.welfare,
            notify=lambda m: self._append_log("welfare", m),
            on_festival_update=lambda snap: self._set_festival_journey(snap, emit=True),
            async_close=True,
        )
        ok = self.engine.start(
            "welfare",
            task_wf,
            interval=max(10.0, float(self.profile.welfare.interval_seconds or 15.0)),
            initial_delay=initial_delay,
        )
        return ok

    def sync_welfare_task(self, *, initial_delay: float = 0.0) -> None:
        if not self.logged_in or self.session_expired or self.gateway is None:
            return
        if self.profile.welfare.enabled:
            if not self.engine.is_running("welfare"):
                self._start_welfare_task(initial_delay=initial_delay)
        else:
            if self.engine.is_running("welfare"):
                self.stop_task("welfare")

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

        buildings: list[dict[str, Any]] = []
        seen_buildings: set[tuple[str, int]] = set()
        for b in city.get("buildings") or []:
            if not isinstance(b, dict):
                continue
            btype = str(b.get("type") or "").strip()
            if not btype:
                continue
            copy_num = int(b.get("copy") or 1)
            seen_buildings.add((btype, copy_num))
            buildings.append(
                {
                    "type": btype,
                    "label": BUILDING_LABELS.get(btype, btype),
                    "copy": copy_num,
                    "level": int(b.get("level") or 0),
                    "upgrade_reason": str((b.get("upgrade") or {}).get("reason") or ""),
                    "upgrade_target": (b.get("upgrade") or {}).get("target"),
                    "queueable": bool((b.get("upgrade") or {}).get("queueable")),
                }
            )
        for plot in ((city.get("quarter") or {}).get("plots")) or []:
            if not isinstance(plot, dict):
                continue
            btype = str(plot.get("type") or "").strip()
            if not btype:
                continue
            raw_id = plot.get("id")
            copy_num = int(plot.get("copy") or (100 + int(raw_id) if raw_id is not None else 101))
            if (btype, copy_num) in seen_buildings:
                continue
            seen_buildings.add((btype, copy_num))
            buildings.append(
                {
                    "type": btype,
                    "label": BUILDING_LABELS.get(btype, btype),
                    "copy": copy_num,
                    "level": int(plot.get("level") or 0),
                    "upgrade_reason": str((plot.get("upgrade") or {}).get("reason") or ""),
                    "upgrade_target": (plot.get("upgrade") or {}).get("target"),
                    "queueable": bool((plot.get("upgrade") or {}).get("queueable")),
                }
            )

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
        building_levels = {f"{b['type']}:{b['copy']}": b["level"] for b in buildings}
        tech_levels = {t["subject"]: t["level"] for t in technologies}

        mil_summary = summarize_military_state(state)
        armies = mil_summary["armies"]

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

        gear_info = collect_city_gear_state(state)
        workshops_out = [
            {
                "type": w["type"],
                "label": w["label"],
                "copy": w["copy"],
                "level": w["level"],
                "blocked_reason": w["blocked_reason"],
                "max_batch": w["max_batch"],
                "speed_bonus": w["speed_bonus"],
                "idle": w["idle"],
                "active_job": (
                    {
                        "item": str(w["active_job"].get("item") or ""),
                        "label": str(w["active_job"].get("label") or ""),
                        "amount": int(w["active_job"].get("amount") or 0),
                        "due": w["active_job"].get("due"),
                        "command": str(w["active_job"].get("command") or ""),
                    }
                    if w["active_job"] is not None
                    else None
                ),
            }
            for w in gear_info["workshops"]
        ]
        gear_status: list[dict[str, Any]] = []
        max_idle_level_by_ws: dict[str, int] = {ws: 0 for ws in WORKSHOP_LABELS}
        for w in gear_info["workshops"]:
            if w["idle"] and w["level"] > max_idle_level_by_ws[w["type"]]:
                max_idle_level_by_ws[w["type"]] = w["level"]
        for gid in GEAR_ORDER:
            spec = GEAR_CATALOG[gid]
            wtype = spec["workshop"]
            gtype = spec["type"]
            max_ws_lv = int(gear_info["max_level_by_workshop"].get(wtype, 0))
            max_idle_lv = int(max_idle_level_by_ws.get(wtype, 0))
            forge_lv = int(gear_info["forge_tech"].get(gtype, 0))
            cost_ovr = gear_info["cost_override_by_gear"].get(gid)
            quote = calc_craft_quote(
                gid,
                1,
                max(1, max_idle_lv or max_ws_lv),
                forge_lv,
                cost_override=cost_ovr,
            )
            unlocked = is_gear_unlocked(gid, max_ws_lv, forge_lv)
            idle_unlocked = is_gear_unlocked(gid, max_idle_lv, forge_lv) if max_idle_lv > 0 else False
            max_aff = (
                calc_craft_max_affordable(
                    gid,
                    max_idle_lv or max_ws_lv,
                    forge_lv,
                    resources,
                    cost_override=cost_ovr,
                )
                if (max_idle_lv or max_ws_lv) > 0
                else 0
            )
            gear_status.append(
                {
                    "id": gid,
                    "label": spec["label"],
                    "workshop": wtype,
                    "type": gtype,
                    "tier": int(spec["tier"]),
                    "stock": int(gear_info["stock_by_gear"].get(gid, 0)),
                    "crafting": int(gear_info["crafting_by_gear"].get(gid, 0)),
                    "unlocked": unlocked,
                    "idle_unlocked": idle_unlocked,
                    "can_craft_now": bool(idle_unlocked and max_aff > 0),
                    "required": int(spec["required"]),
                    "research_required": int(spec["research_required"]),
                    "max_workshop_level": max_ws_lv,
                    "max_idle_workshop_level": max_idle_lv,
                    "forge_tech_level": forge_lv,
                    "max_affordable": max_aff,
                    "unit_cost": quote["unit_cost"],
                }
            )

        tut_snap = summarize_tutorial_state(state)
        self._set_tutorial_progress(tut_snap, emit=False)
        fj_snap = summarize_festival_journey(self.gateway)
        if fj_snap is not None:
            self._set_festival_journey(fj_snap, emit=False)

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
            "building_levels": building_levels,
            "technologies": technologies,
            "tech_levels": tech_levels,
            "research_active": list(services.get("research") or []),
            "research_slots": int(services.get("researchSlots") or 1),
            "armies": armies,
            "military": {
                "city_id": mil_summary["city_id"],
                "city_title": mil_summary["city_title"],
                "barracks_copy": mil_summary["barracks_copy"],
                "army_limit": mil_summary["army_limit"],
                "leadership_tech": mil_summary["leadership_tech"],
                "available_pop": mil_summary["available_pop"],
                "gold": mil_summary["gold"],
                "officers": mil_summary["officers"],
                "recruits": mil_summary["recruits"],
                "recruitable_units": mil_summary["recruitable_units"],
                "gear_pieces": mil_summary["gear_pieces"],
            },
            "campaigns": campaigns,
            "active_runs": active_runs,
            "workshops": workshops_out,
            "craft_jobs": gear_info["jobs"],
            "gear_stock": gear_info["stock_by_gear"],
            "gear_crafting": gear_info["crafting_by_gear"],
            "gear_status": gear_status,
            "tutorial": {
                **tut_snap,
                "waiting_reason": self._tutorial_waiting_reason,
            },
            "festival_journey": fj_snap if fj_snap is not None else self._festival_journey_summary,
        }

    def sync_city_buildings(self, city_id: Optional[str] = None) -> dict[str, Any]:
        """Đồng bộ bảo toàn danh sách công trình thực tế của thành vào hồ sơ."""
        raw_cid = str(city_id or "").strip()
        req_cid = None if raw_cid.lower() in ("", "main") else raw_cid
        summary = self.summarize_state(city_id=req_cid)
        resolved_cid = str(summary["city"]["id"] or req_cid or "")
        live_cities = summary.get("cities") or []
        live_city_ids = {str(c.get("id") or "") for c in live_cities if c.get("id")}
        main_cid = next((str(c["id"]) for c in live_cities if c.get("main") and c.get("id")), resolved_cid)

        legacy_main: Optional[BuildingCityConfig] = None
        if "main" in self.profile.building.cities and "main" not in live_city_ids:
            legacy_main = self.profile.building.cities.pop("main")

        any_existing_enabled = any(cfg.enabled for cfg in self.profile.building.cities.values())

        for c in live_cities:
            cid = str(c.get("id") or "")
            if not cid:
                continue
            existing = self.profile.building.cities.get(cid)
            if existing is None:
                default_enabled = bool(c.get("main")) and not any_existing_enabled
                self.profile.building.cities[cid] = BuildingCityConfig(
                    enabled=default_enabled,
                    name=str(c.get("title") or cid),
                    plans=[],
                )
            else:
                existing.name = str(c.get("title") or existing.name or cid)

        if legacy_main is not None and legacy_main.plans and main_cid:
            target_cfg = self.profile.building.cities.get(main_cid)
            if target_cfg is None:
                target_cfg = BuildingCityConfig(
                    enabled=legacy_main.enabled,
                    name=str(summary["city"].get("title") or main_cid),
                    plans=[],
                )
                self.profile.building.cities[main_cid] = target_cfg
            elif legacy_main.enabled:
                target_cfg.enabled = True
            existing_keys = {(p.type, int(p.copy)) for p in target_cfg.plans}
            for lp in legacy_main.plans:
                if (lp.type, int(lp.copy)) not in existing_keys:
                    target_cfg.plans.append(lp)
                    existing_keys.add((lp.type, int(lp.copy)))

        if resolved_cid:
            cur_cfg = self.profile.building.cities.get(resolved_cid)
            if cur_cfg is None:
                cur_cfg = BuildingCityConfig(
                    enabled=not any_existing_enabled,
                    name=str(summary["city"].get("title") or resolved_cid),
                    plans=[],
                )
                self.profile.building.cities[resolved_cid] = cur_cfg
            cur_cfg.name = str(summary["city"].get("title") or cur_cfg.name or resolved_cid)
            cur_cfg.plans = merge_city_building_plans(cur_cfg.plans, summary.get("buildings") or [])

        self.save_profile()
        self._emit("state_updated", {"city_id": resolved_cid, "state": summary})
        return {
            "city_id": resolved_cid,
            "state": summary,
            "profile": self.profile.to_dict(),
        }

    def sync_technologies(self, city_id: Optional[str] = None) -> dict[str, Any]:
        """Đồng bộ bảo toàn đủ 21 khoa kỹ cùng cấp hiện tại từ máy chủ."""
        target_cid = city_id or self.profile.research.city_id or None
        summary = self.summarize_state(city_id=target_cid)
        self.profile.research.plans = merge_research_plans(self.profile.research.plans)
        if not self.profile.research.city_id and summary["city"].get("id"):
            self.profile.research.city_id = str(summary["city"]["id"])
        self.save_profile()
        self._emit("state_updated", {"city_id": str(summary["city"].get("id") or ""), "state": summary})
        return {
            "state": summary,
            "profile": self.profile.to_dict(),
        }

    def sync_city_craft(self, city_id: Optional[str] = None) -> dict[str, Any]:
        """Đồng bộ bảo toàn danh sách xưởng, tồn kho và đủ 16 loại Quân giới của thành vào hồ sơ."""
        raw_cid = str(city_id or "").strip()
        req_cid = None if raw_cid.lower() in ("", "main") else raw_cid
        summary = self.summarize_state(city_id=req_cid)
        resolved_cid = str(summary["city"]["id"] or req_cid or "")
        live_cities = summary.get("cities") or []
        any_existing_enabled = any(cfg.enabled for cfg in self.profile.craft.cities.values())

        for c in live_cities:
            cid = str(c.get("id") or "")
            if not cid:
                continue
            existing = self.profile.craft.cities.get(cid)
            if existing is None:
                default_enabled = bool(c.get("main")) and not any_existing_enabled
                self.profile.craft.cities[cid] = CraftCityConfig(
                    enabled=default_enabled,
                    name=str(c.get("title") or cid),
                    plans=merge_city_craft_plans([]),
                )
            else:
                existing.name = str(c.get("title") or existing.name or cid)
                existing.plans = merge_city_craft_plans(existing.plans)

        if resolved_cid:
            cur_cfg = self.profile.craft.cities.get(resolved_cid)
            if cur_cfg is None:
                cur_cfg = CraftCityConfig(
                    enabled=not any_existing_enabled,
                    name=str(summary["city"].get("title") or resolved_cid),
                    plans=[],
                )
                self.profile.craft.cities[resolved_cid] = cur_cfg
            cur_cfg.name = str(summary["city"].get("title") or cur_cfg.name or resolved_cid)
            cur_cfg.plans = merge_city_craft_plans(cur_cfg.plans)

        self.save_profile()
        self._emit("state_updated", {"city_id": resolved_cid, "state": summary})
        return {
            "city_id": resolved_cid,
            "state": summary,
            "profile": self.profile.to_dict(),
        }

    def manual_craft_gear(
        self,
        gear_id: str,
        quantity: int,
        *,
        city_id: Optional[str] = None,
        copy_num: Optional[int] = None,
    ) -> dict[str, Any]:
        """Chế tạo quân giới thủ công (không áp dụng ngưỡng Dự trữ Tài nguyên của tác vụ nền)."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi chế tạo quân giới.")
        raw_cid = str(city_id or "").strip()
        cid = "" if raw_cid.lower() == "main" else raw_cid
        state = self.fetch_state(city_id=cid or None)
        crafted = start_craft_order(
            self.gateway,
            cid,
            state,
            gear_id,
            quantity,
            copy_num=copy_num,
            reserve=None,
        )
        self._append_log(
            "craft",
            f"⚒️ Chế thủ công {crafted['quantity']:,} × {crafted['label']} "
            f"({crafted['workshop_label']} #{crafted['copy']} Lv.{crafted['level']}).",
        )
        summary = self.summarize_state(city_id=crafted["city_id"] or cid or None)
        self._emit("state_updated", {"city_id": str(summary["city"].get("id") or ""), "state": summary})
        return {"crafted": crafted, "state": summary}

    def manual_cancel_craft(
        self,
        job_command: str,
        *,
        city_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Hủy một mẻ chế tạo đang chạy (không hoàn tài nguyên)."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi hủy mẻ chế tạo.")
        raw_cid = str(city_id or "").strip()
        cid = "" if raw_cid.lower() == "main" else raw_cid
        cancel_craft_job(self.gateway, cid, job_command)
        self._append_log("craft", f"✖ Đã hủy mẻ chế tạo quân giới (lệnh {job_command}).")
        summary = self.summarize_state(city_id=cid or None)
        self._emit("state_updated", {"city_id": str(summary["city"].get("id") or ""), "state": summary})
        return {"ok": True, "state": summary}

    def _finish_start_task(self, task_id: str, ok: bool) -> bool:
        if ok and task_id in RESUMABLE_TASK_IDS:
            self._record_persisted_task(task_id)
        self._emit("status_changed", self.to_summary())
        return ok

    def start_task(self, task_id: str) -> bool:
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi khởi chạy tác vụ.")
        if self.session_expired:
            raise GatewayError("Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.")
        if task_id not in TASK_IDS:
            raise ValueError(f"Tác vụ không hợp lệ: {task_id}")
        self._shutting_down = False

        if task_id in TUTORIAL_CONFLICT_TASKS and self.engine.is_running("tutorial"):
            raise ValueError(
                "Hành trình Tân thủ đang chạy — vui lòng dừng Tân thủ trước khi bật tác vụ này "
                "để tránh xung đột trên Thành Chính."
            )

        if task_id == "tutorial":
            state = self.gateway.get_state()
            tut_info = summarize_tutorial_state(state)
            if tut_info["available"] and tut_info["done"]:
                self._set_tutorial_progress(tut_info, emit=True)
                self._append_log(
                    "tutorial",
                    f"🎓 Tài khoản đã hoàn tất Hành trình Tân thủ ({tut_info['completed']}/{tut_info['total']}) — không cần chạy lại.",
                )
                self._remove_persisted_task("tutorial")
                self._set_tutorial_waiting_reason("", force=True)
                return False
            self._set_tutorial_progress(tut_info, emit=False)
            stopped_conflicts: list[str] = []
            for cid in TUTORIAL_CONFLICT_TASKS:
                if self.engine.is_running(cid):
                    self.stop_task(cid)
                    stopped_conflicts.append(TASK_LABELS.get(cid, cid))
            if stopped_conflicts:
                self._append_log(
                    "tutorial",
                    f"⏸️ Đã tạm dừng tác vụ xung đột trên Thành Chính: {', '.join(stopped_conflicts)}.",
                )
            task_tut = TutorialTask(
                self.gateway,
                lambda: self.profile.tutorial,
                battle_config=lambda: BattleTacticsConfig.from_profile(self.profile.battle),
                order_guard=self.order_guard,
                notify=lambda m: self._append_log("tutorial", m),
                status_cb=self._set_tutorial_waiting_reason,
                progress_cb=self._set_tutorial_progress,
            )
            ok = self.engine.start("tutorial", task_tut, interval=self.profile.tutorial.interval_seconds)
            return self._finish_start_task("tutorial", ok)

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
            ok = self.engine.start("building", tasks if len(tasks) > 1 else tasks[0], interval=bp.interval_seconds)
            return self._finish_start_task("building", ok)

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
            ok = self.engine.start("research", task, interval=rp.interval_seconds)
            return self._finish_start_task("research", ok)

        if task_id == "craft":
            cp = self.profile.craft
            craft_tasks = build_craft_tasks(
                self.gateway,
                cp,
                notify=lambda m: self._append_log("craft", m),
            )
            if not craft_tasks:
                raise ValueError("Chưa có quy hoạch quân giới nào được bật.")
            ok = self.engine.start(
                "craft",
                craft_tasks if len(craft_tasks) > 1 else craft_tasks[0],
                interval=cp.interval_seconds,
            )
            return self._finish_start_task("craft", ok)

        if task_id == "binhman":
            bm = self.profile.binh_man
            if not any(cfg.enabled for cfg in bm.bases.values()):
                raise ValueError("Chưa có căn cứ Bình Man nào được bật.")
            scanner, festival_tracker = self._shared_man_helpers()
            task_bm = BinhManTask(
                self.gateway,
                lambda: self.profile.binh_man,
                lambda: BattleTacticsConfig.from_profile(self.profile.battle),
                order_guard=self.order_guard,
                locks=self.man_locks,
                scanner=scanner,
                festival_tracker=festival_tracker,
                notify=lambda m: self._append_log("binhman", m),
            )
            ok = self.engine.start("binhman", task_bm, interval=bm.interval_seconds)
            return self._finish_start_task("binhman", ok)

        if task_id == "goiman":
            gm = self.profile.goi_man
            if not any(cfg.enabled for cfg in gm.bases.values()):
                raise ValueError("Chưa có căn cứ Gọi Man nào được bật.")
            if gm.caller_enabled:
                ck = str(gm.caller_account_key or "").strip()
                if not ck:
                    raise ValueError("Đã bật Tài khoản Gọi hộ nhưng chưa chọn tài khoản.")
                if ck == self.key:
                    raise ValueError("Tài khoản Gọi hộ phải khác tài khoản chính.")
            scanner, festival_tracker = self._shared_man_helpers()
            task_gm = GoiManTask(
                self.gateway,
                lambda: self.profile.goi_man,
                lambda: BattleTacticsConfig.from_profile(self.profile.battle),
                binh_man_profile_getter=lambda: self.profile.binh_man,
                caller_resolver=self._resolve_helper_caller,
                friendly_logins_getter=self._list_friendly_logins,
                order_guard=self.order_guard,
                locks=self.man_locks,
                scanner=scanner,
                festival_tracker=festival_tracker,
                notify=lambda m: self._append_log("goiman", m),
            )
            ok = self.engine.start("goiman", task_gm, interval=gm.interval_seconds)
            return self._finish_start_task("goiman", ok)

        if task_id == "battle":
            task_bt = BattleMonitorTask(
                self.gateway,
                lambda: BattleTacticsConfig.from_profile(self.profile.battle),
                city_id=self.profile.thao_phat.city_id,
                order_guard=self.order_guard,
                notify=lambda m: self._append_log("battle", m),
            )
            ok = self.engine.start("battle", task_bt, interval=self.profile.battle.interval_seconds)
            return self._finish_start_task("battle", ok)

        if task_id == "arena":
            task_ar = ArenaTask(
                self.gateway,
                lambda: self.profile.arena,
                order_guard=self.order_guard,
                notify=lambda m: self._append_log("arena", m),
            )
            ok = self.engine.start("arena", task_ar, interval=self.profile.arena.interval_seconds)
            return self._finish_start_task("arena", ok)

        if task_id == "welfare":
            if not self.profile.welfare.enabled:
                raise ValueError("Chưa bật Bổng lộc hoặc Quà Online trong mục Phúc lợi.")
            return self._start_welfare_task(initial_delay=0.0)

        tp = self.profile.thao_phat
        bp_tactics = self.profile.battle
        task_tp = ThaoPhatTask(
            self.gateway,
            tp.city_id,
            camp_id=tp.camp_id,
            stage_mode=tp.stage_mode,
            stage_level=tp.stage_level,
            army_ids=tp.army_ids,
            formation=bp_tactics.formation,
            tactic=bp_tactics.tactic,
            plan=tp.plan,
            retreat_below=bp_tactics.retreat_below,
            min_morale=tp.min_morale,
            auto_train_morale=tp.auto_train_morale,
            train_morale_goal=tp.train_morale_goal,
            auto_counter_formation=bp_tactics.auto_counter_formation,
            use_advisor_plan=bp_tactics.use_advisor_plan,
            target_mode=bp_tactics.target_mode,
            order_guard=self.order_guard,
            battle_config_getter=lambda: BattleTacticsConfig.from_profile(self.profile.battle),
            auto_refill=tp.auto_refill,
            allow_partial_refill=tp.allow_partial_refill,
            auto_balance=tp.auto_balance,
            refill_mode=tp.refill_mode,
            refill_mode_getter=lambda: self.profile.thao_phat.refill_mode,
            shared_targets=dict(tp.shared_targets),
            shared_targets_getter=lambda: self.profile.thao_phat.shared_targets,
            squad_targets=dict(tp.squad_targets),
            squad_targets_getter=lambda: self.profile.thao_phat.squad_targets,
            auto_recruit=tp.auto_recruit,
            recruit_reserve_pop=tp.recruit_reserve_pop,
            recruit_reserve_gold=tp.recruit_reserve_gold,
            recruit_unit_id=tp.recruit_unit_id,
            recruit_target_count=tp.recruit_target_count,
            max_runs=tp.max_runs,
            notify=lambda m: self._append_log("thaophat", m),
        )
        ok = self.engine.start("thaophat", task_tp, interval=tp.interval_seconds)
        return self._finish_start_task("thaophat", ok)

    def _refresh_military_summary(self, city_id: Optional[str]) -> dict[str, Any]:
        cid = (city_id or "").strip() or None
        summary = self.summarize_state(city_id=cid)
        self._emit("state_updated", {"city_id": str(summary["city"].get("id") or ""), "state": summary})
        return summary

    def _prune_removed_army(self, army_id: str) -> None:
        aid = str(army_id or "").strip()
        if not aid:
            return
        tp = self.profile.thao_phat
        changed = False
        if aid in tp.army_ids:
            tp.army_ids = [x for x in tp.army_ids if x != aid]
            changed = True
        if aid in tp.squad_targets:
            tp.squad_targets.pop(aid, None)
            changed = True
        for bcfg in self.profile.binh_man.bases.values():
            if aid in bcfg.army_ids:
                bcfg.army_ids = [x for x in bcfg.army_ids if x != aid]
                changed = True
            if aid in bcfg.squad_targets:
                bcfg.squad_targets.pop(aid, None)
                changed = True
        for gcfg in self.profile.goi_man.bases.values():
            if aid in gcfg.army_ids:
                gcfg.army_ids = [x for x in gcfg.army_ids if x != aid]
                changed = True
            if aid in gcfg.squad_targets:
                gcfg.squad_targets.pop(aid, None)
                changed = True
        if changed:
            self.save_profile()

    def _resolve_helper_caller(self, caller_key: str) -> tuple[Optional[DThienHaGateway], str, str]:
        ck = str(caller_key or "").strip()
        if not ck:
            return None, "", "Chưa chọn Tài khoản Gọi hộ."
        if ck == self.key:
            return None, ck, "Tài khoản Gọi hộ phải khác tài khoản chính."
        if self._caller_lookup_cb is None:
            return None, ck, "Chưa hỗ trợ tra cứu phiên tài khoản khác."
        return self._caller_lookup_cb(self.entry.server_id, ck)

    def _list_helper_candidates(self) -> list[dict[str, Any]]:
        if self._helper_candidates_cb is None:
            return []
        return self._helper_candidates_cb(self.key, self.entry.server_id)

    def own_login_names(self) -> frozenset[str]:
        return normalize_friendly_logins(
            (
                self.entry.username,
                self.session_info.login if self.session_info is not None else "",
                ((self.last_state or {}).get("user") or {}).get("login")
                if isinstance(self.last_state, dict)
                else "",
            )
        )

    def _list_friendly_logins(self) -> frozenset[str]:
        names = set(self.own_login_names())
        if self._friendly_logins_cb is not None:
            names.update(self._friendly_logins_cb(self.entry.server_id))
        return frozenset(names)

    def sync_goi_man_bases(self) -> dict[str, Any]:
        """Đồng bộ bảo toàn danh sách Căn cứ Gọi Man (Thành trì + Doanh trại) từ máy chủ."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi đồng bộ căn cứ Gọi Man.")
        state = self.fetch_state(full_sync=True)
        live_cities = DThienHaGateway.list_cities(state)
        live_outposts = list(((state.get("outposts") or {}).get("items")) or [])
        self.profile.goi_man.bases = merge_goi_man_bases(
            self.profile.goi_man.bases, live_cities, live_outposts
        )
        self.save_profile()
        return self.inspect_goi_man()

    def inspect_goi_man(self) -> dict[str, Any]:
        """Đọc cấu hình & dữ liệu sống của Gọi Man (Thành, Doanh trại, đội quân, tồn kho lệnh, gọi hộ)."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi xem Gọi Man.")
        bm_data = self.inspect_binh_man()
        state = self.last_state or self.fetch_state(full_sync=False)
        token_stock = read_man_token_stock(state)
        caller_token_stock: Optional[dict[str, int]] = None
        caller_status = ""
        gm = self.profile.goi_man
        if gm.caller_enabled and gm.caller_account_key:
            c_gw, c_lbl, c_err = self._resolve_helper_caller(gm.caller_account_key)
            if c_gw is not None and not c_err:
                try:
                    c_state = c_gw.get_state()
                    caller_token_stock = read_man_token_stock(c_state)
                    caller_status = f"Sẵn sàng ({c_lbl})"
                except SessionExpiredError:
                    caller_status = f"Hết phiên ({c_lbl})"
                except GatewayError as exc:
                    caller_status = f"Lỗi đọc túi đồ: {exc}"
            else:
                caller_status = c_err or "Không khả dụng"
        return {
            "goi_man": gm.to_dict(),
            "cities": bm_data["cities"],
            "outposts": bm_data["outposts"],
            "armies_by_city": bm_data["armies_by_city"],
            "man_collection": bm_data["man_collection"],
            "festival": bm_data["festival"],
            "token_stock": token_stock,
            "caller_token_stock": caller_token_stock,
            "caller_status": caller_status,
            "helper_candidates": self._list_helper_candidates(),
            "task_status": self.engine.get_status("goiman"),
            "task_running": self.engine.is_running("goiman"),
        }

    def scan_goi_man_targets(self, base_id: str) -> dict[str, Any]:
        """Quét thử mục tiêu sẵn có quanh `near_radius`, đếm nguồn toàn bản đồ & tồn kho lệnh."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi quét Gọi Man.")
        bid = str(base_id or "").strip()
        cfg = self.profile.goi_man.bases.get(bid)
        if cfg is None:
            raise ValueError(f"Không tìm thấy căn cứ Gọi Man: {bid}")
        state = self.fetch_state(full_sync=False)
        gm = self.profile.goi_man
        c_gw: Optional[DThienHaGateway] = None
        c_label = ""
        caller_status = ""
        if gm.caller_enabled and gm.caller_account_key:
            resolved_gw, resolved_lbl, resolved_err = self._resolve_helper_caller(gm.caller_account_key)
            if resolved_gw is not None and not resolved_err:
                c_gw = resolved_gw
                c_label = resolved_lbl
                caller_status = f"Sẵn sàng ({resolved_lbl})"
            else:
                caller_status = resolved_err or "Không khả dụng"
        scanner, _festival_tracker = self._shared_man_helpers()
        try:
            res = scan_goi_man_sites_for_base(
                self.gateway,
                cfg.base_id,
                cfg.base_kind,
                cfg.from_city_id,
                cfg.near_radius,
                cfg.man_types,
                scanner=scanner,
                state=state,
                army_ids=cfg.army_ids,
                caller_gateway=c_gw,
                caller_label=c_label,
            )
        except SessionExpiredError:
            if c_gw is None:
                raise
            # Lỗi hết phiên đến từ helper gateway khi đọc túi đồ -> thử lại không kèm helper để báo rõ
            res = scan_goi_man_sites_for_base(
                self.gateway,
                cfg.base_id,
                cfg.base_kind,
                cfg.from_city_id,
                cfg.near_radius,
                cfg.man_types,
                scanner=scanner,
                state=state,
                army_ids=cfg.army_ids,
            )
            res["caller_error"] = f"Phiên Tài khoản Gọi hộ '{c_label}' đã hết hạn."
            caller_status = f"Hết phiên ({c_label})"
        res["base_id"] = bid
        res["helper_candidates"] = self._list_helper_candidates()
        res["caller_status"] = caller_status
        return res

    def sync_binh_man_bases(self) -> dict[str, Any]:
        """Đồng bộ bảo toàn danh sách Căn cứ Bình Man (Thành trì + Doanh trại) từ máy chủ."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi đồng bộ căn cứ Bình Man.")
        state = self.fetch_state(full_sync=True)
        live_cities = DThienHaGateway.list_cities(state)
        live_outposts = list(((state.get("outposts") or {}).get("items")) or [])
        self.profile.binh_man.bases = merge_binh_man_bases(
            self.profile.binh_man.bases, live_cities, live_outposts
        )
        self.save_profile()
        return self.inspect_binh_man()

    def inspect_binh_man(self) -> dict[str, Any]:
        """Đọc cấu hình & dữ liệu sống của Bình Man (Thành, Doanh trại, đội quân, Phù hiệu)."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi xem Bình Man.")
        state = self.fetch_state(full_sync=False)
        live_cities = DThienHaGateway.list_cities(state)
        live_outposts = [
            o for o in (((state.get("outposts") or {}).get("items")) or []) if isinstance(o, dict) and o.get("id")
        ]
        garrisons = [
            g for g in (state.get("garrisons") or []) if isinstance(g, dict) and not g.get("solo")
        ]

        cities_out: list[dict[str, Any]] = []
        armies_by_city: dict[str, list[dict[str, Any]]] = {}
        states_by_city: dict[str, dict[str, Any]] = {}
        main_cid = str((state.get("city") or {}).get("id") or "")
        if main_cid:
            states_by_city[main_cid] = state

        def _index_officers(src_state: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
            by_id: dict[str, dict[str, Any]] = {}
            by_title: dict[str, dict[str, Any]] = {}
            for o in src_state.get("officers") or []:
                if not isinstance(o, dict):
                    continue
                oid_o = str(o.get("id") or "")
                if oid_o:
                    by_id[oid_o] = o
                otitle_o = str(o.get("title") or "").strip()
                if otitle_o:
                    by_title[otitle_o] = o
            return by_id, by_title

        def _resolve_unit_injury(
            item: dict[str, Any],
            src_state: dict[str, Any],
            *,
            is_garrison: bool = False,
        ) -> tuple[bool, bool, Optional[int]]:
            by_id, by_title = _index_officers(src_state)
            marshal = item.get("marshal") if isinstance(item.get("marshal"), dict) else {}
            if is_garrison:
                cmd_id = str(item.get("commanderId") or marshal.get("id") or "")
                cmd_title = str(item.get("commander") or "").strip()
            else:
                cmd_id = str(item.get("officer") or marshal.get("id") or "")
                cmd_title = str(item.get("officerTitle") or "").strip()
            adv_id = str(item.get("advisor") or "")
            adv_title = str(item.get("advisorTitle") or "").strip()
            cmd_w, cmd_h, cmd_u = parse_officer_injury(by_id.get(cmd_id) or by_title.get(cmd_title))
            adv_w, adv_h, adv_u = parse_officer_injury(by_id.get(adv_id) or by_title.get(adv_title))
            is_w = bool(item.get("wounded") or cmd_w or adv_w)
            if cmd_w:
                return is_w, cmd_h, cmd_u
            if adv_w:
                return is_w, adv_h, adv_u
            return is_w, False, None

        for c in live_cities:
            cid = str(c.get("id") or "")
            if not cid:
                continue
            cities_out.append(
                {
                    "id": cid,
                    "title": str(c.get("title") or cid),
                    "x": int(c.get("x") or 0),
                    "y": int(c.get("y") or 0),
                    "main": bool(c.get("main", False)),
                }
            )
            try:
                c_state = state if cid == main_cid else self.fetch_state(city_id=cid)
                states_by_city[cid] = c_state
                raw_armies = ((c_state.get("services") or {}).get("military") or {}).get("armies") or []
            except GatewayError:
                c_state = state
                raw_armies = []
            city_armies_out: list[dict[str, Any]] = []
            for a in raw_armies:
                if not isinstance(a, dict) or not a.get("id"):
                    continue
                is_w, is_h, heal_until = _resolve_unit_injury(a, c_state, is_garrison=False)
                city_armies_out.append(
                    {
                        "id": str(a.get("id") or ""),
                        "officerTitle": str(a.get("officerTitle") or a.get("id") or "?"),
                        "units": int(a.get("units") or 0),
                        "morale": round(float(a.get("morale") or 0)),
                        "status": str(a.get("status") or ""),
                        "wounded": is_w,
                        "healing": is_h,
                        "healing_until": heal_until,
                        "stationed": bool(a.get("stationed", True)),
                        "ready": False if is_w else is_army_combat_ready(a),
                    }
                )
            armies_by_city[cid] = city_armies_out

        outposts_out: list[dict[str, Any]] = []
        for op in live_outposts:
            oid = str(op.get("id") or "")
            camp_garrisons: list[dict[str, Any]] = []
            for g in garrisons:
                if str(g.get("camp") or "") != oid:
                    continue
                g_city = str(g.get("city") or "")
                g_state = states_by_city.get(g_city) or state
                is_w, is_h, heal_until = _resolve_unit_injury(g, g_state, is_garrison=True)
                camp_garrisons.append(
                    {
                        "army": str(g.get("army") or ""),
                        "city": g_city,
                        "cityTitle": str(g.get("cityTitle") or g_city),
                        "commander": str(g.get("commander") or g.get("army") or "?"),
                        "units": int(g.get("units") or 0),
                        "morale": round(float(g.get("morale") or 0)),
                        "wounded": is_w,
                        "healing": is_h,
                        "healing_until": heal_until,
                        "fighting": bool(g.get("fighting")),
                        "due": g.get("due"),
                    }
                )
            outposts_out.append(
                {
                    "id": oid,
                    "title": str(op.get("title") or oid),
                    "x": int(op.get("x") or 0),
                    "y": int(op.get("y") or 0),
                    "tier": int(op.get("tier") or 1),
                    "ready": bool(op.get("ready", True)),
                    "job": op.get("job"),
                    "grain": int((op.get("stock") or {}).get("grain") or 0),
                    "hall_level": int((op.get("buildings") or {}).get("hall") or 0),
                    "garrisons": camp_garrisons,
                }
            )

        man_collection = list(((state.get("services") or {}).get("missions") or {}).get("manCollection") or [])
        festival = summarize_festival_status(self.gateway)
        return {
            "binh_man": self.profile.binh_man.to_dict(),
            "cities": cities_out,
            "outposts": outposts_out,
            "armies_by_city": armies_by_city,
            "man_collection": man_collection,
            "festival": festival,
            "task_status": self.engine.get_status("binhman"),
            "task_running": self.engine.is_running("binhman"),
        }

    def scan_man_targets(self, base_id: str) -> dict[str, Any]:
        """Quét xem trước các Trại Man quanh một Căn cứ Bình Man."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi quét Trại Man.")
        bid = str(base_id or "").strip()
        cfg = self.profile.binh_man.bases.get(bid)
        if cfg is None:
            raise ValueError(f"Không tìm thấy căn cứ Bình Man: {bid}")
        state = self.fetch_state(full_sync=False)
        origin_x, origin_y, sites = scan_man_sites_for_base(self.gateway, state, cfg, limit=30)
        return {
            "base_id": bid,
            "origin": {"x": origin_x, "y": origin_y},
            "radius": cfg.radius,
            "sites": [s.to_dict() for s in sites],
        }

    def manual_claim_man_emblems(self) -> dict[str, Any]:
        """Đổi ngay toàn bộ Phù hiệu Man tộc đang đủ mốc."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi đổi Phù hiệu Man tộc.")
        state = self.fetch_state(full_sync=True)
        claimed = claim_ready_man_emblems(
            self.gateway,
            state,
            notify=lambda m: self._append_log("binhman", m),
        )
        return {"claimed": claimed}

    def inspect_military(self, *, city_id: Optional[str] = None) -> dict[str, Any]:
        """Đọc trạng thái Binh Trường đầy đủ tại thành chỉ định (hoặc thành Thảo phạt)."""
        cid = (city_id if city_id is not None else self.profile.thao_phat.city_id).strip() or None
        state = self.fetch_state(city_id=cid, full_sync=True)
        return summarize_military_state(state)

    def manual_save_army(
        self,
        *,
        city_id: Optional[str] = None,
        army_id: str = "",
        officer_id: str,
        advisor_id: Optional[str] = None,
        units_by_family: dict[str, int],
        default_formation: str = "truy",
        default_tactic: str = "balanced",
        retreat_below: int = 0,
        default_plan: str = "",
        update_target: bool = True,
        auto_select: bool = False,
    ) -> dict[str, Any]:
        """Lập mới hoặc chỉnh sửa một Đội quân tại Binh Trường."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi biên chế quân đội.")
        cid = (city_id if city_id is not None else self.profile.thao_phat.city_id).strip()
        aid = str(army_id or "").strip()
        clean_units = {k: max(0, int((units_by_family or {}).get(k) or 0)) for k in TROOP_ORDER}
        before_ids: set[str] = set()
        if not aid:
            st_before = self.fetch_state(city_id=cid or None, full_sync=True)
            before_ids = {
                str(a.get("id") or "")
                for a in (((st_before.get("services") or {}).get("military") or {}).get("armies") or [])
                if isinstance(a, dict) and a.get("id")
            }
        save_army(
            self.gateway,
            cid,
            str(officer_id or "").strip(),
            str(advisor_id).strip() if advisor_id else None,
            clean_units,
            army_id=aid,
            default_formation=default_formation,
            default_tactic=default_tactic,
            retreat_below=int(retreat_below or 0),
            default_plan=default_plan,
        )
        summary = self._refresh_military_summary(cid or None)
        resolved_aid = aid
        if not resolved_aid:
            for a in summary.get("armies") or []:
                cand = str(a.get("id") or "")
                if cand and cand not in before_ids:
                    resolved_aid = cand
                    break
        profile_changed = False
        tp = self.profile.thao_phat
        if update_target and resolved_aid and sum(clean_units.values()) > 0:
            tp.squad_targets[resolved_aid] = clean_units
            profile_changed = True
        if auto_select and resolved_aid and resolved_aid not in tp.army_ids and len(tp.army_ids) < MAX_CAMPAIGN_ARMIES:
            tp.army_ids.append(resolved_aid)
            profile_changed = True
        if profile_changed:
            self.save_profile()
        verb = "Cập nhật Đội quân" if aid else "Lập Đội quân mới"
        unit_desc = ", ".join(f"{TROOP_KINDS[k]}={v:,}" for k, v in clean_units.items() if v > 0)
        self._append_log("thaophat", f"✏️ {verb} ({resolved_aid or officer_id}): {unit_desc}.")
        return {
            "army_id": resolved_aid,
            "state": summary,
            "profile": self.profile.to_dict(),
        }

    def manual_equip_army(
        self,
        *,
        city_id: Optional[str] = None,
        army_id: str,
        unit_gears: list[tuple[str, list[Optional[str]]]],
    ) -> dict[str, Any]:
        """Trang bị Quân giới thủ công cho một Đội quân."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi trang bị Quân giới.")
        cid = (city_id if city_id is not None else self.profile.thao_phat.city_id).strip()
        aid = str(army_id or "").strip()
        equip_army_gear(self.gateway, cid, aid, unit_gears)
        summary = self._refresh_military_summary(cid or None)
        self._append_log("thaophat", f"🛡️ Đã cập nhật Quân giới cho đội {aid}.")
        return {"army_id": aid, "state": summary}

    def manual_release_army(
        self,
        *,
        city_id: Optional[str] = None,
        army_id: str,
    ) -> dict[str, Any]:
        """Giải thể một Đội quân và tự gỡ khỏi `army_ids` / `squad_targets`."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi giải đội quân.")
        cid = (city_id if city_id is not None else self.profile.thao_phat.city_id).strip()
        aid = str(army_id or "").strip()
        release_army(self.gateway, cid, aid)
        self._prune_removed_army(aid)
        summary = self._refresh_military_summary(cid or None)
        self._append_log("thaophat", f"🗑️ Đã giải thể Đội quân {aid}.")
        return {"army_id": aid, "state": summary, "profile": self.profile.to_dict()}

    def manual_recruit_troops(
        self,
        *,
        city_id: Optional[str] = None,
        unit_id: str,
        quantity: int,
        barracks_copy: Optional[int] = None,
    ) -> dict[str, Any]:
        """Chiêu binh thủ công vào kho dự bị."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi chiêu binh.")
        cid = (city_id if city_id is not None else self.profile.thao_phat.city_id).strip()
        b_copy = int(barracks_copy) if barracks_copy else int((self.inspect_military(city_id=cid or None)).get("barracks_copy") or 1)
        recruit_troops(self.gateway, cid, unit_id, int(quantity), barracks_copy=b_copy)
        summary = self._refresh_military_summary(cid or None)
        self._append_log("thaophat", f"🪖 Đã chiêu binh {int(quantity):,} {unit_id} (Binh Trường #{b_copy}).")
        return {"unit_id": unit_id, "quantity": int(quantity), "barracks_copy": b_copy, "state": summary}

    def manual_transfer_troops(
        self,
        *,
        city_id: Optional[str] = None,
        from_army_id: str,
        to_army_id: str,
        family: str,
        quantity: int,
        release: bool = False,
    ) -> dict[str, Any]:
        """Điều chuyển quân giữa hai Đội quân cùng thành."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi chuyển quân.")
        cid = (city_id if city_id is not None else self.profile.thao_phat.city_id).strip()
        transfer_troops(self.gateway, cid, from_army_id, to_army_id, family, int(quantity), release=bool(release))
        if release:
            self._prune_removed_army(from_army_id)
        summary = self._refresh_military_summary(cid or None)
        fam_lbl = TROOP_KINDS.get(family, family)
        self._append_log(
            "thaophat",
            f"⇄ Chuyển quân: {from_army_id} → {to_army_id} ({int(quantity):,} {fam_lbl}"
            + (", giải đội chuyển)." if release else ")."),
        )
        return {"state": summary, "profile": self.profile.to_dict()}

    def manual_balance_squads(
        self,
        *,
        city_id: Optional[str] = None,
        army_ids: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Thực thi San đều Quân thủ công cho các đội đã chọn."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi san đều quân.")
        raw_ids = army_ids if army_ids is not None else self.profile.thao_phat.army_ids
        selected = [str(a).strip() for a in (raw_ids or []) if str(a).strip()][:MAX_CAMPAIGN_ARMIES]
        if len(selected) < 2:
            raise ValueError("Cần chọn ít nhất 2 đội quân để San đều Quân.")
        cid = (city_id if city_id is not None else self.profile.thao_phat.city_id).strip()
        state = self.fetch_state(city_id=cid or None, full_sync=True)
        res = balance_selected_squads(
            self.gateway,
            cid,
            state,
            selected,
            notify=lambda m: self._append_log("thaophat", m),
        )
        if not res["transfers"] and not res["waiting_training_dues"]:
            extra = "; ".join(res["skipped_reasons"])
            self._append_log(
                "thaophat",
                "⚖️ Các đội đã cân bằng (không cần chuyển quân)" + (f" ({extra})." if extra else "."),
            )
        summary = self._refresh_military_summary(cid or None)
        return {**res, "state": summary}

    def snapshot_thao_phat_targets(
        self,
        *,
        city_id: Optional[str] = None,
        army_ids: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Chụp nhanh quân số thực tế hiện tại làm Định mức Biên chế cho các đội đã chọn."""
        raw_ids = army_ids if army_ids is not None else self.profile.thao_phat.army_ids
        selected = [str(a).strip() for a in (raw_ids or []) if str(a).strip()][:MAX_CAMPAIGN_ARMIES]
        if not selected:
            raise ValueError("Chưa chọn đội quân nào — hãy tick ít nhất 1 đội trong danh sách.")
        cid = (city_id if city_id is not None else self.profile.thao_phat.city_id).strip()
        summary = self.summarize_state(city_id=cid or None)
        by_id = {str(a.get("id") or ""): a for a in (summary.get("armies") or [])}
        updated: dict[str, dict[str, int]] = {}
        for aid in selected:
            army = by_id.get(aid)
            if not army:
                continue
            counts = {k: max(0, int((army.get("counts") or {}).get(k) or 0)) for k in TROOP_ORDER}
            if sum(counts.values()) > 0:
                self.profile.thao_phat.squad_targets[aid] = counts
                updated[aid] = counts
        if updated:
            self.save_profile()
            self._append_log("thaophat", f"📌 Đã lưu Định mức Biên chế từ quân số hiện tại cho {len(updated)} đội.")
        return {"updated": updated, "profile": self.profile.to_dict(), "state": summary}

    def manual_apply_shared_targets(
        self,
        *,
        city_id: Optional[str] = None,
        army_ids: Optional[list[str]] = None,
        shared_targets: Optional[dict[str, int]] = None,
    ) -> dict[str, Any]:
        """Áp dụng ngay **Biên chế Chung** (Bộ/Kỵ/Cung, không cắt giảm thừa) cho các đội đang chọn."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi áp dụng biên chế chung.")
        tp = self.profile.thao_phat
        raw_ids = army_ids if army_ids is not None else tp.army_ids
        selected = [str(a).strip() for a in (raw_ids or []) if str(a).strip()][:MAX_CAMPAIGN_ARMIES]
        if not selected:
            raise ValueError("Chưa chọn đội quân nào — hãy tick ít nhất 1 đội trong danh sách.")
        clean_shared = normalize_shared_targets(
            shared_targets if shared_targets is not None else tp.shared_targets
        )
        if sum(clean_shared.values()) <= 0:
            raise ValueError("Cấu hình Biên chế chung cần ít nhất 1 binh chủng > 0.")

        cid = (city_id if city_id is not None else tp.city_id).strip()
        state = self.fetch_state(city_id=cid or None, full_sync=True)
        bal_transfers: list[dict[str, Any]] = []
        if tp.auto_balance and len(selected) >= 2:
            bal_res = balance_selected_squads(
                self.gateway,
                cid,
                state,
                selected,
                notify=lambda m: self._append_log("thaophat", m),
            )
            bal_transfers = bal_res["transfers"]
            if bal_transfers:
                state = self.fetch_state(city_id=cid or None, full_sync=True)
        res = refill_selected_squads(
            self.gateway,
            cid,
            state,
            selected,
            {},
            refill_mode="shared",
            shared_targets=clean_shared,
            auto_recruit=tp.auto_recruit,
            reserve_pop=tp.recruit_reserve_pop,
            reserve_gold=tp.recruit_reserve_gold,
            notify=lambda m: self._append_log("thaophat", m),
        )
        if res["unmet_reasons"]:
            self._append_log(
                "thaophat",
                f"📋 Biên chế chung — mục chưa thể bù/bỏ qua: {'; '.join(res['unmet_reasons'])}.",
            )
        elif not res["refilled"] and not res["recruited"]:
            self._append_log("thaophat", "📋 Toàn bộ đội đã chọn đã đạt Biên chế chung (không cần bù thêm).")
        summary = self._refresh_military_summary(cid or None)
        return {**res, "transfers": bal_transfers, "state": summary}

    def manual_train_morale(
        self,
        *,
        army_ids: Optional[list[str]] = None,
        train_morale_goal: Optional[int] = None,
        city_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Gửi lệnh luyện sĩ khí thủ công cho các đội đã chọn theo đúng `train_morale_goal`."""
        raw_ids = army_ids if army_ids is not None else self.profile.thao_phat.army_ids
        seen: set[str] = set()
        selected_ids: list[str] = []
        for aid in raw_ids or []:
            s = str(aid).strip()
            if s and s not in seen:
                seen.add(s)
                selected_ids.append(s)
        selected_ids = selected_ids[:MAX_CAMPAIGN_ARMIES]
        if not selected_ids:
            raise ValueError("Chưa chọn đội quân nào — hãy tick ít nhất 1 đội trong danh sách.")

        goal = int(self.profile.thao_phat.train_morale_goal if train_morale_goal is None else train_morale_goal)
        if goal not in (0, 60, 80, 100):
            raise ValueError("Mục tiêu luyện sĩ khí không hợp lệ (chọn 0, 60, 80 hoặc 100).")

        cid = (city_id if city_id is not None else self.profile.thao_phat.city_id).strip()
        state = self.fetch_state(city_id=cid or None)
        started: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []

        for aid in selected_ids:
            res = train_army_morale(self.gateway, cid, state, aid, target_morale=goal)
            if res.get("started"):
                started.append(res)
                goal_lbl = f"gói {res['goal']}" if res.get("goal") else "1 lượt"
                self._append_log(
                    "thaophat",
                    f"🏋️ Luyện sĩ khí thủ công đội {res.get('officer') or aid} "
                    f"({res['morale_before']} → {goal_lbl}, {res['grain']} Lương).",
                )
                state = self.fetch_state(city_id=cid or None)
            else:
                skipped.append({"army_id": aid, **res})

        if not started:
            reason_map = {
                "no_slot": "hết suất trống Binh Trường",
                "army_not_found": "không tìm thấy đội",
                "wounded": "đội bị thương",
                "training": "đang luyện",
                "already_at_goal": "đã đạt mục tiêu",
                "low_grain": "thiếu Lương",
                "no_officer": "chưa có tướng",
                "no_troops": "không có quân",
            }
            details = ", ".join(
                f"{item['army_id']}: {reason_map.get(str(item.get('reason')), str(item.get('reason')))}"
                for item in skipped
            )
            self._append_log("thaophat", f"Không thể luyện sĩ khí thủ công ({details or 'không rõ lý do'}).")

        summary = self.summarize_state(city_id=cid or None)
        self._emit("state_updated", {"city_id": str(summary["city"].get("id") or ""), "state": summary})
        return {
            "started": started,
            "skipped": skipped,
            "goal": goal,
            "state": summary,
        }

    def inspect_arena(self, *, city_id: Optional[str] = None) -> dict[str, Any]:
        """Đọc trạng thái Lôi Đài & danh sách Võ tướng / Quan văn nhàn rỗi tại thành."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi đọc trạng thái Lôi Đài.")
        cid = (city_id if city_id is not None else self.profile.arena.city_id).strip() or None
        raw = self.gateway.get_arena(history="podium", city_id=cid)
        return summarize_arena_state(raw, self.profile.arena)

    def manual_arena_join(
        self,
        *,
        warrior_id: Optional[str] = None,
        scholar_id: Optional[str] = None,
        city_id: Optional[str] = None,
        auto_save_lineup: bool = True,
    ) -> dict[str, Any]:
        """Đăng ký thủ công Lôi Đài bằng cặp Võ tướng & Quan văn đã chọn."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi đăng ký Lôi Đài.")
        prof = self.profile.arena
        cid = (city_id if city_id is not None else prof.city_id).strip() or None
        wid = str(warrior_id if warrior_id is not None else prof.warrior_id).strip()
        sid = str(scholar_id if scholar_id is not None else prof.scholar_id).strip()
        if not wid or not sid:
            raise ValueError("Vui lòng chọn đủ cả Võ tướng và Quan văn.")

        arena = self.gateway.get_arena(history="podium", city_id=cid)
        if arena.get("phase") != "open" or arena.get("cancelled"):
            raise ValueError("Hiện không trong thời gian mở đăng ký Lôi Đài.")
        if isinstance(arena.get("mine"), dict):
            raise ValueError("Bạn đã đăng ký giải Lôi Đài này rồi.")
        if int(arena.get("count") or 0) >= ARENA_MAX_PLAYERS:
            raise ValueError(f"Lôi Đài đã đủ {ARENA_MAX_PLAYERS} Thành chủ.")

        officers = [o for o in (arena.get("officers") or []) if isinstance(o, dict)]
        w_obj = next((o for o in officers if str(o.get("id") or "") == wid and o.get("kind") == "Võ"), None)
        s_obj = next((o for o in officers if str(o.get("id") or "") == sid and o.get("kind") == "Văn"), None)
        if w_obj is None:
            raise ValueError("Võ tướng đã chọn không nhàn rỗi tại thành.")
        if s_obj is None:
            raise ValueError("Quan văn đã chọn không nhàn rỗi tại thành.")

        lineup = prof.to_server_lineup() if auto_save_lineup else None
        start_ms = int(arena.get("start") or 0)
        joined = self.gateway.arena_action(
            "join",
            start=start_ms,
            payload={"warrior": wid, "scholar": sid},
            city_id=cid,
        )
        w_name = str(w_obj.get("title") or wid)
        s_name = str(s_obj.get("title") or sid)
        prof.warrior_id = wid
        prof.warrior_name = w_name
        prof.scholar_id = sid
        prof.scholar_name = s_name
        if cid:
            prof.city_id = cid
        self.save_profile()
        self._append_log("arena", f"📝 Đã đăng ký Lôi Đài: {w_name} + {s_name}.")

        final_arena = joined if isinstance(joined, dict) else arena
        mine = final_arena.get("mine") if isinstance(final_arena.get("mine"), dict) else None
        if auto_save_lineup and lineup is not None and mine is not None and not lineups_equal(lineup, mine.get("lineup")):
            final_arena = self.gateway.arena_action(
                "save",
                start=start_ms,
                revision=int(mine.get("revision") or 0),
                payload={"lineup": lineup},
                city_id=cid,
            )
            self._append_log("arena", f"💾 Đã lưu biên chế Lôi Đài ({prof.total_troops():,} quân).")
        return {"arena": summarize_arena_state(final_arena, prof)}

    def manual_arena_save_lineup(self, *, city_id: Optional[str] = None) -> dict[str, Any]:
        """Lưu thủ công biên chế quân đội & quân giới lên Lôi Đài."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi lưu biên chế Lôi Đài.")
        prof = self.profile.arena
        cid = (city_id if city_id is not None else prof.city_id).strip() or None
        lineup = prof.to_server_lineup()
        arena = self.gateway.get_arena(history="podium", city_id=cid)
        if arena.get("phase") != "open" or arena.get("cancelled"):
            raise ValueError("Đã hết thời gian chỉnh sửa biên chế Lôi Đài.")
        mine = arena.get("mine") if isinstance(arena.get("mine"), dict) else None
        if mine is None:
            raise ValueError("Cần đăng ký Lôi Đài trước khi lưu biên chế.")
        updated = self.gateway.arena_action(
            "save",
            start=int(arena.get("start") or 0),
            revision=int(mine.get("revision") or 0),
            payload={"lineup": lineup},
            city_id=cid,
        )
        self._append_log("arena", f"💾 Đã lưu biên chế Lôi Đài ({prof.total_troops():,} quân).")
        return {"arena": summarize_arena_state(updated, prof)}

    def manual_arena_withdraw(self, *, city_id: Optional[str] = None) -> dict[str, Any]:
        """Rút đăng ký Lôi Đài thủ công trước giờ chốt."""
        if not self.logged_in or self.gateway is None:
            raise GatewayError("Cần đăng nhập trước khi rút đăng ký Lôi Đài.")
        prof = self.profile.arena
        cid = (city_id if city_id is not None else prof.city_id).strip() or None
        arena = self.gateway.get_arena(history="podium", city_id=cid)
        if arena.get("phase") != "open" or arena.get("cancelled"):
            raise ValueError("Hiện không thể rút đăng ký Lôi Đài.")
        mine = arena.get("mine") if isinstance(arena.get("mine"), dict) else None
        if mine is None:
            raise ValueError("Bạn chưa đăng ký giải Lôi Đài này.")
        updated = self.gateway.arena_action(
            "withdraw",
            start=int(arena.get("start") or 0),
            revision=int(mine.get("revision") or 0),
            city_id=cid,
        )
        self._append_log("arena", "🚪 Đã rút đăng ký Lôi Đài.")
        return {"arena": summarize_arena_state(updated, prof)}

    def inspect_battles(self, run_id: Optional[str] = None) -> dict[str, Any]:
        """Đọc danh sách các trận đang diễn ra & snapshot chi tiết của trận được chọn."""
        state = self.fetch_state(city_id=self.profile.thao_phat.city_id or None)
        missions = ((state.get("services") or {}).get("missions")) or {}
        now_ms = now_ms_from_state(state)
        runs = get_active_campaign_runs(missions)
        cfg = BattleTacticsConfig.from_profile(self.profile.battle)

        summaries: list[dict[str, Any]] = []
        selected: Optional[dict[str, Any]] = None
        wanted_id = str(run_id or "").strip()

        for r in runs:
            rid = str(r.get("command") or "")
            camp_id = str(r.get("camp") or "")
            phase = determine_campaign_phase(r, now_ms)
            camp_title = (
                CAMPAIGN_CATALOG.get(camp_id, {}).get("title")
                or MAN_CATALOG.get(camp_id, {}).get("title")
                or camp_id
                or "Chiến trường"
            )
            summaries.append(
                {
                    "run_id": rid,
                    "camp": camp_id,
                    "camp_title": camp_title,
                    "level": int(r.get("level") or 0),
                    "phase": phase,
                    "phase_label": BATTLE_PHASE_LABELS.get(phase, phase),
                }
            )

        target_run = None
        if wanted_id:
            target_run = next((r for r in runs if str(r.get("command") or "") == wanted_id), None)
        if target_run is None and runs:
            target_run = runs[0]

        if target_run is not None:
            tr_id = str(target_run.get("command") or "")
            owner = str(target_run.get("owner") or self.profile.thao_phat.city_id or "")
            detail: Optional[dict[str, Any]] = None
            if tr_id and self.gateway is not None:
                try:
                    detail = self.gateway.get_campaign_battle(tr_id, owner_city_id=owner or None)
                except GatewayError:
                    detail = None
            capture_ctx = extract_capture_context(state)
            selected = summarize_battle_snapshot(
                target_run, detail, now_ms, cfg, capture_ctx=capture_ctx
            )

        return {"runs": summaries, "selected": selected}

    def manual_change_formation(self, run_id: str, formation: str) -> dict[str, Any]:
        """Thao tác thủ công: đổi trận hình ngay cho toàn quân trong trận đang xem."""
        state = self.fetch_state(city_id=self.profile.thao_phat.city_id or None)
        missions = ((state.get("services") or {}).get("missions")) or {}
        run = next(
            (r for r in get_active_campaign_runs(missions) if str(r.get("command") or "") == str(run_id)),
            None,
        )
        if run is None:
            raise GatewayError("Không tìm thấy trận đấu đang diễn ra.", status=404)
        if self.gateway is None:
            raise GatewayError("Tài khoản chưa đăng nhập.")
        cfg = BattleTacticsConfig.from_profile(self.profile.battle)
        sent = apply_manual_formation(self.gateway, run, formation, cfg)
        self._append_log("battle", f"Đổi trận thủ công sang {FORMATIONS.get(formation, formation)} cho {sent} đạo quân.")
        return {"ok": True, "updated": sent}

    def manual_retreat_battle(self, run_id: str) -> dict[str, Any]:
        """Thao tác thủ công: rút quân cho trận đang xem."""
        state = self.fetch_state(city_id=self.profile.thao_phat.city_id or None)
        missions = ((state.get("services") or {}).get("missions")) or {}
        now_ms = now_ms_from_state(state)
        run = next(
            (r for r in get_active_campaign_runs(missions) if str(r.get("command") or "") == str(run_id)),
            None,
        )
        if run is None:
            raise GatewayError("Không tìm thấy trận đấu đang diễn ra.", status=404)
        if self.gateway is None:
            raise GatewayError("Tài khoản chưa đăng nhập.")
        action = retreat_battle(self.gateway, run, now_ms)
        self._append_log("battle", f"Đã gửi lệnh rút quân cho trận {run_id} ({action}).")
        return {"ok": True, "action": action}

    def stop_task(self, task_id: str) -> bool:
        with self._renew_lock:
            if task_id in self._resume_tasks:
                self._resume_tasks.remove(task_id)
        self._remove_persisted_task(task_id)
        ok = self.engine.stop(task_id)
        if task_id == "tutorial":
            with self._renew_lock:
                self._tutorial_waiting_reason = ""
        self._emit("status_changed", self.to_summary())
        return ok

    def stop_all(self) -> None:
        self._shutting_down = True
        self._stop_keepalive()
        self.engine.stop_all()

    def to_summary(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "username": self.entry.username,
            "server_id": self.entry.server_id,
            "base_url": self.entry.base_url,
            "proxy": self.entry.proxy,
            "logged_in": self.logged_in,
            "session_expired": self.session_expired,
            "session_expires_at": self.session_expires_at,
            "session_expires_label": _format_expiry_vn(self.session_expires_at),
            "last_renew_at": self.last_renew_at,
            "resume_tasks": list(self._resume_tasks),
            "user_id": self.session_info.user_id if self.session_info else "",
            "last_error": self.last_error,
            "profile_filename": self.profile_store.path.name,
            "tutorial_waiting_reason": self._tutorial_waiting_reason,
            "tutorial": (
                {**self._tutorial_summary, "waiting_reason": self._tutorial_waiting_reason}
                if self._tutorial_summary is not None
                else None
            ),
            "festival_journey": (
                dict(self._festival_journey_summary)
                if self._festival_journey_summary is not None
                else None
            ),
            "tasks": self.engine.snapshot_statuses(list(TASK_IDS)),
        }


class WorkspaceManager:
    """Quản lý tập trung nhiều tài khoản D-Game: Thiên Hạ."""

    def __init__(self, base_dir: Optional[Path] = None):
        self.base_dir = base_dir
        self._lock = threading.RLock()
        self._listeners: list[Callable[[str, str, dict[str, Any]], None]] = []
        self.cookie_store = SessionCookieStore(base_dir=base_dir)
        self.task_state_store = TaskStateStore(base_dir=base_dir)
        self.registry_store = AccountRegistryStore(base_dir=base_dir)
        self.registry: AccountRegistry = self.registry_store.load()
        self.sessions: dict[str, AccountSession] = {}
        self._login_jobs: dict[str, BrowserLoginJob] = {}
        for key, entry in self.registry.accounts.items():
            self.sessions[key] = self._make_session(entry)

    def _make_session(self, entry: AccountEntry) -> AccountSession:
        return AccountSession(
            entry,
            base_dir=self.base_dir,
            cookie_store=self.cookie_store,
            task_state_store=self.task_state_store,
            event_cb=self._broadcast,
            caller_lookup_cb=self.resolve_helper_gateway,
            helper_candidates_cb=self.list_helper_candidates,
            friendly_logins_cb=self.list_friendly_logins,
        )

    def resolve_helper_gateway(
        self,
        server_id: str,
        caller_key: str,
    ) -> tuple[Optional[DThienHaGateway], str, str]:
        with self._lock:
            sess = self.sessions.get(str(caller_key or "").strip())
        if sess is None:
            return None, caller_key, "Không tìm thấy hồ sơ tài khoản."
        if sess.entry.server_id.strip().upper() != str(server_id or "").strip().upper():
            return None, sess.key, f"Khác máy chủ ({sess.entry.server_id} ≠ {server_id})."
        if not sess.logged_in or sess.gateway is None:
            return None, sess.key, "Tài khoản chưa đăng nhập."
        if sess.session_expired:
            return None, sess.key, "Phiên đã hết hạn."
        return sess.gateway, sess.key, ""

    def list_helper_candidates(self, exclude_key: str, server_id: str) -> list[dict[str, Any]]:
        srv_up = str(server_id or "").strip().upper()
        out: list[dict[str, Any]] = []
        with self._lock:
            sessions = list(self.sessions.values())
        for sess in sessions:
            if sess.key == exclude_key:
                continue
            if sess.entry.server_id.strip().upper() != srv_up:
                continue
            out.append(
                {
                    "key": sess.key,
                    "username": sess.entry.username,
                    "server_id": sess.entry.server_id,
                    "logged_in": bool(sess.logged_in and not sess.session_expired),
                    "session_expired": bool(sess.session_expired),
                }
            )
        return out

    def list_friendly_logins(self, server_id: str) -> frozenset[str]:
        srv_up = str(server_id or "").strip().upper()
        names: set[str] = set()
        with self._lock:
            sessions = list(self.sessions.values())
        for sess in sessions:
            if sess.entry.server_id.strip().upper() != srv_up:
                continue
            names.update(sess.own_login_names())
        return frozenset(names)

    def subscribe(self, listener: Callable[[str, str, dict[str, Any]], None]) -> None:
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

    def unsubscribe(self, listener: Callable[[str, str, dict[str, Any]], None]) -> None:
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def _broadcast(self, account_key: str, event_type: str, payload: dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(account_key, event_type, payload)
            except Exception:
                pass

    def list_accounts(self) -> list[dict[str, Any]]:
        with self._lock:
            return [sess.to_summary() for sess in self.sessions.values()]

    def get_session(self, key: str) -> Optional[AccountSession]:
        with self._lock:
            return self.sessions.get(key)

    def _find_key_ci(self, username: str, server_id: str) -> Optional[str]:
        u_low = str(username or "").strip().lower()
        s_up = str(server_id or "S1").strip().upper()
        for existing_key, sess in self.sessions.items():
            if sess.entry.username.strip().lower() == u_low and sess.entry.server_id.strip().upper() == s_up:
                return existing_key
        return None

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
        with self._lock:
            existing_key = self._find_key_ci(entry.username, entry.server_id)
            if existing_key is not None:
                sess = self.sessions[existing_key]
                entry.username = sess.entry.username
                sess.entry = entry
                if sess.session is not None:
                    try:
                        apply_proxy_to_session(sess.session, entry.proxy, entry.proxy_user, entry.proxy_pass)
                    except ValueError:
                        pass
                key = existing_key
            else:
                key = entry.canonical_key
                sess = self._make_session(entry)
                self.sessions[key] = sess
            self.registry.accounts[key] = entry
            self.registry.last_account = key
            self.registry_store.save(self.registry)
        self._broadcast(key, "accounts_changed", {"accounts": self.list_accounts()})
        return sess

    def remove_account(self, key: str) -> bool:
        with self._lock:
            sess = self.sessions.pop(key, None)
            if sess is None:
                return False
            self.registry.accounts.pop(key, None)
            if self.registry.last_account == key:
                self.registry.last_account = next(iter(self.registry.accounts.keys()), "")
            self.registry_store.save(self.registry)
        sess.logout()
        try:
            self.cookie_store.delete_cookie(key)
        except OSError:
            pass
        try:
            self.task_state_store.delete_account(key)
        except OSError:
            pass
        self._broadcast(key, "accounts_changed", {"accounts": self.list_accounts()})
        return True

    def restore_saved_sessions(self) -> dict[str, bool]:
        with self._lock:
            sessions = list(self.sessions.items())
        targets = [(k, s) for k, s in sessions if self.cookie_store.load_cookie(k)]
        results: dict[str, bool] = {}
        if len(targets) > 1:
            with ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
                future_map = {
                    pool.submit(sess.restore_saved_session): key
                    for key, sess in targets
                }
                for fut, key in future_map.items():
                    try:
                        results[key] = fut.result() is not None
                    except Exception:
                        results[key] = False
        elif len(targets) == 1:
            key, sess = targets[0]
            try:
                results[key] = sess.restore_saved_session() is not None
            except Exception:
                results[key] = False
        if results:
            self._broadcast("", "accounts_changed", {"accounts": self.list_accounts()})
        return results

    def restore_saved_sessions_async(self) -> Optional[threading.Thread]:
        if not self.cookie_store.list_keys():
            return None
        thread = threading.Thread(
            target=self.restore_saved_sessions,
            name="dthienha-restore-sessions",
            daemon=True,
        )
        thread.start()
        return thread

    def start_browser_login(
        self,
        key: Optional[str] = None,
        *,
        username: str = "",
        server_id: str = "S1",
        proxy: str = "",
        proxy_user: str = "",
        proxy_pass: str = "",
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = 300.0,
        browser_path: Optional[str] = None,
    ) -> dict[str, Any]:
        target_key = str(key or "").strip()
        clean_user = str(username or "").strip()
        use_server = str(server_id or "S1").strip().upper()
        use_proxy = str(proxy or "").strip()
        use_proxy_user = str(proxy_user or "").strip()
        use_proxy_pass = str(proxy_pass or "")
        use_base_url = str(base_url or DEFAULT_BASE_URL).rstrip("/")
        sess: Optional[AccountSession] = None
        is_ephemeral_profile = False

        if target_key:
            sess = self.get_session(target_key)
            if sess is None:
                raise KeyError(f"Không tìm thấy tài khoản: {target_key}")
            expected_username = sess.entry.username
            use_server = sess.entry.server_id
            use_proxy = sess.entry.proxy
            use_proxy_user = sess.entry.proxy_user
            use_proxy_pass = sess.entry.proxy_pass
            use_base_url = sess.entry.base_url
            profile_dir = browser_profile_dir(sess.entry.username, sess.entry.server_id, base=self.base_dir)
        elif clean_user:
            with self._lock:
                existing_key = self._find_key_ci(clean_user, use_server)
                if existing_key is not None:
                    sess = self.sessions[existing_key]
            if sess is not None:
                target_key = sess.key
                expected_username = sess.entry.username
                use_proxy = use_proxy or sess.entry.proxy
                use_proxy_user = use_proxy_user or sess.entry.proxy_user
                use_proxy_pass = use_proxy_pass or sess.entry.proxy_pass
                use_base_url = use_base_url if base_url != DEFAULT_BASE_URL else sess.entry.base_url
                profile_dir = browser_profile_dir(sess.entry.username, use_server, base=self.base_dir)
            else:
                expected_username = clean_user
                target_key = AccountEntry(clean_user, use_server).canonical_key
                profile_dir = browser_profile_dir(clean_user, use_server, base=self.base_dir)
        else:
            expected_username = ""
            target_key = ""
            profile_dir = ephemeral_browser_profile_dir(use_server, base=self.base_dir)
            is_ephemeral_profile = True

        with self._lock:
            for existing_job in self._login_jobs.values():
                if existing_job.state == "running" and existing_job.target_key == target_key:
                    if is_ephemeral_profile:
                        shutil.rmtree(profile_dir, ignore_errors=True)
                    raise ValueError("Đang có một cửa sổ đăng nhập trình duyệt mở cho tài khoản này.")
            job_id = uuid.uuid4().hex[:12]
            job = BrowserLoginJob(
                job_id=job_id,
                target_key=target_key,
                state="running",
                message="Đang mở trình duyệt...",
            )
            self._login_jobs[job_id] = job
            initial_snapshot = job.to_dict()
        self._broadcast(target_key, "browser_login_updated", initial_snapshot)

        def _update_status(msg: str) -> None:
            snap: Optional[dict[str, Any]] = None
            with self._lock:
                if job.state == "running":
                    job.message = msg
                    snap = job.to_dict()
            if snap is not None:
                self._broadcast(target_key, "browser_login_updated", snap)

        def _worker() -> None:
            try:
                res: BrowserLoginResult = login_via_browser(
                    base_url=use_base_url,
                    server_id=use_server,
                    expected_username=expected_username,
                    profile_dir=profile_dir,
                    proxy=use_proxy,
                    proxy_user=use_proxy_user,
                    proxy_pass=use_proxy_pass,
                    browser_path=browser_path,
                    timeout_seconds=timeout_seconds,
                    cancel_event=job.cancel_event,
                    on_status=_update_status,
                )
                target_sess = sess
                if target_sess is None:
                    detected_user = res.session_info.login or expected_username or res.session_info.user_id
                    target_sess = self.upsert_account(
                        detected_user,
                        use_server,
                        proxy=use_proxy,
                        proxy_user=use_proxy_user,
                        proxy_pass=use_proxy_pass,
                        base_url=use_base_url,
                    )
                info = target_sess.login(cookie=res.cookie_header)
                with self._lock:
                    job.state = "succeeded"
                    job.account_key = target_sess.key
                    job.user_id = info.user_id if info is not None else ""
                    job.login = (info.login if info is not None else "") or target_sess.entry.username
                    job.message = f"Đăng nhập thành công: {job.login} ({target_sess.entry.server_id})."
                    snap = job.to_dict()
                self._broadcast(snap.get("account_key") or target_key, "browser_login_updated", snap)
            except BrowserLoginCancelledError as exc:
                with self._lock:
                    job.state = "cancelled"
                    job.error = str(exc)
                    job.message = str(exc)
                    snap = job.to_dict()
                self._broadcast(snap.get("account_key") or target_key, "browser_login_updated", snap)
            except (LoginError, TurnstileRequiredError, ValueError, OSError) as exc:
                with self._lock:
                    job.state = "failed"
                    job.error = str(exc)
                    job.message = str(exc)
                    snap = job.to_dict()
                if sess is not None:
                    sess.last_error = str(exc)
                self._broadcast(snap.get("account_key") or target_key, "browser_login_updated", snap)
            except Exception as exc:
                with self._lock:
                    job.state = "failed"
                    job.error = f"Lỗi không mong đợi: {exc}"
                    job.message = job.error
                    snap = job.to_dict()
                self._broadcast(snap.get("account_key") or target_key, "browser_login_updated", snap)
            finally:
                if is_ephemeral_profile:
                    shutil.rmtree(profile_dir, ignore_errors=True)

        thread = threading.Thread(target=_worker, name=f"dthienha-browser-login-{job_id}", daemon=True)
        thread.start()
        return initial_snapshot

    def get_browser_login_job(self, job_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            job = self._login_jobs.get(str(job_id))
            return job.to_dict() if job is not None else None

    def cancel_browser_login(self, job_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            job = self._login_jobs.get(str(job_id))
            if job is None:
                return None
            if job.state == "running":
                job.cancel_event.set()
                job.message = "Đang hủy đăng nhập trình duyệt..."
            snap = job.to_dict()
        self._broadcast(snap.get("account_key") or snap.get("target_key") or "", "browser_login_updated", snap)
        return snap

    def stop_all(self) -> None:
        with self._lock:
            jobs = list(self._login_jobs.values())
            sessions = list(self.sessions.values())
        for job in jobs:
            if job.state == "running":
                job.cancel_event.set()
        for sess in sessions:
            sess.stop_all()

    @staticmethod
    def catalogs() -> dict[str, Any]:
        return {
            "buildings": BUILDING_LABELS,
            "technologies": TECH_LABELS,
            "workshops": WORKSHOP_LABELS,
            "gears": GEAR_CATALOG,
            "gear_order": list(GEAR_ORDER),
            "campaigns": CAMPAIGN_LABELS,
            "man_tribes": MAN_CATALOG,
            "man_labels": MAN_LABELS,
            "man_order": list(MAN_ORDER),
            "man_tokens": MAN_TOKENS,
            "man_token_order": list(MAN_TOKEN_ORDER),
            "goi_man_default_near_radius": DEFAULT_GOI_MAN_NEAR_RADIUS,
            "goi_man_min_near_radius": MIN_GOI_MAN_NEAR_RADIUS,
            "goi_man_max_near_radius": MAX_GOI_MAN_NEAR_RADIUS,
            "goi_man_default_avoid_other_radius": DEFAULT_GOI_MAN_AVOID_OTHER_RADIUS,
            "goi_man_min_avoid_other_radius": MIN_GOI_MAN_AVOID_OTHER_RADIUS,
            "goi_man_max_avoid_other_radius": MAX_GOI_MAN_AVOID_OTHER_RADIUS,
            "goi_man_avoid_min_city_level": GOI_MAN_AVOID_MIN_CITY_LEVEL,
            "stage_modes": STAGE_MODES,
            "formations": FORMATIONS,
            "tactics": TACTICS,
            "advisor_plans": ADVISOR_PLAN_OPTIONS,
            "speedup_modes": SPEED_BUILD_MODES,
            "civic_aids": CIVIC_AID_LABELS,
            "train_morale_goals": TRAIN_MORALE_GOALS,
            "troop_kinds": TROOP_KINDS,
            "troop_order": list(TROOP_ORDER),
            "shared_troop_order": list(SHARED_TROOP_ORDER),
            "refill_modes": REFILL_MODES,
            "troop_load_weight": TROOP_LOAD_WEIGHT,
            "troop_main_gear_type": TROOP_MAIN_GEAR_TYPE,
            "army_formations": ARMY_FORMATIONS,
            "army_tactics": ARMY_TACTICS,
            "army_default_plans": ARMY_DEFAULT_PLAN_OPTIONS,
            "army_retreat_options": list(ARMY_RETREAT_OPTIONS),
            "target_modes": TARGET_MODES,
            "battle_phases": BATTLE_PHASE_LABELS,
            "arena_max_troops": ARENA_MAX_TROOPS,
            "arena_max_players": ARENA_MAX_PLAYERS,
            "arena_max_rounds": ARENA_MAX_ROUNDS,
            "arena_troop_kinds": ARENA_TROOP_KINDS,
            "arena_main_gear_type": ARENA_MAIN_GEAR_TYPE,
            "arena_gears": ARENA_GEARS,
            "arena_formations": ARENA_FORMATIONS,
            "arena_tactics": ARENA_TACTICS,
            "arena_default_plans": ARENA_DEFAULT_PLAN_OPTIONS,
            "arena_advisor_plans": ARENA_ADVISOR_PLANS,
            "arena_sessions": ARENA_SESSIONS,
            "arena_phases": ARENA_PHASE_LABELS,
            "arena_live_statuses": ARENA_LIVE_STATUS_LABELS,
            "tasks": TASK_LABELS,
            "log_channels": LOG_CHANNEL_LABELS,
        }
