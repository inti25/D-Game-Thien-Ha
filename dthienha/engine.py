"""Động cơ điều phối tác vụ nền (AutomationEngine & TaskRunnerThread)."""

import logging
import random
import threading
import time
from typing import Any, Callable, Optional

from .gateway import GatewayError, SessionExpiredError

logger = logging.getLogger("dthienha.engine")


class TaskStatus:
    STOPPED = "Đã dừng"
    STARTING = "Đang khởi động..."
    RUNNING = "Đang chạy..."
    WAITING = "Đang chờ..."
    STOPPING = "Đang dừng..."
    SESSION_EXPIRED = "Hết hạn phiên"
    COMPLETED = "Hoàn tất quy hoạch"
    ERROR = "Lỗi ngoại lệ"


_COMPLETED_CODES = frozenset(
    {
        "all_completed",
        "all_buildings_completed",
        "all_tech_completed",
        "all_craft_completed",
        "max_runs_reached",
        "arena_eliminated",
        "tutorial_completed",
    }
)


class TaskRunnerThread(threading.Thread):
    """Luồng nền thực thi tuần hoàn một tác vụ hoặc danh sách tác vụ theo từng thành."""

    def __init__(
        self,
        task_id: str,
        task: Any,
        interval: float = 15.0,
        jitter: float = 2.0,
        initial_delay: float = 0.0,
        log_cb: Optional[Callable[[str, str], None]] = None,
        status_cb: Optional[Callable[[str, str], None]] = None,
    ):
        super().__init__(name=f"DTHRunner-{task_id}", daemon=True)
        self.task_id = task_id
        self.task = task
        self.interval = max(1.0, float(interval))
        self.jitter = max(0.0, float(jitter))
        self.initial_delay = max(0.0, float(initial_delay))
        self.log_cb = log_cb or (lambda tid, msg: None)
        self.status_cb = status_cb or (lambda tid, st: None)
        self.stop_event = threading.Event()
        self.status = TaskStatus.STOPPED

    def _set_status(self, new_status: str) -> None:
        self.status = new_status
        self.status_cb(self.task_id, new_status)

    def _log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.log_cb(self.task_id, f"[{ts}] {msg}")

    def stop(self) -> None:
        if self.stop_event.is_set():
            return
        self.stop_event.set()
        self._set_status(TaskStatus.STOPPING)

    def wait_cycle(self, seconds: float, jitter: Optional[float] = None) -> bool:
        j = self.jitter if jitter is None else max(0.0, float(jitter))
        if seconds <= 3.0:
            actual_wait = max(1.0, seconds)
        else:
            actual_wait = max(3.0, seconds + random.uniform(-j, j))
        end_time = time.time() + actual_wait
        while time.time() < end_time and not self.stop_event.is_set():
            time.sleep(min(0.25, max(0.02, end_time - time.time())))
        return self.stop_event.is_set()

    def _run_one(self) -> tuple[str, Optional[float]]:
        if isinstance(self.task, (list, tuple)):
            if not self.task:
                return "all_completed", None
            all_done = True
            next_wait: Optional[float] = None
            for sub in list(self.task):
                if self.stop_event.is_set():
                    break
                res = sub.run_step()
                if res not in _COMPLETED_CODES:
                    all_done = False
                hint = getattr(sub, "suggested_wait_seconds", None)
                if callable(hint):
                    sec = hint()
                    if sec is not None:
                        next_wait = sec if next_wait is None else min(next_wait, sec)
            return ("all_completed" if all_done else "ok"), next_wait

        res = self.task.run_step()
        hint = getattr(self.task, "suggested_wait_seconds", None)
        wait_sec = hint() if callable(hint) else None
        return str(res), wait_sec

    def _notify_tasks_stopped(self) -> None:
        items = self.task if isinstance(self.task, (list, tuple)) else (self.task,)
        for sub in items:
            hook = getattr(sub, "on_stop", None)
            if callable(hook):
                try:
                    hook()
                except Exception:
                    pass

    def run(self) -> None:
        self._set_status(TaskStatus.RUNNING)
        self._log(f"Bắt đầu nhiệm vụ '{self.task_id}' (chu kỳ: {self.interval:.1f}s, jitter: ±{self.jitter:.1f}s).")
        try:
            if self.initial_delay > 0:
                self._set_status(TaskStatus.WAITING)
                if self.stop_event.wait(timeout=self.initial_delay):
                    return
            while not self.stop_event.is_set():
                self._set_status(TaskStatus.RUNNING)
                try:
                    res, hint_wait = self._run_one()
                except SessionExpiredError as exc:
                    self._log(f"Phiên đăng nhập hết hạn hoặc bị thay thế: {exc}. Tạm dừng nhiệm vụ.")
                    self._set_status(TaskStatus.SESSION_EXPIRED)
                    return
                except GatewayError as exc:
                    self._log(f"Lỗi API: {exc}")
                    self._set_status(TaskStatus.WAITING)
                    if self.wait_cycle(max(self.interval, 15.0)):
                        break
                    continue
                except Exception as exc:
                    logger.exception(f"Lỗi ngoại lệ trong nhiệm vụ '{self.task_id}': {exc}")
                    self._log(f"Lỗi ngoại lệ: {exc}")
                    self._set_status(TaskStatus.ERROR)
                    if self.wait_cycle(max(self.interval, 20.0)):
                        break
                    continue

                if res in _COMPLETED_CODES:
                    self._log(f"Nhiệm vụ '{self.task_id}' đã hoàn tất ({res}).")
                    self._set_status(TaskStatus.COMPLETED)
                    return

                if self.stop_event.is_set():
                    break

                self._set_status(TaskStatus.WAITING)
                wait_for = self.interval
                if hint_wait is not None and hint_wait > 0:
                    wait_for = max(2.0, min(max(self.interval * 4, 60.0), float(hint_wait)))
                if self.wait_cycle(wait_for):
                    break
        finally:
            self._notify_tasks_stopped()
            if self.status not in (TaskStatus.COMPLETED, TaskStatus.SESSION_EXPIRED):
                self._set_status(TaskStatus.STOPPED)
            self._log(f"Nhiệm vụ '{self.task_id}' đã dừng.")


class AutomationEngine:
    """Bộ điều phối tập trung các tác vụ nền của một tài khoản."""

    def __init__(
        self,
        log_cb: Optional[Callable[[str, str], None]] = None,
        status_cb: Optional[Callable[[str, str], None]] = None,
    ):
        self._lock = threading.RLock()
        self._runners: dict[str, TaskRunnerThread] = {}
        self._statuses: dict[str, str] = {}
        self._log_cb = log_cb or (lambda tid, msg: None)
        self._status_cb = status_cb or (lambda tid, st: None)

    def _on_status(self, task_id: str, status: str) -> None:
        with self._lock:
            self._statuses[task_id] = status
        self._status_cb(task_id, status)

    def start(
        self,
        task_id: str,
        task: Any,
        *,
        interval: float = 15.0,
        jitter: float = 2.0,
        initial_delay: float = 0.0,
    ) -> bool:
        with self._lock:
            existing = self._runners.get(task_id)
            if existing is not None and existing.is_alive():
                return False
            runner = TaskRunnerThread(
                task_id=task_id,
                task=task,
                interval=interval,
                jitter=jitter,
                initial_delay=initial_delay,
                log_cb=self._log_cb,
                status_cb=self._on_status,
            )
            self._runners[task_id] = runner
            self._statuses[task_id] = TaskStatus.STARTING
            runner.start()
            return True

    def stop(self, task_id: str, timeout: float = 5.0) -> bool:
        with self._lock:
            runner = self._runners.get(task_id)
            if runner is None or not runner.is_alive():
                self._statuses[task_id] = TaskStatus.STOPPED
                return False
            runner.stop()
        runner.join(timeout=timeout)
        return True

    def stop_all(self, timeout: float = 5.0) -> None:
        with self._lock:
            runners = list(self._runners.values())
            for r in runners:
                if r.is_alive() and not r.stop_event.is_set():
                    r.stop()
        for r in runners:
            if r.is_alive():
                r.join(timeout=timeout)

    def is_running(self, task_id: str) -> bool:
        with self._lock:
            r = self._runners.get(task_id)
            return r is not None and r.is_alive()

    def update_interval(self, task_id: str, interval: float) -> bool:
        with self._lock:
            runner = self._runners.get(task_id)
            if runner is None or not runner.is_alive():
                return False
            runner.interval = max(1.0, float(interval))
            return True

    def get_status(self, task_id: str) -> str:
        with self._lock:
            return self._statuses.get(task_id, TaskStatus.STOPPED)

    def snapshot_statuses(self, task_ids: Optional[list[str]] = None) -> dict[str, dict[str, Any]]:
        with self._lock:
            ids = task_ids if task_ids is not None else sorted(set(self._runners) | set(self._statuses))
            out: dict[str, dict[str, Any]] = {}
            for tid in ids:
                r = self._runners.get(tid)
                out[tid] = {
                    "running": bool(r is not None and r.is_alive()),
                    "status": self._statuses.get(tid, TaskStatus.STOPPED),
                }
            return out
