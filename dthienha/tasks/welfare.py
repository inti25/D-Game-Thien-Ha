"""Tác vụ tự động nhận Phúc lợi (Bổng lộc, Quà Online & Hành trình Đèn Sao).

- Bổng lộc: đọc `state.lord.stipend`, gọi `POST /api/lord/stipend` (bỏ qua tạm khi `needsGoldRoom > 0`).
- Quà Online: gửi nhịp `POST /api/gifts/pulse` kèm `visit` UUID định kỳ và chỉ nhận các mốc
  `kind="online"` (1, 5, 10, 20, 30, 45, 60 phút) qua `POST /api/gifts/claim`.
  Cố ý bỏ qua `login` (7 ngày) và `opening` (mở server) để tránh tràn kho Thành Chính.
- Hành trình Đèn Sao: đọc `GET /api/festival`, tự xả hết lượt gieo xúc xắc miễn phí qua
  `POST /api/festival` (`action="roll"`), sau đó ngủ nhẹ tới mốc `nextRoll` của máy chủ.
  Cố ý không tự mở rương (`action="chest"`) và không tự đổi quà (`action="buy"`).
- Khi các mục đang bật đều hoàn tất / đang chờ hồi lượt, chuyển sang chế độ chờ nhẹ (không gọi HTTP).
"""

from datetime import datetime, timedelta, timezone
import logging
import threading
import time
from typing import Any, Callable, Optional, Union
import uuid

from ..catalog import (
    FESTIVAL_DICE_BOARD_SIZE,
    FESTIVAL_DICE_MAX_ROLLS,
    FESTIVAL_DICE_TILE_LABELS,
    ONLINE_GIFT_STEPS,
)
from ..gateway import DThienHaGateway, GatewayError, SessionExpiredError
from ..profile import WelfareProfile

logger = logging.getLogger("dthienha.tasks.welfare")

_VN_TZ = timezone(timedelta(hours=7))
# Đặt dưới 60s để TaskRunnerThread.wait_cycle(60.0) với jitter ±2s (58..62s) không bỏ lỡ lượt recheck
_STIPEND_RECHECK_INTERVAL_MS = 55_000
_FESTIVAL_INACTIVE_RECHECK_MS = 21_600_000  # 6 giờ
_FESTIVAL_ERROR_RECHECK_MS = 60_000
_FESTIVAL_NEXT_ROLL_BUFFER_MS = 2_000
_FESTIVAL_MAX_ROLLS_PER_STEP = 15


def _vn_day_key(ts_ms: int) -> int:
    dt = datetime.fromtimestamp(int(ts_ms) / 1000.0, tz=_VN_TZ)
    return dt.year * 10000 + dt.month * 100 + dt.day


def _non_neg_int(val: Any) -> int:
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError):
        return 0


def _opt_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def parse_festival_journey(data: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Chuẩn hóa payload `GET/POST /api/festival` thành thông tin Hành trình Đèn Sao."""
    if not isinstance(data, dict):
        return {
            "available": False,
            "phase": "",
            "active": False,
            "steps": 0,
            "lap": 1,
            "tile": 0,
            "rolls": 0,
            "max_rolls": FESTIVAL_DICE_MAX_ROLLS,
            "seals": 0,
            "next_roll_ms": 0,
            "now_ms": 0,
            "start_ms": 0,
            "end_ms": 0,
            "close_ms": 0,
            "day": None,
            "revision": None,
        }

    phase = str(data.get("phase") or "").strip()
    journey = data.get("journey") if isinstance(data.get("journey"), dict) else {}
    available = bool(phase) and isinstance(data.get("journey"), dict)
    steps = _non_neg_int(journey.get("steps"))
    lap = 1 + (steps // FESTIVAL_DICE_BOARD_SIZE)
    tile = ((steps - 1) % FESTIVAL_DICE_BOARD_SIZE) + 1 if steps > 0 else 0
    rolls = _non_neg_int(journey.get("rolls"))
    seals = _non_neg_int(data.get("seals"))

    return {
        "available": available,
        "phase": phase,
        "active": phase == "active",
        "steps": steps,
        "lap": lap,
        "tile": tile,
        "rolls": rolls,
        "max_rolls": FESTIVAL_DICE_MAX_ROLLS,
        "seals": seals,
        "next_roll_ms": _non_neg_int(data.get("nextRoll")),
        "now_ms": _non_neg_int(data.get("now")),
        "start_ms": _non_neg_int(data.get("start")),
        "end_ms": _non_neg_int(data.get("end")),
        "close_ms": _non_neg_int(data.get("close")),
        "day": _opt_int(data.get("day")),
        "revision": _opt_int(data.get("revision")),
    }


def summarize_festival_journey(gateway: DThienHaGateway) -> Optional[dict[str, Any]]:
    """Đọc tóm tắt tiến độ Hành trình Đèn Sao an toàn cho API/UI."""
    if not hasattr(gateway, "get_festival"):
        return None
    try:
        raw = gateway.get_festival()
    except SessionExpiredError:
        raise
    except GatewayError:
        return None
    return parse_festival_journey(raw)


def _format_roll_log(receipt: dict[str, Any], summary: dict[str, Any]) -> str:
    n = _non_neg_int(receipt.get("n"))
    hit = bool(receipt.get("hit"))
    k = _non_neg_int(receipt.get("k"))
    award = _non_neg_int(receipt.get("award"))
    gift = str(receipt.get("gift") or "").strip()
    target = _non_neg_int(receipt.get("target"))
    tile = target or (FESTIVAL_DICE_BOARD_SIZE if hit else int(summary.get("tile") or 0))
    lap = max(1, int(summary.get("lap") or 1))
    tile_label = "⭐ Qua Đỉnh sao!" if hit else FESTIVAL_DICE_TILE_LABELS.get(k, "Đường tuyết")

    rewards: list[str] = []
    if award > 0:
        rewards.append(f"+{award:,} Ấn")
    res_chests = (1 if hit else 0) + (1 if gift == "res" else 0)
    if res_chests == 1:
        rewards.append("+Rương tài nguyên")
    elif res_chests > 1:
        rewards.append(f"+{res_chests} Rương tài nguyên")
    dc_chests = (1 if receipt.get("dc") else 0) + (1 if gift == "dc" else 0)
    if dc_chests == 1:
        rewards.append("+Rương DCoin")
    elif dc_chests > 1:
        rewards.append(f"+{dc_chests} Rương DCoin")

    reward_txt = " | ".join(rewards) if rewards else "Không có thưởng thêm"
    rolls = int(summary.get("rolls") or 0)
    max_rolls = int(summary.get("max_rolls") or FESTIVAL_DICE_MAX_ROLLS)
    return (
        f"🏮 Đèn Sao: Gieo được {n} → Ô {tile} (Vòng {lap} · {tile_label}) "
        f"| {reward_txt} | Còn {rolls}/{max_rolls} lượt"
    )


class WelfareTask:
    """Tác vụ nền tự động nhận Bổng lộc, Quà Online và gieo xúc xắc Hành trình Đèn Sao."""

    def __init__(
        self,
        gateway: DThienHaGateway,
        config: Union[WelfareProfile, Callable[[], WelfareProfile]],
        *,
        notify: Callable[[str], None] = print,
        clock_ms_fn: Optional[Callable[[], int]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
        roll_spacing_s: float = 1.5,
        on_festival_update: Optional[Callable[[dict[str, Any]], None]] = None,
        async_close: bool = False,
    ):
        self.gateway = gateway
        self._config_src = config
        self.notify = notify
        self._clock_ms_fn = clock_ms_fn or (lambda: int(time.time() * 1000))
        self._sleep_fn = sleep_fn
        self._roll_spacing_s = max(0.0, float(roll_spacing_s))
        self._on_festival_update = on_festival_update
        self._async_close = bool(async_close)

        self._visit_id: Optional[str] = None
        self._pulse_confirmed: bool = False
        self._stopped_by_expiry: bool = False
        self._stop_event = threading.Event()

        self._clock_offset_ms: int = 0
        self._stipend_done_day: Optional[int] = None
        self._last_stipend_check_ms: Optional[int] = None
        self._last_gold_room_notice: Optional[tuple[int, int]] = None

        self._online_done_day: Optional[int] = None
        self._online_reset_at_ms: Optional[int] = None

        self._festival_next_check_ms: Optional[int] = None
        self._festival_phase_logged: Optional[str] = None
        self._festival_day_seen: Optional[int] = None
        self._festival_enabled_prev: Optional[bool] = None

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

    def _emit_festival_update(self, summary: dict[str, Any]) -> None:
        cb = self._on_festival_update
        if cb is None:
            return
        try:
            cb(dict(summary))
        except Exception:
            pass

    def _wait_roll_spacing(self) -> bool:
        """Nghỉ ngắn giữa 2 lượt gieo liên tiếp. Trả True nếu bị dừng giữa chừng."""
        if self._stop_event.is_set():
            return True
        if self._roll_spacing_s <= 0:
            return False
        if self._sleep_fn is not None:
            self._sleep_fn(self._roll_spacing_s)
            return self._stop_event.is_set()
        return self._stop_event.wait(timeout=self._roll_spacing_s)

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
        """Dừng chờ giữa các lượt gieo và gửi `closing: true` (bỏ qua nếu hết hạn phiên)."""
        self._stop_event.set()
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

        if (
            self._festival_day_seen is not None
            and self._festival_day_seen != today_vn
            and self._festival_phase_logged is not None
        ):
            self._festival_next_check_ms = None
            self._festival_phase_logged = None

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

    def _refresh_festival_snapshot(self) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
        try:
            raw = self.gateway.get_festival()
        except SessionExpiredError:
            self._handle_session_expired()
            raise
        except GatewayError as exc:
            self._festival_next_check_ms = self._eff_now_ms() + _FESTIVAL_ERROR_RECHECK_MS
            self.notify(f"🏮 Không kiểm tra được Hành trình Đèn Sao: {exc}")
            return None
        if isinstance(raw, dict) and raw.get("now") is not None:
            self._sync_server_clock(raw.get("now"))
        summary = parse_festival_journey(raw)
        self._emit_festival_update(summary)
        self._festival_day_seen = _vn_day_key(self._eff_now_ms())
        return raw, summary

    def _schedule_inactive_festival(self, summary: dict[str, Any]) -> None:
        phase = str(summary.get("phase") or "")
        eff_now = self._eff_now_ms()
        if phase == "before":
            if self._festival_phase_logged != "before":
                self._festival_phase_logged = "before"
                self.notify("🏮 Hành trình Đèn Sao chưa mở — tạm chờ tới giờ khai hội.")
            start_ms = int(summary.get("start_ms") or 0)
            if start_ms > eff_now:
                self._festival_next_check_ms = min(start_ms, eff_now + _FESTIVAL_INACTIVE_RECHECK_MS)
            else:
                self._festival_next_check_ms = eff_now + _FESTIVAL_ERROR_RECHECK_MS
            return

        log_key = phase or "unavailable"
        if self._festival_phase_logged != log_key:
            self._festival_phase_logged = log_key
            if phase == "shop":
                self.notify("🏮 Hành trình Đèn Sao đã kết thúc (giai đoạn đổi quà) — tạm chờ.")
            else:
                self.notify("🏮 Hành trình Đèn Sao hiện không mở — tạm chờ.")
        self._festival_next_check_ms = eff_now + _FESTIVAL_INACTIVE_RECHECK_MS

    def _execute_festival_roll(
        self,
        summary: dict[str, Any],
    ) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]], bool]:
        """Gửi lệnh gieo xúc xắc kèm retry an toàn (timeout giữ command, lệch revision đồng bộ lại).

        Trả về `(resp, updated_summary, should_stop_loop)`.
        """
        revision = summary.get("revision")
        day = summary.get("day")
        if revision is None or day is None:
            self._festival_next_check_ms = self._eff_now_ms() + _FESTIVAL_ERROR_RECHECK_MS
            return None, summary, True

        cmd = str(uuid.uuid4())
        try:
            resp = self.gateway.festival_action("roll", revision=int(revision), day=int(day), command=cmd)
            return resp, None, False
        except SessionExpiredError:
            self._handle_session_expired()
            raise
        except GatewayError as first_exc:
            # Lỗi mạng/timeout: thử lại đúng 1 lần với cùng `command` UUID để tránh gieo đúp
            if first_exc.status == 0:
                try:
                    resp = self.gateway.festival_action("roll", revision=int(revision), day=int(day), command=cmd)
                    return resp, None, False
                except SessionExpiredError:
                    self._handle_session_expired()
                    raise
                except GatewayError as retry_exc:
                    self._festival_next_check_ms = self._eff_now_ms() + _FESTIVAL_ERROR_RECHECK_MS
                    self.notify(f"🏮 Không gieo được xúc xắc Đèn Sao: {retry_exc}")
                    return None, summary, True

            # Lỗi khác (VD lệch revision 409): đồng bộ lại trạng thái 1 lần rồi thử lại nếu vẫn còn lượt
            refreshed = self._refresh_festival_snapshot()
            if refreshed is None:
                return None, summary, True
            _raw, new_summary = refreshed
            if new_summary.get("phase") != "active":
                self._schedule_inactive_festival(new_summary)
                return None, new_summary, True
            new_rev = new_summary.get("revision")
            new_day = new_summary.get("day")
            if int(new_summary.get("rolls") or 0) <= 0 or new_rev is None or new_day is None:
                return None, new_summary, True
            try:
                resp = self.gateway.festival_action(
                    "roll",
                    revision=int(new_rev),
                    day=int(new_day),
                    command=str(uuid.uuid4()),
                )
                return resp, new_summary, False
            except SessionExpiredError:
                self._handle_session_expired()
                raise
            except GatewayError as retry_exc:
                self._festival_next_check_ms = self._eff_now_ms() + _FESTIVAL_ERROR_RECHECK_MS
                self.notify(f"🏮 Không gieo được xúc xắc Đèn Sao: {retry_exc}")
                return None, new_summary, True

    def _check_and_roll_festival_dice(self) -> bool:
        """Kiểm tra và xả toàn bộ lượt gieo xúc xắc Hành trình Đèn Sao đang có.

        Trả về `True` CHỈ KHI có ít nhất 1 lượt gieo thành công.
        """
        refreshed = self._refresh_festival_snapshot()
        if refreshed is None:
            return False
        _raw, summary = refreshed

        if summary.get("phase") != "active":
            self._schedule_inactive_festival(summary)
            return False

        self._festival_phase_logged = None
        rolled_any = False
        rolled_count = 0
        had_error = False

        while int(summary.get("rolls") or 0) > 0 and rolled_count < _FESTIVAL_MAX_ROLLS_PER_STEP:
            if self._stop_event.is_set():
                break
            if rolled_count > 0 and self._wait_roll_spacing():
                break

            resp, maybe_new_summary, should_stop = self._execute_festival_roll(summary)
            if maybe_new_summary is not None:
                summary = maybe_new_summary
            if should_stop or resp is None:
                had_error = maybe_new_summary is None or summary.get("phase") == "active" and int(summary.get("rolls") or 0) > 0
                break

            if isinstance(resp, dict) and resp.get("now") is not None:
                self._sync_server_clock(resp.get("now"))
            summary = parse_festival_journey(resp)
            self._emit_festival_update(summary)
            self._festival_day_seen = _vn_day_key(self._eff_now_ms())

            journey = resp.get("journey") if isinstance(resp, dict) and isinstance(resp.get("journey"), dict) else {}
            receipt = resp.get("receipt") if isinstance(resp, dict) and isinstance(resp.get("receipt"), dict) else journey.get("last")
            if not isinstance(receipt, dict):
                receipt = {}
            self.notify(_format_roll_log(receipt, summary))
            rolled_any = True
            rolled_count += 1

            if summary.get("phase") != "active":
                self._schedule_inactive_festival(summary)
                return rolled_any

        if not had_error and summary.get("phase") == "active":
            eff_now = self._eff_now_ms()
            if int(summary.get("rolls") or 0) > 0:
                self._festival_next_check_ms = eff_now + 5_000
            else:
                next_roll_ms = int(summary.get("next_roll_ms") or 0)
                if next_roll_ms > eff_now:
                    self._festival_next_check_ms = next_roll_ms + _FESTIVAL_NEXT_ROLL_BUFFER_MS
                else:
                    self._festival_next_check_ms = eff_now + _FESTIVAL_ERROR_RECHECK_MS
        return rolled_any

    def run_step(self) -> str:
        self._stop_event.clear()
        cfg = self._cfg()
        if not cfg.enabled:
            self._close_visit()
            self._next_wait_s = 30.0
            return "welfare_disabled"

        dice_enabled = bool(cfg.auto_festival_dice)
        if self._festival_enabled_prev is False and dice_enabled:
            self._festival_next_check_ms = None
            self._festival_phase_logged = None
        self._festival_enabled_prev = dice_enabled

        now_ms = self._eff_now_ms()
        today_vn = _vn_day_key(now_ms)
        self._handle_day_rollover(now_ms, today_vn)

        if not cfg.auto_online_gift:
            self._close_visit()

        dice_supported = hasattr(self.gateway, "get_festival") and hasattr(self.gateway, "festival_action")
        stipend_needed = bool(cfg.auto_stipend and self._stipend_done_day != today_vn)
        online_needed = bool(cfg.auto_online_gift and self._online_done_day != today_vn)
        dice_due = bool(
            dice_enabled
            and dice_supported
            and (self._festival_next_check_ms is None or now_ms >= self._festival_next_check_ms)
        )

        if not stipend_needed and not online_needed and not dice_due:
            self._close_visit()
            self._next_wait_s = 60.0
            return "welfare_standby"

        claimed_stipend = False
        claimed_online = False
        rolled_dice = False
        if stipend_needed:
            claimed_stipend = self._check_and_claim_stipend(now_ms, today_vn)
            # Cập nhật lại today_vn nếu server clock vừa hiệu chỉnh qua mốc 00:00 VN
            today_vn = _vn_day_key(self._eff_now_ms())
        if online_needed:
            claimed_online = self._pulse_and_claim_online_gifts(today_vn)
        if dice_due:
            rolled_dice = self._check_and_roll_festival_dice()

        still_online = bool(cfg.auto_online_gift and self._online_done_day != today_vn)
        if still_online:
            self._next_wait_s = max(10.0, float(cfg.interval_seconds))
        elif dice_enabled and dice_supported and self._festival_next_check_ms is not None:
            remain_s = (self._festival_next_check_ms - self._eff_now_ms()) / 1000.0
            self._next_wait_s = max(5.0, min(60.0, remain_s)) if remain_s > 0 else 5.0
        else:
            self._next_wait_s = 60.0

        if claimed_stipend or claimed_online or rolled_dice:
            return "welfare_updated"
        return "welfare_ok"
