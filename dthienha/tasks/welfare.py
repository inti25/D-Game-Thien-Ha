"""Tác vụ tự động nhận Phúc lợi (Bổng lộc hằng ngày & Quà Online).

- Bổng lộc: đọc `state.lord.stipend`, gọi `POST /api/lord/stipend` (bỏ qua tạm khi `needsGoldRoom > 0`).
- Quà Online: gửi nhịp `POST /api/gifts/pulse` kèm `visit` UUID định kỳ và chỉ nhận các mốc
  `kind="online"` (1, 5, 10, 20, 30, 45, 60 phút) qua `POST /api/gifts/claim`.
  Cố ý bỏ qua `login` (7 ngày) và `opening` (mở server) để tránh tràn kho Thành Chính.
- Khi đã hoàn tất cả hai mục được bật trong ngày, chuyển sang chế độ chờ nhẹ (không gọi HTTP)
  cho đến qua mốc 00:00 giờ Việt Nam hoặc `resetAt` của máy chủ.
"""

from datetime import datetime, timedelta, timezone
import logging
import threading
import time
from typing import Callable, Optional, Union
import uuid

from ..catalog import ONLINE_GIFT_STEPS
from ..gateway import DThienHaGateway, GatewayError, SessionExpiredError
from ..profile import WelfareProfile

logger = logging.getLogger("dthienha.tasks.welfare")

_VN_TZ = timezone(timedelta(hours=7))
# Đặt dưới 60s để TaskRunnerThread.wait_cycle(60.0) với jitter ±2s (58..62s) không bỏ lỡ lượt recheck
_STIPEND_RECHECK_INTERVAL_MS = 55_000


def _vn_day_key(ts_ms: int) -> int:
    dt = datetime.fromtimestamp(int(ts_ms) / 1000.0, tz=_VN_TZ)
    return dt.year * 10000 + dt.month * 100 + dt.day


class WelfareTask:
    """Tác vụ nền tự động nhận Bổng lộc và Quà Online."""

    def __init__(
        self,
        gateway: DThienHaGateway,
        config: Union[WelfareProfile, Callable[[], WelfareProfile]],
        *,
        notify: Callable[[str], None] = print,
        clock_ms_fn: Optional[Callable[[], int]] = None,
        async_close: bool = False,
    ):
        self.gateway = gateway
        self._config_src = config
        self.notify = notify
        self._clock_ms_fn = clock_ms_fn or (lambda: int(time.time() * 1000))
        self._async_close = bool(async_close)

        self._visit_id: Optional[str] = None
        self._pulse_confirmed: bool = False
        self._stopped_by_expiry: bool = False

        self._clock_offset_ms: int = 0
        self._stipend_done_day: Optional[int] = None
        self._last_stipend_check_ms: Optional[int] = None
        self._last_gold_room_notice: Optional[tuple[int, int]] = None

        self._online_done_day: Optional[int] = None
        self._online_reset_at_ms: Optional[int] = None

        self._next_wait_s: Optional[float] = None

    def _cfg(self) -> WelfareProfile:
        if callable(self._config_src):
            return self._config_src()
        return self._config_src

    def _now_ms(self) -> int:
        return int(self._clock_ms_fn())

    def _eff_now_ms(self) -> int:
        return self._now_ms() + self._clock_offset_ms

    def _sync_server_clock(self, server_ms: object) -> None:
        if server_ms is None:
            return
        try:
            srv = int(server_ms)
        except (TypeError, ValueError):
            return
        if srv > 0:
            self._clock_offset_ms = srv - self._now_ms()

    def _handle_session_expired(self) -> None:
        self._stopped_by_expiry = True
        self._visit_id = None
        self._pulse_confirmed = False

    def suggested_wait_seconds(self) -> Optional[float]:
        return self._next_wait_s

    def _close_visit(self, *, async_mode: bool = False) -> None:
        vid = self._visit_id
        confirmed = self._pulse_confirmed
        self._visit_id = None
        self._pulse_confirmed = False
        if not vid or not confirmed or self._stopped_by_expiry:
            return

        def _send_close() -> None:
            try:
                self.gateway.pulse_gifts(vid, closing=True)
            except Exception:
                pass

        if async_mode:
            threading.Thread(target=_send_close, name="dth-welfare-close", daemon=True).start()
        else:
            _send_close()

    def on_stop(self) -> None:
        """Gửi tín hiệu `closing: true` khi dừng tác vụ (bỏ qua nếu hết hạn phiên)."""
        if self._stopped_by_expiry:
            self._visit_id = None
            self._pulse_confirmed = False
            return
        self._close_visit(async_mode=self._async_close)

    def _handle_day_rollover(self, now_ms: int, today_vn: int) -> None:
        if self._stipend_done_day is not None and self._stipend_done_day != today_vn:
            self._stipend_done_day = None
            self._last_stipend_check_ms = None
            self._last_gold_room_notice = None

        if self._online_reset_at_ms is not None:
            if now_ms >= self._online_reset_at_ms:
                self._online_done_day = None
                self._online_reset_at_ms = None
                self._close_visit()
        elif self._online_done_day is not None and self._online_done_day != today_vn:
            self._online_done_day = None
            self._close_visit()

    def _check_and_claim_stipend(self, now_ms: int, today_vn: int) -> bool:
        """Kiểm tra và nhận Bổng lộc nếu sẵn sàng.

        Trả về `True` CHỈ KHI vừa nhận Bổng lộc thành công.
        """
        if self._stipend_done_day == today_vn:
            return False

        # Nếu vừa kiểm tra và bị đầy kho Vàng, giữ nhịp throttle 55s để không spam GET /api/state
        if (
            self._last_stipend_check_ms is not None
            and (now_ms - self._last_stipend_check_ms) < _STIPEND_RECHECK_INTERVAL_MS
            and self._last_gold_room_notice is not None
            and self._last_gold_room_notice[0] == today_vn
        ):
            return False

        self._last_stipend_check_ms = now_ms
        try:
            state = self.gateway.get_state()
        except SessionExpiredError:
            self._handle_session_expired()
            raise
        except GatewayError as exc:
            self.notify(f"🎁 Không kiểm tra được Bổng lộc: {exc}")
            return False

        world_clock = ((state.get("world") if isinstance(state, dict) else None) or {}).get("clock")
        if isinstance(world_clock, dict) and world_clock.get("now") is not None:
            self._sync_server_clock(world_clock.get("now"))

        lord = state.get("lord") if isinstance(state, dict) else None
        stipend = lord.get("stipend") if isinstance(lord, dict) else None
        if not isinstance(stipend, dict):
            return False

        if stipend.get("asOf") is not None:
            self._sync_server_clock(stipend.get("asOf"))
        eff_day_key = _vn_day_key(self._eff_now_ms())

        if not stipend.get("available"):
            self._stipend_done_day = eff_day_key
            self._last_gold_room_notice = None
            return False

        try:
            needs_room = max(0, int(stipend.get("needsGoldRoom") or 0))
        except (TypeError, ValueError):
            needs_room = 0

        if needs_room > 0:
            notice_key = (eff_day_key, needs_room)
            if self._last_gold_room_notice != notice_key:
                self._last_gold_room_notice = notice_key
                self.notify(
                    f"🎁 Tạm bỏ qua Bổng lộc: ngân khố Vàng Thành Chính cần giải phóng thêm {needs_room:,} Vàng."
                )
            return False

        raw_day = stipend.get("day")
        try:
            day_num = int(raw_day)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return False

        reward = stipend.get("reward") if isinstance(stipend.get("reward"), dict) else {}
        try:
            gold_amt = int(reward.get("gold") or 0)
        except (TypeError, ValueError):
            gold_amt = 0

        try:
            self.gateway.claim_stipend(day_num)
        except SessionExpiredError:
            self._handle_session_expired()
            raise
        except GatewayError as exc:
            self.notify(f"🎁 Không nhận được Bổng lộc: {exc}")
            return False

        self._stipend_done_day = eff_day_key
        self._last_gold_room_notice = None
        gold_txt = f" (+{gold_amt:,} Vàng)" if gold_amt > 0 else ""
        self.notify(f"🎁 Đã tự nhận Bổng lộc ngày {day_num}{gold_txt} về Thành Chính.")
        return True

    def _pulse_and_claim_online_gifts(self, today_vn: int) -> bool:
        """Gửi nhịp `gifts/pulse` và nhận toàn bộ mốc Quà Online đủ điều kiện.

        Trả về `True` CHỈ KHI có ít nhất 1 mốc Quà Online vừa được nhận thành công.
        """
        if not self._visit_id:
            self._visit_id = str(uuid.uuid4())
            self._pulse_confirmed = False

        try:
            resp = self.gateway.pulse_gifts(self._visit_id)
        except SessionExpiredError:
            self._handle_session_expired()
            raise
        except GatewayError as exc:
            self._visit_id = None
            self._pulse_confirmed = False
            self.notify(f"🎁 Lỗi gửi nhịp Quà Online: {exc}")
            return False

        self._pulse_confirmed = True
        gifts = resp.get("gifts") if isinstance(resp.get("gifts"), dict) else resp
        if not isinstance(gifts, dict):
            return False

        reset_at = gifts.get("resetAt")
        if reset_at is not None:
            try:
                self._online_reset_at_ms = int(reset_at)
            except (TypeError, ValueError):
                pass

        try:
            total_sec = int(gifts.get("total") or 0)
        except (TypeError, ValueError):
            total_sec = 0

        raw_claimed = gifts.get("onlineClaimed")
        claimed: set[int] = set()
        if isinstance(raw_claimed, (list, tuple, set)):
            for x in raw_claimed:
                try:
                    claimed.add(int(x))
                except (TypeError, ValueError):
                    pass

        gift_day = gifts.get("day")
        try:
            gift_day_int: Optional[int] = int(gift_day) if gift_day is not None else None
        except (TypeError, ValueError):
            gift_day_int = None

        claimed_any = False
        if gift_day_int is not None:
            for step in ONLINE_GIFT_STEPS:
                if step in claimed or total_sec < step * 60:
                    continue
                try:
                    self.gateway.claim_gift("online", step, gift_day_int)
                except SessionExpiredError:
                    self._handle_session_expired()
                    raise
                except GatewayError as exc:
                    self.notify(f"🎁 Không nhận được Quà Online mốc {step} phút: {exc}")
                    continue
                claimed.add(step)
                claimed_any = True
                self.notify(f"🎁 Đã tự nhận Quà Online mốc {step} phút về Thành Chính.")

        if all(step in claimed for step in ONLINE_GIFT_STEPS):
            self._online_done_day = today_vn
            self._close_visit()
            self.notify("🎁 Đã nhận đủ 7/7 mốc Quà Online hôm nay — tạm chờ qua 00:00 giờ VN.")
        return claimed_any

    def run_step(self) -> str:
        cfg = self._cfg()
        if not cfg.enabled:
            self._close_visit()
            self._next_wait_s = 30.0
            return "welfare_disabled"

        now_ms = self._eff_now_ms()
        today_vn = _vn_day_key(now_ms)
        self._handle_day_rollover(now_ms, today_vn)

        if not cfg.auto_online_gift:
            self._close_visit()

        stipend_needed = bool(cfg.auto_stipend and self._stipend_done_day != today_vn)
        online_needed = bool(cfg.auto_online_gift and self._online_done_day != today_vn)

        if not stipend_needed and not online_needed:
            self._close_visit()
            self._next_wait_s = 60.0
            return "welfare_standby"

        claimed_stipend = False
        claimed_online = False
        if stipend_needed:
            claimed_stipend = self._check_and_claim_stipend(now_ms, today_vn)
            # Cập nhật lại today_vn nếu server clock vừa hiệu chỉnh qua mốc 00:00 VN
            today_vn = _vn_day_key(self._eff_now_ms())
        if online_needed:
            claimed_online = self._pulse_and_claim_online_gifts(today_vn)

        still_online = bool(cfg.auto_online_gift and self._online_done_day != today_vn)
        if still_online:
            self._next_wait_s = max(10.0, float(cfg.interval_seconds))
        else:
            self._next_wait_s = 60.0

        if claimed_stipend or claimed_online:
            return "welfare_updated"
        return "welfare_ok"
