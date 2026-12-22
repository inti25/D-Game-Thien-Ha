"""Lõi tự động hóa & giám sát Lôi Đài (`ArenaTask`) cho D-Game: Thiên Hạ.

Giao thức trích xuất trực tiếp từ client (`play.dgamethienha.xyz`):
- `GET  /api/arena?history=podium` (có thể kèm `X-City-Id`)
- `POST /api/arena?history=podium`:
  - `action="join"`     : `{"warrior": id, "scholar": id, "start": ms, "command": uuid}`
  - `action="save"`     : `{"lineup": {...}, "revision": n, "start": ms, "command": uuid}`
  - `action="withdraw"` : `{"revision": n, "start": ms, "command": uuid}`
  - `action="order"`    : `{"wave": n, "turn": r, "formation": f, "tactic": t, "plan": p, "target": id, "retreatBelow": 0, "start": ms, "command": uuid}`
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Union

from .battle import OrderGuard, army_title, army_troops, determine_campaign_phase, foe_formation
from .catalog import (
    ADVISOR_PLAN_HP_COST,
    ADVISOR_PLANS,
    ARENA_CORE_GEAR_ID,
    ARENA_DUEL_HP_COST,
    ARENA_FORMATIONS,
    ARENA_LIVE_STATUS_LABELS,
    ARENA_MAX_PLAYERS,
    ARENA_MAX_ROUNDS,
    ARENA_PHASE_LABELS,
    ARENA_TACTICS,
    ARENA_TROOP_KINDS,
    FORMATIONS,
    TACTICS,
    counter_formation,
    formation_matchup_label,
)
from .gateway import DThienHaGateway, GatewayError, SessionExpiredError
from .profile import ArenaProfile

_VN_TZ = timezone(timedelta(hours=7))


def arena_session_kind(start_ms: int) -> str:
    """Phân loại giải Lôi Đài theo giờ Việt Nam: `< 15h` -> `morning` (11:00), ngược lại `evening` (20:00)."""
    dt = datetime.fromtimestamp(int(start_ms) / 1000.0, tz=_VN_TZ)
    return "morning" if dt.hour < 15 else "evening"


def arena_session_allowed(start_ms: int, session_filter: str) -> bool:
    flt = str(session_filter or "all").strip()
    if flt == "all" or not start_ms:
        return True
    return arena_session_kind(int(start_ms)) == flt


def _format_vn_time(ts_ms: Any) -> str:
    try:
        ms = int(ts_ms)
    except (TypeError, ValueError):
        return ""
    if ms <= 0:
        return ""
    dt = datetime.fromtimestamp(ms / 1000.0, tz=_VN_TZ)
    return dt.strftime("%H:%M %d/%m")


def normalize_lineup_for_compare(lineup: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not isinstance(lineup, dict):
        return None
    groups_map: dict[str, tuple[int, tuple[Optional[str], Optional[str], Optional[str]]]] = {}
    for g in lineup.get("groups") or []:
        if not isinstance(g, dict):
            continue
        kind = str(g.get("kind") or "")
        count = int(g.get("count") or 0)
        if kind not in ARENA_TROOP_KINDS or count <= 0:
            continue
        if kind == "siege":
            gear_tuple: tuple[Optional[str], Optional[str], Optional[str]] = (ARENA_CORE_GEAR_ID, None, None)
        else:
            raw_g = list(g.get("gear") or [])[:3]
            while len(raw_g) < 3:
                raw_g.append(None)
            gear_tuple = (
                str(raw_g[0]) if raw_g[0] else None,
                str(raw_g[1]) if raw_g[1] else None,
                str(raw_g[2]) if raw_g[2] else None,
            )
        groups_map[kind] = (count, gear_tuple)
    ordered_groups = [
        {"kind": k, "count": groups_map[k][0], "gear": list(groups_map[k][1])}
        for k in ARENA_TROOP_KINDS
        if k in groups_map
    ]
    return {
        "formation": str(lineup.get("formation") or "truy"),
        "tactic": str(lineup.get("tactic") or "balanced"),
        "defaultPlan": str(lineup.get("defaultPlan") or ""),
        "groups": ordered_groups,
    }


def lineups_equal(local_lineup: dict[str, Any], server_lineup: Optional[dict[str, Any]]) -> bool:
    return normalize_lineup_for_compare(local_lineup) == normalize_lineup_for_compare(server_lineup)


def _hp_of(unit: Any) -> int:
    if isinstance(unit, dict) and unit.get("hp") is not None:
        try:
            return int(round(float(unit["hp"])))
        except (TypeError, ValueError):
            return 0
    return 0


def plan_arena_round_order(run: dict[str, Any], arena_profile: ArenaProfile) -> Optional[dict[str, Any]]:
    """Tính lệnh tối ưu cho hiệp đấu Lôi Đài 1v1 hiện tại.

    - Trận hình: tự khắc chế đối thủ khi `auto_counter_formation=True` và địch đã lộ trận;
      ngược lại dùng `arena_profile.formation`.
    - Mưu kế & Lệnh Võ tướng (loại trừ nhau):
      * Ưu tiên `use_advisor_plan` nếu Quan văn còn >= 200 thể lực.
      * Ở chế độ `auto`: Hiệp 1 dùng `flood` (Thủy công); Hiệp 2+ dùng `ambush` (Đột kích),
        tự đổi sang `onslaught` (Mãnh công) nếu đối thủ đang miễn Đột kích (`ambushImmuneUntil >= round`).
      * Khi không dùng mưu kế / thiếu thể lực: dùng `arena_profile.tactic`; nếu là `duel` nhưng
        đã dùng rồi (`duelUsed`) hoặc Võ tướng < 500 thể lực thì tự hạ về `assault` (Mãnh kích).
    """
    battle = run.get("battle")
    if not isinstance(battle, dict):
        return None
    armies = [a for a in (battle.get("armies") or []) if isinstance(a, dict)]
    allies = [a for a in armies if a.get("side") == "ally" and a.get("status") == "ready"]
    foes = [f for f in armies if f.get("side") == "foe" and f.get("status") == "ready"]
    if not allies or not foes:
        return None

    ally = allies[0]
    foe = foes[0]
    round_num = len(battle.get("rounds") or []) + 1
    base_fmt = arena_profile.formation if arena_profile.formation in ARENA_FORMATIONS else "truy"
    foe_fmt = foe_formation(foe, battle)

    if arena_profile.auto_counter_formation and foe_fmt in ARENA_FORMATIONS:
        chosen_fmt = counter_formation(foe_fmt, fallback=base_fmt)
        fmt_reason = f"khắc chế {FORMATIONS.get(foe_fmt, foe_fmt)}"
    else:
        chosen_fmt = base_fmt
        fmt_reason = "mặc định"

    # Mưu kế Mưu sĩ (tốn 200 thể lực Quan văn)
    adv_hp = _hp_of(ally.get("advisor"))
    cfg_plan = str(arena_profile.use_advisor_plan or "").strip()
    ambush_immune_until = int(foe.get("ambushImmuneUntil") or 0)
    is_ambush_immune = ambush_immune_until >= round_num

    chosen_plan = ""
    if cfg_plan and adv_hp >= ADVISOR_PLAN_HP_COST:
        if cfg_plan == "auto":
            if round_num == 1:
                chosen_plan = "flood"
            else:
                chosen_plan = "onslaught" if is_ambush_immune else "ambush"
        elif cfg_plan == "ambush" and is_ambush_immune:
            chosen_plan = "onslaught"
        elif cfg_plan in ADVISOR_PLANS:
            chosen_plan = cfg_plan

    chosen_tactic = ""
    if not chosen_plan:
        raw_tactic = arena_profile.tactic if arena_profile.tactic in ARENA_TACTICS else "assault"
        cmd_hp = _hp_of(ally.get("commander"))
        duel_used = bool(ally.get("duelUsed"))
        if raw_tactic == "duel" and (duel_used or cmd_hp < ARENA_DUEL_HP_COST):
            chosen_tactic = "assault"
        else:
            chosen_tactic = raw_tactic

    target_id = "" if (chosen_tactic == "guard" or chosen_plan == "counter") else str(foe.get("id") or "")
    if chosen_plan:
        action_label = f"Kế: {ADVISOR_PLANS.get(chosen_plan, chosen_plan)}"
    else:
        action_label = TACTICS.get(chosen_tactic, chosen_tactic)

    return {
        "army_id": str(ally.get("id") or ""),
        "ally_title": army_title(ally),
        "ally_troops": army_troops(ally),
        "ally_commander_hp": _hp_of(ally.get("commander")),
        "ally_advisor_hp": adv_hp,
        "foe_id": str(foe.get("id") or ""),
        "foe_title": army_title(foe),
        "foe_troops": army_troops(foe),
        "foe_formation": foe_fmt,
        "foe_formation_label": FORMATIONS.get(foe_fmt, foe_fmt or "Chưa lộ"),
        "ambush_immune": is_ambush_immune,
        "round": round_num,
        "formation": chosen_fmt,
        "formation_label": FORMATIONS.get(chosen_fmt, chosen_fmt),
        "formation_reason": fmt_reason,
        "matchup_label": formation_matchup_label(chosen_fmt, foe_fmt) if foe_fmt else "—",
        "tactic": chosen_tactic,
        "plan": chosen_plan,
        "action_label": action_label,
        "target": target_id,
    }


def summarize_arena_state(arena_data: dict[str, Any], profile: ArenaProfile) -> dict[str, Any]:
    """Chuẩn hóa dữ liệu `GET /api/arena?history=podium` cho Web Dashboard và Desktop GUI."""
    phase = str(arena_data.get("phase") or "waiting")
    start_ms = int(arena_data.get("start") or 0)
    now_ms = int(arena_data.get("now") or 0)
    officers_raw = [o for o in (arena_data.get("officers") or []) if isinstance(o, dict)]
    warriors = [
        {
            "id": str(o.get("id") or ""),
            "title": str(o.get("title") or o.get("name") or o.get("id") or ""),
            "level": int(o.get("level") or 0),
            "quality": int(o.get("quality") or 0),
            "hp": _hp_of(o),
        }
        for o in officers_raw
        if o.get("kind") == "Võ"
    ]
    scholars = [
        {
            "id": str(o.get("id") or ""),
            "title": str(o.get("title") or o.get("name") or o.get("id") or ""),
            "level": int(o.get("level") or 0),
            "quality": int(o.get("quality") or 0),
            "hp": _hp_of(o),
        }
        for o in officers_raw
        if o.get("kind") == "Văn"
    ]

    mine = arena_data.get("mine") if isinstance(arena_data.get("mine"), dict) else None
    mine_summary: Optional[dict[str, Any]] = None
    lineup_synced = False
    if mine:
        try:
            local_lineup = profile.to_server_lineup()
            lineup_synced = lineups_equal(local_lineup, mine.get("lineup"))
        except ValueError:
            lineup_synced = False
        mine_summary = {
            "id": mine.get("id"),
            "revision": int(mine.get("revision") or 0),
            "commander": mine.get("commander"),
            "advisor": mine.get("advisor"),
            "lineup": mine.get("lineup"),
            "lineup_synced": lineup_synced,
        }

    live_raw = arena_data.get("live") if isinstance(arena_data.get("live"), dict) else None
    live_summary: Optional[dict[str, Any]] = None
    if live_raw:
        status = str(live_raw.get("status") or "watch")
        run = live_raw.get("run") if isinstance(live_raw.get("run"), dict) else None
        planned = plan_arena_round_order(run, profile) if (run and status == "fight") else None
        live_summary = {
            "status": status,
            "status_label": ARENA_LIVE_STATUS_LABELS.get(status, status),
            "wave": int(live_raw.get("wave") or 0),
            "turn": int(live_raw.get("turn") or 0),
            "max_rounds": ARENA_MAX_ROUNDS,
            "group": str(live_raw.get("group") or ""),
            "closing": bool(live_raw.get("closing")),
            "next": int(live_raw.get("next") or 0),
            "battle_phase": determine_campaign_phase(run, now_ms) if run else "",
            "planned_order": planned,
        }

    return {
        "phase": phase,
        "phase_label": ARENA_PHASE_LABELS.get(phase, phase),
        "session_kind": arena_session_kind(start_ms) if start_ms else "",
        "start": start_ms,
        "start_label": _format_vn_time(start_ms),
        "open": int(arena_data.get("open") or 0),
        "open_label": _format_vn_time(arena_data.get("open")),
        "close": int(arena_data.get("close") or 0),
        "close_label": _format_vn_time(arena_data.get("close")),
        "now": now_ms,
        "count": int(arena_data.get("count") or 0),
        "max_players": ARENA_MAX_PLAYERS,
        "cancelled": bool(arena_data.get("cancelled")),
        "registered": mine is not None,
        "mine": mine_summary,
        "warriors": warriors,
        "scholars": scholars,
        "live": live_summary,
        "latest": arena_data.get("latest") if isinstance(arena_data.get("latest"), dict) else None,
    }


class ArenaTask:
    """Tác vụ tự động đăng ký, đồng bộ biên chế và giám sát trận đấu Lôi Đài."""

    def __init__(
        self,
        gateway: DThienHaGateway,
        profile_or_getter: Union[ArenaProfile, Callable[[], ArenaProfile]],
        *,
        order_guard: Optional[OrderGuard] = None,
        notify: Callable[[str], None] = print,
    ):
        self.gateway = gateway
        self._profile_source = profile_or_getter
        self.order_guard = order_guard if order_guard is not None else OrderGuard()
        self.notify = notify
        self._next_wait_s: Optional[float] = None
        self._logged_keys: set[str] = set()

    def current_profile(self) -> ArenaProfile:
        if callable(self._profile_source):
            return self._profile_source()
        return self._profile_source

    def reset(self) -> None:
        self._next_wait_s = None
        self._logged_keys.clear()

    def suggested_wait_seconds(self) -> Optional[float]:
        return self._next_wait_s

    def _log_once(self, key: str, msg: str) -> None:
        if key not in self._logged_keys:
            self._logged_keys.add(key)
            self.notify(msg)

    def _handle_live(self, arena: dict[str, Any], prof: ArenaProfile) -> str:
        live = arena.get("live") or {}
        status = str(live.get("status") or "watch")
        if status in ("loss", "out"):
            self.notify("🏁 Đã dừng bước tại Lôi Đài — tự động dừng giám sát.")
            self._next_wait_s = None
            return "arena_eliminated"
        start_ms = int(arena.get("start") or 0)
        now_ms = int(arena.get("now") or 0)
        wave = int(live.get("wave") or 0)
        turn = int(live.get("turn") or 0)
        next_ms = int(live.get("next") or 0)
        run = live.get("run") if isinstance(live.get("run"), dict) else None

        if status == "fight" and run is not None:
            phase = determine_campaign_phase(run, now_ms)
            if phase != "orders":
                self._next_wait_s = 2.0
                return "waiting_round"

            planned = plan_arena_round_order(run, prof)
            if planned is None:
                self._next_wait_s = 2.0
                return "waiting_round"

            guard_run_id = f"arena:{start_ms}:{wave}"
            round_num = int(turn or planned["round"])
            if self.order_guard.has(guard_run_id, round_num, planned["army_id"]):
                self._next_wait_s = 2.0
                return "order_already_sent"

            order_payload = {
                "wave": wave,
                "turn": round_num,
                "formation": planned["formation"],
                "tactic": planned["tactic"],
                "plan": planned["plan"],
                "target": planned["target"],
                "retreatBelow": 0,
            }
            try:
                self.gateway.arena_action(
                    "order",
                    start=start_ms,
                    payload=order_payload,
                    city_id=prof.city_id or None,
                )
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"Không gửi được lệnh Lôi Đài hiệp {round_num}: {exc}")
                self._next_wait_s = 2.0
                return "order_failed"

            self.order_guard.mark(guard_run_id, round_num, planned["army_id"])
            self.notify(
                f"⚔️ Lôi Đài hiệp {round_num}/{ARENA_MAX_ROUNDS} vs {planned['foe_title']} "
                f"(địch: {planned['foe_formation_label']}) → "
                f"{planned['formation_label']} ({planned['formation_reason']}, {planned['matchup_label']}) · "
                f"{planned['action_label']}."
            )
            self._next_wait_s = 2.0
            return "order_sent"

        if next_ms > now_ms:
            rem_s = (next_ms - now_ms) / 1000.0
            self._next_wait_s = max(2.0, min(30.0, rem_s + 0.5))
        else:
            self._next_wait_s = 5.0
        return f"live_{status}"

    def _handle_open(self, arena: dict[str, Any], prof: ArenaProfile) -> str:
        start_ms = int(arena.get("start") or 0)
        close_ms = int(arena.get("close") or 0)
        now_ms = int(arena.get("now") or 0)
        cancelled = bool(arena.get("cancelled"))
        if cancelled:
            self._next_wait_s = 60.0
            return "cancelled"

        if not prof.auto_register:
            self._next_wait_s = 30.0
            return "auto_register_disabled"

        if not arena_session_allowed(start_ms, prof.session_filter):
            self._log_once(
                f"skip:{start_ms}:{prof.session_filter}",
                f"Bỏ qua giải Lôi Đài {_format_vn_time(start_ms)} (ngoài khung giờ cấu hình '{prof.session_filter}').",
            )
            self._next_wait_s = 60.0
            return "session_skipped"

        mine = arena.get("mine") if isinstance(arena.get("mine"), dict) else None

        # Đã đăng ký -> tự đồng bộ lại biên chế nếu khác hồ sơ
        if mine is not None:
            try:
                local_lineup = prof.to_server_lineup()
            except ValueError as exc:
                self._log_once(f"bad_lineup:{start_ms}", f"Biên chế Lôi Đài chưa hợp lệ: {exc}")
                self._next_wait_s = 30.0
                return "invalid_lineup"

            if not lineups_equal(local_lineup, mine.get("lineup")):
                try:
                    self.gateway.arena_action(
                        "save",
                        start=start_ms,
                        revision=int(mine.get("revision") or 0),
                        payload={"lineup": local_lineup},
                        city_id=prof.city_id or None,
                    )
                    self.notify(
                        f"💾 Đã đồng bộ biên chế Lôi Đài ({prof.total_troops():,} quân, trận {FORMATIONS.get(prof.formation, prof.formation)})."
                    )
                    self._next_wait_s = 15.0
                    return "lineup_saved"
                except SessionExpiredError:
                    raise
                except GatewayError as exc:
                    self.notify(f"Không lưu được biên chế Lôi Đài: {exc}")
                    self._next_wait_s = 15.0
                    return "save_failed"

            rem_s = (start_ms - now_ms) / 1000.0 if start_ms > now_ms else 15.0
            if rem_s <= 60:
                self._next_wait_s = max(2.0, min(5.0, rem_s))
            else:
                self._next_wait_s = max(15.0, min(60.0, rem_s / 4.0))
            return "registered_waiting"

        # Chưa đăng ký -> kiểm tra chỗ trống & đúng cặp tướng đã chọn (strict Q2)
        count = int(arena.get("count") or 0)
        if count >= ARENA_MAX_PLAYERS:
            self._log_once(f"full:{start_ms}", f"Lôi Đài {_format_vn_time(start_ms)} đã đủ {ARENA_MAX_PLAYERS} Thành chủ.")
            self._next_wait_s = 30.0
            return "arena_full"

        if not prof.warrior_id or not prof.scholar_id:
            self._log_once(
                f"no_officers:{start_ms}",
                "Chưa chọn đủ Võ tướng và Quan văn tham gia Lôi Đài.",
            )
            self._next_wait_s = 30.0
            return "no_officers_selected"

        officers = [o for o in (arena.get("officers") or []) if isinstance(o, dict)]
        warrior = next((o for o in officers if str(o.get("id") or "") == prof.warrior_id and o.get("kind") == "Võ"), None)
        scholar = next((o for o in officers if str(o.get("id") or "") == prof.scholar_id and o.get("kind") == "Văn"), None)
        if warrior is None or scholar is None:
            missing = []
            if warrior is None:
                missing.append(f"Võ tướng '{prof.warrior_name or prof.warrior_id}'")
            if scholar is None:
                missing.append(f"Quan văn '{prof.scholar_name or prof.scholar_id}'")
            self._log_once(
                f"busy:{start_ms}:{'-'.join(missing)}",
                f"Chưa thể đăng ký Lôi Đài — {', '.join(missing)} đang bận hoặc không nhàn rỗi tại thành.",
            )
            self._next_wait_s = 20.0
            return "officers_busy"

        try:
            local_lineup = prof.to_server_lineup()
        except ValueError as exc:
            self._log_once(f"bad_lineup:{start_ms}", f"Biên chế Lôi Đài chưa hợp lệ: {exc}")
            self._next_wait_s = 30.0
            return "invalid_lineup"

        try:
            joined = self.gateway.arena_action(
                "join",
                start=start_ms,
                payload={"warrior": prof.warrior_id, "scholar": prof.scholar_id},
                city_id=prof.city_id or None,
            )
        except SessionExpiredError:
            raise
        except GatewayError as exc:
            self.notify(f"Không đăng ký được Lôi Đài: {exc}")
            self._next_wait_s = 15.0
            return "join_failed"

        w_label = str(warrior.get("title") or prof.warrior_name or prof.warrior_id)
        s_label = str(scholar.get("title") or prof.scholar_name or prof.scholar_id)
        self.notify(f"📝 Đã đăng ký Lôi Đài {_format_vn_time(start_ms)}: {w_label} + {s_label}.")

        joined_mine = joined.get("mine") if isinstance(joined, dict) and isinstance(joined.get("mine"), dict) else None
        if joined_mine is not None and not lineups_equal(local_lineup, joined_mine.get("lineup")):
            try:
                self.gateway.arena_action(
                    "save",
                    start=start_ms,
                    revision=int(joined_mine.get("revision") or 0),
                    payload={"lineup": local_lineup},
                    city_id=prof.city_id or None,
                )
                self.notify(
                    f"💾 Đã lưu biên chế Lôi Đài ({prof.total_troops():,} quân, trận {FORMATIONS.get(prof.formation, prof.formation)})."
                )
                self._next_wait_s = 15.0
                return "joined_and_saved"
            except SessionExpiredError:
                raise
            except GatewayError as exc:
                self.notify(f"Đã đăng ký nhưng chưa lưu được biên chế Lôi Đài: {exc}")
                self._next_wait_s = 10.0
                return "joined"

        if close_ms > now_ms and close_ms - now_ms < 60000:
            self._next_wait_s = 5.0
        else:
            self._next_wait_s = 15.0
        return "joined"

    def run_step(self) -> str:
        self._next_wait_s = None
        prof = self.current_profile()
        arena = self.gateway.get_arena(history="podium", city_id=prof.city_id or None)

        if isinstance(arena.get("live"), dict):
            return self._handle_live(arena, prof)

        phase = str(arena.get("phase") or "waiting")
        if phase == "open":
            return self._handle_open(arena, prof)

        now_ms = int(arena.get("now") or 0)
        target_ms = int(arena.get("start") or 0) if phase == "locked" else int(arena.get("open") or 0)
        if target_ms > now_ms:
            rem_s = (target_ms - now_ms) / 1000.0
            if rem_s <= 60:
                self._next_wait_s = max(2.0, min(5.0, rem_s))
            else:
                self._next_wait_s = max(15.0, min(60.0, rem_s / 6.0))
        else:
            self._next_wait_s = 5.0
        return f"phase_{phase}"
