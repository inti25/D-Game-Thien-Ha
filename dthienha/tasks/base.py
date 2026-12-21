"""Hàm tiện ích dùng chung cho các tác vụ tự động hóa."""

import time
from typing import Any


def now_ms_from_state(state: dict[str, Any]) -> int:
    """Lấy thời gian server (ms) từ `state.world.clock.now`, fallback sang `time.time() * 1000`."""
    world = state.get("world")
    if isinstance(world, dict):
        clock = world.get("clock")
        if isinstance(clock, dict) and clock.get("now") is not None:
            try:
                return int(clock["now"])
            except (TypeError, ValueError):
                pass
    return int(time.time() * 1000)


def format_duration_s(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    if sec < 60:
        return f"{sec}s"
    mins, rem = divmod(sec, 60)
    if mins < 60:
        return f"{mins}m{rem:02d}s" if rem else f"{mins}m"
    hours, rem_m = divmod(mins, 60)
    return f"{hours}h{rem_m:02d}m" if rem_m else f"{hours}h"


def is_army_combat_ready(army: dict[str, Any]) -> bool:
    """Kiểm tra điều kiện xuất quân Thảo phạt (khớp hàm `$v` trong `play-ANGR2TOV.js`)."""
    status = army.get("status")
    stationed = bool(army.get("stationed", True))
    if not (status == "idle" or (status == "training" and stationed)):
        return False
    if not army.get("officerTitle"):
        return False
    units = int(army.get("units") or 0)
    if units <= 0:
        return False
    if army.get("wounded") or army.get("missingCore"):
        return False
    morale = float(army.get("morale") if army.get("morale") is not None else 0)
    if morale < 20:
        return False
    load = float(army.get("load") if army.get("load") is not None else units)
    capacity = float(army.get("capacity") if army.get("capacity") is not None else units)
    if load > capacity:
        return False
    if "combatReady" in army and not army["combatReady"]:
        return False
    return True
