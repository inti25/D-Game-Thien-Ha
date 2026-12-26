"""CLI cho Auto D-Game: Thiên Hạ (`dthienha <command>`)."""

import argparse
import json
import os
import sys
import threading
import time
from typing import Optional

import requests

from .accounts import AccountEntry, AccountRegistryStore
from .auth import (
    LoginError,
    TurnstileRequiredError,
    apply_proxy_to_session,
    ensure_gameplay_session,
    format_cookie_header,
    install_response_cookie_hook,
    login_with_connect_token,
    login_with_cookie,
    login_with_credentials,
    renew_gameplay_session,
)
from .arena import ArenaTask
from .battle import BattleMonitorTask, BattleTacticsConfig
from .browser_login import login_via_browser
from .catalog import (
    BUILDING_LABELS,
    CAMPAIGN_CATALOG,
    DEFAULT_BASE_URL,
    DEFAULT_GOI_MAN_AVOID_OTHER_RADIUS,
    DEFAULT_GOI_MAN_NEAR_RADIUS,
    GEAR_CATALOG,
    MAN_CATALOG,
    MAN_ORDER,
    MAX_CAMPAIGN_ARMIES,
    MAX_GOI_MAN_AVOID_OTHER_RADIUS,
    MAX_GOI_MAN_NEAR_RADIUS,
    MIN_GOI_MAN_AVOID_OTHER_RADIUS,
    MIN_GOI_MAN_NEAR_RADIUS,
    TARGET_MODES,
    TECH_LABELS,
    TROOP_KINDS,
    TROOP_ORDER,
    WORKSHOP_LABELS,
    format_man_target_label,
)
from .engine import AutomationEngine
from .gateway import DThienHaGateway, GatewayError, SessionExpiredError
from .military import (
    balance_selected_squads,
    equip_army_gear,
    provision_squads,
    recruit_troops,
    refill_selected_squads,
    release_army,
    save_army,
    summarize_military_state,
    train_army_morale,
    transfer_troops,
)
from .paths import browser_profile_dir
from .profile import (
    BinhManBaseConfig,
    BuildingCityConfig,
    BuildingPlan,
    CraftPlan,
    GoiManBaseConfig,
    ProfileStore,
    TechPlan,
    merge_binh_man_bases,
    merge_goi_man_bases,
    normalize_shared_targets,
)
from .session_store import SessionCookieStore
from .tasks.base import format_duration_s
from .tasks.binh_man import BinhManTask, normalize_friendly_logins, scan_man_sites_for_base
from .tasks.goi_man import GoiManTask, scan_goi_man_sites_for_base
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
from .tasks.tutorial import TutorialTask
from .tasks.welfare import WelfareTask


def _load_json_config(path: Optional[str]) -> dict:
    if not path:
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _save_cli_session(
    username: str,
    server_id: str,
    cookie_header: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
    proxy: str = "",
    proxy_user: str = "",
    proxy_pass: str = "",
) -> AccountEntry:
    entry = AccountEntry(
        username=username,
        server_id=server_id,
        proxy=proxy,
        proxy_user=proxy_user,
        proxy_pass=proxy_pass,
        base_url=base_url,
    )
    reg_store = AccountRegistryStore()
    reg = reg_store.load()
    reg.accounts[entry.canonical_key] = entry
    reg.last_account = entry.canonical_key
    reg_store.save(reg)
    SessionCookieStore().save_cookie(entry.canonical_key, cookie_header)
    return entry


def _attach_cli_gateway_renewal(
    gw: DThienHaGateway,
    sess: requests.Session,
    *,
    username: str,
    server_id: str,
    base_url: str,
    auto_renew: bool = True,
    initial_cookie: str = "",
    cookie_store: Optional[SessionCookieStore] = None,
) -> None:
    lock = threading.Lock()
    store = cookie_store if cookie_store is not None else SessionCookieStore()
    key = AccountEntry(username=username, server_id=server_id, base_url=base_url).canonical_key
    state = {
        "last_cookie": initial_cookie,
        "expired": False,
        "last_renew_ok_mono": None,
    }

    def _save_cookies() -> None:
        with lock:
            try:
                hdr = format_cookie_header(getattr(sess, "cookies", None))
            except RuntimeError:
                return
            if hdr and hdr != state["last_cookie"]:
                try:
                    store.save_cookie(key, hdr)
                    state["last_cookie"] = hdr
                except OSError:
                    pass

    def _recover(exc: SessionExpiredError) -> bool:
        if exc.code == "SESSION_REPLACED":
            with lock:
                state["expired"] = True
            print(f"[Phiên] Bị thay thế bởi thiết bị khác: {exc}", flush=True)
            return False
        if not auto_renew:
            return False
        with lock:
            if state["expired"]:
                return False
            last_ok = state["last_renew_ok_mono"]
            if last_ok is not None and (time.monotonic() - last_ok) < 5.0:
                return True
            try:
                new_info = renew_gameplay_session(
                    sess,
                    base_url=base_url,
                    server_id=server_id,
                    force_reenter=True,
                )
                if new_info.user_id and new_info.user_id != gw.account_id:
                    gw.set_account(new_info.user_id)
                else:
                    gw.clear_sync_cache()
                state["last_renew_ok_mono"] = time.monotonic()
            except LoginError as r_exc:
                state["expired"] = True
                print(f"[Phiên] Tự gia hạn thất bại: {r_exc}", flush=True)
                return False
        _save_cookies()
        print(f"[Phiên] Đã tự động gia hạn phiên gameplay ({exc}).", flush=True)
        return True

    _save_cookies()
    install_response_cookie_hook(sess, base_url=base_url, on_cookies_updated=_save_cookies)
    gw.set_session_hooks(
        on_cookies_updated=_save_cookies,
        on_session_expired=_recover,
        is_session_expired=lambda: bool(state["expired"]),
    )


def _authenticate(args: argparse.Namespace, cfg: dict) -> tuple[DThienHaGateway, str, str]:
    base_url = getattr(args, "base_url", None) or cfg.get("base_url") or DEFAULT_BASE_URL
    server_id = (getattr(args, "server", None) or cfg.get("server_id") or "S1").strip().upper()
    username = (getattr(args, "username", None) or cfg.get("username") or "").strip()
    cookie = getattr(args, "cookie", None) or os.environ.get("DTHIENHA_COOKIE", "") or cfg.get("cookie") or ""
    connect_url = (
        getattr(args, "connect_url", None)
        or os.environ.get("DTHIENHA_CONNECT_URL", "")
        or cfg.get("connect_url")
        or ""
    )
    password = (
        getattr(args, "password", None)
        or os.environ.get("DTHIENHA_PASSWORD", "")
        or cfg.get("password")
        or ""
    )
    proxy = getattr(args, "proxy", None) or cfg.get("proxy") or ""
    proxy_user = cfg.get("proxy_user") or ""
    proxy_pass = cfg.get("proxy_pass") or ""
    force_browser = bool(getattr(args, "browser_login", False))
    browser_path = getattr(args, "browser_path", None) or cfg.get("browser_path") or None
    timeout = float(getattr(args, "timeout", None) or 300.0)

    sess = requests.Session()
    if proxy:
        apply_proxy_to_session(sess, proxy, proxy_user, proxy_pass)

    cookie_store: Optional[SessionCookieStore] = None
    initial_cookie = ""
    if force_browser:
        pdir = browser_profile_dir(username or "cli", server_id)
        res = login_via_browser(
            base_url=base_url,
            server_id=server_id,
            expected_username=username,
            profile_dir=pdir,
            proxy=proxy,
            proxy_user=proxy_user,
            proxy_pass=proxy_pass,
            browser_path=browser_path,
            timeout_seconds=timeout,
            on_status=lambda m: print(m, flush=True),
        )
        info = login_with_cookie(sess, res.cookie_header, base_url=base_url, server_id=server_id)
        resolved_user = info.login or username or info.user_id
        initial_cookie = res.cookie_header
        _save_cli_session(
            resolved_user,
            server_id,
            res.cookie_header,
            base_url=base_url,
            proxy=proxy,
            proxy_user=proxy_user,
            proxy_pass=proxy_pass,
        )
    elif cookie:
        initial_cookie = cookie
        info = login_with_cookie(sess, cookie, base_url=base_url, server_id=server_id)
        if not info.play:
            info = ensure_gameplay_session(sess, info, base_url=base_url, server_id=server_id)
    elif connect_url:
        info = login_with_connect_token(sess, connect_url, base_url=base_url, server_id=server_id)
    elif username and password:
        info = login_with_credentials(sess, username, password, server_id=server_id, base_url=base_url)
    else:
        cookie_store = SessionCookieStore()
        reg = AccountRegistryStore().load()
        candidate_key = f"{username} @ {server_id}" if username else reg.last_account
        saved_cookie = cookie_store.load_cookie(candidate_key) if candidate_key else ""
        if saved_cookie:
            initial_cookie = saved_cookie
            entry = reg.accounts.get(candidate_key)
            if entry is not None:
                base_url = getattr(args, "base_url", None) or cfg.get("base_url") or entry.base_url
                server_id = (getattr(args, "server", None) or cfg.get("server_id") or entry.server_id).upper()
                username = username or entry.username
                if not proxy and entry.proxy:
                    proxy = entry.proxy
                    proxy_user = proxy_user or entry.proxy_user
                    proxy_pass = proxy_pass or entry.proxy_pass
                    apply_proxy_to_session(sess, proxy, proxy_user, proxy_pass)
            try:
                info = login_with_cookie(sess, saved_cookie, base_url=base_url, server_id=server_id)
                if not info.play:
                    info = ensure_gameplay_session(sess, info, base_url=base_url, server_id=server_id)
            except LoginError as exc:
                raise LoginError(
                    f"Phiên đã lưu cho '{candidate_key}' không còn hợp lệ ({exc}). "
                    "Hãy chạy `dthienha login` hoặc thêm cờ `--browser-login`."
                ) from exc
        else:
            raise LoginError(
                "Chưa có phiên đăng nhập. Hãy chạy `dthienha login`, thêm cờ `--browser-login`, "
                "hoặc cung cấp `--cookie` / `--connect-url`."
            )

    resolved_user = info.login or username or info.user_id
    auto_renew = True
    try:
        auto_renew = bool(ProfileStore(resolved_user, server_id).load().session.auto_renew)
    except Exception:
        auto_renew = True
    gw = DThienHaGateway(sess, info.user_id, base_url=base_url)
    _attach_cli_gateway_renewal(
        gw,
        sess,
        username=resolved_user,
        server_id=server_id,
        base_url=base_url,
        auto_renew=auto_renew,
        initial_cookie=initial_cookie,
        cookie_store=cookie_store,
    )
    return gw, resolved_user, server_id


def _add_auth_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", help="Đường dẫn file JSON cấu hình")
    parser.add_argument("--base-url", default=None, help=f"Địa chỉ game (mặc định {DEFAULT_BASE_URL})")
    parser.add_argument("--server", default=None, help="Mã máy chủ (mặc định S1)")
    parser.add_argument("--username", default=None, help="Tên tài khoản")
    parser.add_argument("--cookie", default=None, help="Chuỗi Cookie header từ trình duyệt (hoặc DTHIENHA_COOKIE)")
    parser.add_argument("--connect-url", default=None, help="URL /connect#<64-hex> hoặc token 64-hex")
    parser.add_argument("--password", default=None, help="Mật khẩu (chỉ dùng khi không có Turnstile)")
    parser.add_argument("--browser-login", action="store_true", help="Mở trình duyệt để đăng nhập và tự trích xuất cookie")
    parser.add_argument("--browser-path", default=None, help="Đường dẫn tùy chọn tới Chrome/Edge executable")
    parser.add_argument("--proxy", default=None, help="Proxy (http/https/socks5)")
    parser.add_argument("--city-id", default=None, help="ID thành mục tiêu")
    parser.add_argument("--interval", type=float, default=None, help="Chu kỳ lặp (giây)")


def _cmd_login(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    base_url = args.base_url or cfg.get("base_url") or DEFAULT_BASE_URL
    server_id = (args.server or cfg.get("server_id") or "S1").strip().upper()
    username = (args.username or cfg.get("username") or "").strip()
    proxy = args.proxy or cfg.get("proxy") or ""
    proxy_user = cfg.get("proxy_user") or ""
    proxy_pass = cfg.get("proxy_pass") or ""
    browser_path = args.browser_path or cfg.get("browser_path") or None
    timeout = float(args.timeout or 300.0)

    pdir = browser_profile_dir(username or "cli", server_id)
    res = login_via_browser(
        base_url=base_url,
        server_id=server_id,
        expected_username=username,
        profile_dir=pdir,
        proxy=proxy,
        proxy_user=proxy_user,
        proxy_pass=proxy_pass,
        browser_path=browser_path,
        timeout_seconds=timeout,
        on_status=lambda m: print(m, flush=True),
    )
    resolved_user = res.session_info.login or username or res.session_info.user_id
    entry = _save_cli_session(
        resolved_user,
        server_id,
        res.cookie_header,
        base_url=base_url,
        proxy=proxy,
        proxy_user=proxy_user,
        proxy_pass=proxy_pass,
    )
    print(f"Đã lưu phiên mã hóa cục bộ cho tài khoản: {entry.canonical_key} (id={res.session_info.user_id}).")
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    city_id = args.city_id or cfg.get("city_id") or None
    state = gw.get_state(city_id=city_id)
    city = state.get("city") or {}
    res = state.get("resources") or {}
    services = state.get("services") or {}
    print(f"=== {username} @ {server_id} ===")
    print(f"Thành: {city.get('title')} (id={city.get('id')}, Lv.{city.get('level')})")
    print(
        f"Tài nguyên: Lương={res.get('grain', 0):,} | Gỗ={res.get('wood', 0):,} | "
        f"Đá={res.get('stone', 0):,} | KL={res.get('iron', 0):,} | Vàng={res.get('gold', 0):,}"
    )
    print("\nCông trình:")
    for b in city.get("buildings") or []:
        btype = str(b.get("type") or "")
        print(f"  - {BUILDING_LABELS.get(btype, btype)} ({btype} #{b.get('copy', 1)}): Lv.{b.get('level', 0)}")
    print("\nKhoa kỹ:")
    tech = services.get("technology") or {}
    for subj, label in TECH_LABELS.items():
        if subj in tech:
            print(f"  - {label} ({subj}): Lv.{tech[subj]}")
    print("\nChiến dịch Thảo phạt:")
    camps = (services.get("missions") or {}).get("camps") or {}
    for cid, meta in CAMPAIGN_CATALOG.items():
        info = camps.get(cid) or {}
        print(f"  - {meta['title']} ({cid}): cleared={info.get('cleared', 0)}, unlocked={info.get('unlocked', False)}")
    gear_info = collect_city_gear_state(state)
    print("\nXưởng Quân giới:")
    for w in gear_info["workshops"]:
        st = "bị khóa" if w["blocked_reason"] else ("đang chế" if w["active_job"] else "rảnh")
        print(f"  - {WORKSHOP_LABELS.get(w['type'], w['type'])} #{w['copy']}: Lv.{w['level']} ({st})")
    if gear_info["jobs"]:
        print("Mẻ đang chế:")
        for j in gear_info["jobs"]:
            print(f"  - {j['workshop_label']} #{j['copy']}: {j['amount']:,} x {j['label']} (còn {j['remaining_s']}s, cmd={j['command']})")
    non_zero_stock = [(gid, cnt) for gid, cnt in gear_info["stock_by_gear"].items() if cnt > 0]
    if non_zero_stock:
        print("Tồn kho Quân giới:")
        for gid, cnt in non_zero_stock:
            lbl = (GEAR_CATALOG.get(gid) or {}).get("label", gid)
            print(f"  - {lbl} ({gid}): {cnt:,}")
    return 0


def _run_loop(engine: AutomationEngine, label: str) -> int:
    print(f"Đang chạy {label}. Nhấn Ctrl+C để dừng.")
    try:
        while any(v["running"] for v in engine.snapshot_statuses().values()):
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nĐang dừng...")
        engine.stop_all()
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    profile = ProfileStore(username, server_id).load()
    bp = profile.building
    if args.city_id:
        city_id = args.city_id
    else:
        city_id = cfg.get("city_id") or next(iter(bp.cities.keys()), "")
    if not city_id:
        state = gw.get_state()
        city_id = str((state.get("city") or {}).get("id") or "")
    plans = bp.cities.get(city_id, BuildingCityConfig()).plans
    if args.once:
        task = BuildingTask(gw, city_id, plans, even_upgrade=bp.even_upgrade, use_queue=bp.use_queue)
        print("Kết quả:", task.run_step())
        return 0
    engine = AutomationEngine(log_cb=lambda t, m: print(m))
    task = BuildingTask(gw, city_id, plans, even_upgrade=bp.even_upgrade, use_queue=bp.use_queue, notify=print)
    engine.start("building", task, interval=args.interval or bp.interval_seconds)
    return _run_loop(engine, "Xây dựng")


def _cmd_research(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    profile = ProfileStore(username, server_id).load()
    rp = profile.research
    city_id = args.city_id or cfg.get("city_id") or rp.city_id
    plans = rp.plans or [TechPlan(subject="logging", target_level=5), TechPlan(subject="farming", target_level=5)]
    if args.once:
        task = ResearchTask(gw, city_id, plans, even_research=rp.even_research, use_queue=rp.use_queue)
        print("Kết quả:", task.run_step())
        return 0
    engine = AutomationEngine(log_cb=lambda t, m: print(m))
    task = ResearchTask(gw, city_id, plans, even_research=rp.even_research, use_queue=rp.use_queue, notify=print)
    engine.start("research", task, interval=args.interval or rp.interval_seconds)
    return _run_loop(engine, "Nghiên cứu")


def _cmd_craft(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    profile = ProfileStore(username, server_id).load()
    cp = profile.craft

    if args.cancel:
        city_id = args.city_id or cfg.get("city_id") or ""
        cancel_craft_job(gw, city_id, args.cancel)
        print(f"Đã hủy mẻ chế tạo (cmd={args.cancel}).")
        return 0

    if args.craft_now is not None:
        if not args.gear or "," in str(args.gear):
            raise ValueError("Khi dùng --craft-now hãy truyền đúng 1 mã quân giới qua --gear.")
        gid = str(args.gear).strip()
        city_id = args.city_id or cfg.get("city_id") or ""
        state = gw.get_state(city_id=city_id or None)
        crafted = start_craft_order(gw, city_id, state, gid, int(args.craft_now), reserve=None)
        print(
            f"Đã chế tạo {crafted['quantity']:,} × {crafted['label']} "
            f"({crafted['workshop_label']} #{crafted['copy']} Lv.{crafted['level']})."
        )
        return 0

    even_craft = True if args.even else (False if args.no_even else cp.even_craft)
    keep_monitoring = (
        True if args.keep_monitoring else (False if args.no_keep_monitoring else cp.keep_monitoring)
    )
    min_batch = args.min_batch if args.min_batch is not None else cp.min_batch_size
    max_batch = args.max_batch if args.max_batch is not None else cp.max_batch_size
    if 0 < max_batch < min_batch:
        max_batch = min_batch
    reserve = cp.reserve_map()

    tasks: list[CraftTask] = []
    if args.gear:
        city_id = args.city_id or cfg.get("city_id") or ""
        if not city_id:
            state = gw.get_state()
            city_id = str((state.get("city") or {}).get("id") or "")
        gear_ids = [g.strip() for g in str(args.gear).split(",") if g.strip()]
        invalid = [g for g in gear_ids if g not in GEAR_CATALOG]
        if invalid:
            raise ValueError(f"Quân giới không hợp lệ: {', '.join(invalid)}")
        target = int(args.target or 0)
        plans = [CraftPlan(gear_id=gid, target_count=target, enabled=True) for gid in gear_ids]
        tasks.append(
            CraftTask(
                gw,
                city_id,
                plans,
                even_craft=even_craft,
                keep_monitoring=keep_monitoring,
                min_batch_size=min_batch,
                max_batch_size=max_batch,
                reserve=reserve,
                notify=print,
            )
        )
    else:
        city_filter = args.city_id or cfg.get("city_id") or ""
        tasks = build_craft_tasks(
            gw,
            cp,
            city_filter=city_filter,
            notify=print,
            even_craft_override=even_craft,
            keep_monitoring_override=keep_monitoring,
            min_batch_override=min_batch,
            max_batch_override=max_batch,
        )
    if not tasks:
        raise ValueError("Chưa có quy hoạch quân giới nào được bật. Hãy cấu hình hồ sơ hoặc truyền --gear.")

    if args.once:
        for t in tasks:
            print(f"[{t.city_id}] Kết quả:", t.run_step())
        return 0
    engine = AutomationEngine(log_cb=lambda _t, m: print(m, flush=True))
    engine.start("craft", tasks if len(tasks) > 1 else tasks[0], interval=args.interval or cp.interval_seconds)
    return _run_loop(engine, "Chế tạo Quân giới")


def _cmd_prepare_armies(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    city_id = args.city_id or cfg.get("city_id") or ""
    if not city_id:
        st = gw.get_state()
        city_id = str((st.get("city") or {}).get("id") or "")

    print(f"=== Biên chế {args.num_armies} đội quân tại {username} @ {server_id} (city={city_id}) ===")
    res = provision_squads(
        gw,
        city_id,
        num_armies=args.num_armies,
        infantry_per_army=args.infantry,
        archery_per_army=args.archery,
        cavalry_per_army=args.cavalry,
        require_advisor=not args.no_advisor,
        default_formation=args.formation,
        default_tactic=args.tactic,
        retreat_below=args.retreat_below,
        notify=print,
    )
    print(f"Đã chiêu thêm: {res['recruited'] or 'không cần'}")
    if args.train_morale > 0:
        for idx in range(len(res["armies"])):
            st_cur = gw.get_state(city_id=city_id, full_sync=True)
            armies = ((st_cur.get("services") or {}).get("military") or {}).get("armies") or []
            if idx >= len(armies):
                break
            a = armies[idx]
            tr = train_army_morale(gw, city_id, st_cur, str(a["id"]), target_morale=args.train_morale)
            print(f"  Luyện sĩ khí [{a.get('officerTitle')}]: {tr}")
    final_st = gw.get_state(city_id=city_id, full_sync=True)
    for a in ((final_st.get("services") or {}).get("military") or {}).get("armies") or []:
        groups = ", ".join(f"{g['kind']}={g['count']}" for g in (a.get("groups") or []))
        print(
            f"  • id={a['id']} | {a.get('officerTitle')} + {a.get('advisorTitle') or '—'} "
            f"| {groups} | sĩ khí={a.get('morale')} | trạng thái={a.get('status')}"
        )
    return 0


def _cmd_battle(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    profile = ProfileStore(username, server_id).load()
    bp = profile.battle
    tactics_cfg = BattleTacticsConfig(
        target_mode=args.target_mode or bp.target_mode,
        auto_counter_formation=False if args.no_counter_formation else bp.auto_counter_formation,
        formation=args.formation or bp.formation,
        tactic=args.tactic or bp.tactic,
        use_advisor_plan=args.advisor_plan if args.advisor_plan is not None else bp.use_advisor_plan,
        retreat_below=args.retreat_below if args.retreat_below is not None else bp.retreat_below,
    )
    city_id = args.city_id or cfg.get("city_id") or profile.thao_phat.city_id
    task = BattleMonitorTask(
        gw,
        tactics_cfg,
        city_id=city_id,
        notify=lambda m: print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True),
    )
    if args.once:
        print("Kết quả:", task.run_step(), flush=True)
        return 0
    engine = AutomationEngine(log_cb=lambda _t, m: print(m, flush=True))
    engine.start("battle", task, interval=args.interval or bp.interval_seconds)
    return _run_loop(engine, "Giám sát Chiến trường")


def _cmd_army(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    store = ProfileStore(username, server_id)
    profile = store.load()
    tp = profile.thao_phat
    city_id = args.city_id or cfg.get("city_id") or tp.city_id
    state = gw.get_state(city_id=city_id or None, full_sync=True)
    resolved_city = city_id or str((state.get("city") or {}).get("id") or "")
    action = args.action

    if action == "list":
        mil = summarize_military_state(state)
        print(
            f"=== Binh Trường {mil['city_title'] or resolved_city} "
            f"({len(mil['armies'])}/{mil['army_limit']} đội | Binh Trường #{mil['barracks_copy']} | "
            f"Dân rảnh: {mil['available_pop']:,} | Vàng: {int(mil['gold']):,}) ==="
        )
        res_txt = ", ".join(f"{r['name']}={r['count']:,}" for r in mil["recruits"]) or "trống"
        print(f"Kho dự bị: {res_txt}")
        for a in mil["armies"]:
            cnt_txt = ", ".join(f"{TROOP_KINDS[k]}={a['counts'][k]:,}" for k in TROOP_ORDER if a["counts"][k] > 0)
            tgt = tp.squad_targets.get(a["id"])
            tgt_txt = ", ".join(f"{k}={v}" for k, v in (tgt or {}).items() if v > 0) or "—"
            print(
                f"  • id={a['id']} | {a['officerTitle']} + {a['advisorTitle'] or '—'} "
                f"| {cnt_txt} | {a['load']}/{a['capacity']} chỗ | định mức={tgt_txt} "
                f"| sĩ khí={a['morale']} | trạng thái={a['status']}"
            )
            if a["gear_summary"]:
                print(f"      Quân giới: {a['gear_summary']}")
        return 0

    if action == "save":
        if not args.officer:
            raise ValueError("Cần truyền --officer khi dùng --action save.")
        units = {
            "infantry": int(args.infantry or 0),
            "archery": int(args.archery or 0),
            "cavalry": int(args.cavalry or 0),
            "siege": int(args.siege or 0),
        }
        before_ids = {
            str(a.get("id") or "")
            for a in (((state.get("services") or {}).get("military") or {}).get("armies") or [])
            if isinstance(a, dict) and a.get("id")
        }
        save_army(
            gw,
            resolved_city,
            args.officer,
            args.advisor or None,
            units,
            army_id=args.army_id or "",
            default_formation=args.formation or "truy",
            default_tactic=args.tactic or "balanced",
            retreat_below=int(args.retreat_below or 0),
            default_plan=args.plan or "",
        )
        aid = args.army_id or ""
        if not aid:
            after = gw.get_state(city_id=resolved_city, full_sync=True)
            for a in (((after.get("services") or {}).get("military") or {}).get("armies") or []):
                cand = str(a.get("id") or "")
                if cand and cand not in before_ids:
                    aid = cand
                    break
        changed = False
        if not args.no_update_target and aid and sum(units.values()) > 0:
            tp.squad_targets[aid] = units
            changed = True
        if args.select and aid and aid not in tp.army_ids and len(tp.army_ids) < MAX_CAMPAIGN_ARMIES:
            tp.army_ids.append(aid)
            changed = True
        if changed:
            store.save(profile)
        print(f"Đã lưu Đội quân {aid or '(mới)'}: {units}")
        return 0

    if action == "equip":
        if not args.army_id or not args.gear:
            raise ValueError("Cần truyền --army-id và --gear dạng 'infantry_1=gear:armor:1,,;archery_1=gear:weapon:1,,'.")
        unit_gears: list[tuple[str, list[Optional[str]]]] = []
        for seg in str(args.gear).split(";"):
            seg = seg.strip()
            if not seg or "=" not in seg:
                continue
            uid, raw_slots = seg.split("=", 1)
            slots: list[Optional[str]] = [s.strip() or None for s in raw_slots.split(",")]
            while len(slots) < 3:
                slots.append(None)
            unit_gears.append((uid.strip(), slots[:3]))
        equip_army_gear(gw, resolved_city, args.army_id, unit_gears)
        print(f"Đã cập nhật Quân giới cho đội {args.army_id}.")
        return 0

    if action == "release":
        if not args.army_id:
            raise ValueError("Cần truyền --army-id khi dùng --action release.")
        release_army(gw, resolved_city, args.army_id)
        if args.army_id in tp.army_ids or args.army_id in tp.squad_targets:
            tp.army_ids = [x for x in tp.army_ids if x != args.army_id]
            tp.squad_targets.pop(args.army_id, None)
            store.save(profile)
        print(f"Đã giải thể Đội quân {args.army_id}.")
        return 0

    if action == "recruit":
        if not args.unit or not args.qty or int(args.qty) <= 0:
            raise ValueError("Cần truyền --unit và --qty > 0 khi dùng --action recruit.")
        mil = summarize_military_state(state)
        b_copy = int(args.barracks_copy) if args.barracks_copy else int(mil["barracks_copy"] or 1)
        recruit_troops(gw, resolved_city, args.unit, int(args.qty), barracks_copy=b_copy)
        print(f"Đã chiêu binh {int(args.qty):,} {args.unit} (Binh Trường #{b_copy}).")
        return 0

    if action == "transfer":
        if not args.from_army or not args.to_army or not args.family or not args.qty:
            raise ValueError("Cần truyền --from-army, --to-army, --family và --qty.")
        transfer_troops(
            gw,
            resolved_city,
            args.from_army,
            args.to_army,
            args.family,
            int(args.qty),
            release=bool(args.release),
        )
        if args.release:
            tp.army_ids = [x for x in tp.army_ids if x != args.from_army]
            tp.squad_targets.pop(args.from_army, None)
            store.save(profile)
        print(f"Đã chuyển {int(args.qty):,} {args.family}: {args.from_army} → {args.to_army}.")
        return 0

    if action == "balance":
        army_ids = [a.strip() for a in str(args.army_ids).split(",") if a.strip()] if args.army_ids else tp.army_ids
        if len(army_ids) < 2:
            raise ValueError("Cần ít nhất 2 đội quân (--army-ids hoặc chọn sẵn trong hồ sơ).")
        res = balance_selected_squads(gw, resolved_city, state, army_ids, notify=print)
        if not res["transfers"]:
            print("Không có lệnh chuyển quân nào cần thực thi.")
        return 0

    if action == "apply-shared":
        army_ids = [a.strip() for a in str(args.army_ids).split(",") if a.strip()] if args.army_ids else tp.army_ids
        if not army_ids:
            raise ValueError("Cần ít nhất 1 đội quân (--army-ids hoặc chọn sẵn trong hồ sơ).")
        if args.infantry or args.cavalry or args.archery:
            shared = normalize_shared_targets(
                {
                    "infantry": args.infantry or 0,
                    "cavalry": args.cavalry or 0,
                    "archery": args.archery or 0,
                }
            )
        else:
            shared = normalize_shared_targets(tp.shared_targets)
        if sum(shared.values()) <= 0:
            raise ValueError("Cần cấu hình ít nhất 1 binh chủng > 0 (--infantry/--cavalry/--archery hoặc trong hồ sơ).")
        if tp.auto_balance and len(army_ids) >= 2:
            bal_res = balance_selected_squads(gw, resolved_city, state, army_ids, notify=print)
            if bal_res["transfers"]:
                state = gw.get_state(city_id=resolved_city, full_sync=True)
        res = refill_selected_squads(
            gw,
            resolved_city,
            state,
            army_ids,
            {},
            refill_mode="shared",
            shared_targets=shared,
            auto_recruit=True if args.auto_recruit else tp.auto_recruit,
            reserve_pop=args.reserve_pop if args.reserve_pop is not None else tp.recruit_reserve_pop,
            reserve_gold=args.reserve_gold if args.reserve_gold is not None else tp.recruit_reserve_gold,
            notify=print,
        )
        if res["unmet_reasons"]:
            print(f"Biên chế chung — mục chưa thể bù/bỏ qua: {'; '.join(res['unmet_reasons'])}")
        elif not res["refilled"] and not res["recruited"]:
            print("Toàn bộ đội đã chọn đã đạt Biên chế chung.")
        return 0

    raise ValueError(f"Hành động không hợp lệ: {action}")


def _cmd_thao_phat(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    store = ProfileStore(username, server_id)
    profile = store.load()
    tp = profile.thao_phat
    bp = profile.battle
    city_id = args.city_id or cfg.get("city_id") or tp.city_id
    army_ids = [a.strip() for a in args.army_ids.split(",") if a.strip()] if args.army_ids else tp.army_ids
    if args.snapshot_targets:
        if not army_ids:
            raise ValueError("Cần chọn đội quân (--army-ids hoặc trong hồ sơ) trước khi --snapshot-targets.")
        snap_st = gw.get_state(city_id=city_id or None, full_sync=True)
        mil = summarize_military_state(snap_st)
        by_id = {a["id"]: a for a in mil["armies"]}
        cnt = 0
        for aid in army_ids:
            if aid in by_id and sum(by_id[aid]["counts"].values()) > 0:
                tp.squad_targets[aid] = dict(by_id[aid]["counts"])
                cnt += 1
        store.save(profile)
        print(f"Đã chụp Định mức Biên chế cho {cnt} đội quân.")
    train_goal = args.train_morale if args.train_morale is not None else tp.train_morale_goal
    auto_train = (args.train_morale is not None) or tp.auto_train_morale
    min_morale = args.min_morale if args.min_morale is not None else tp.min_morale
    refill_mode = args.refill_mode or tp.refill_mode
    shared_targets = dict(tp.shared_targets)
    if args.shared_infantry is not None:
        shared_targets["infantry"] = max(0, int(args.shared_infantry))
    if args.shared_cavalry is not None:
        shared_targets["cavalry"] = max(0, int(args.shared_cavalry))
    if args.shared_archery is not None:
        shared_targets["archery"] = max(0, int(args.shared_archery))
    task = ThaoPhatTask(
        gw,
        city_id,
        camp_id=args.camp or tp.camp_id,
        stage_mode=args.stage_mode or tp.stage_mode,
        stage_level=args.stage or tp.stage_level,
        army_ids=army_ids,
        formation=args.formation or bp.formation,
        tactic=args.tactic or bp.tactic,
        retreat_below=args.retreat_below if args.retreat_below is not None else bp.retreat_below,
        min_morale=min_morale,
        auto_train_morale=auto_train,
        train_morale_goal=train_goal if train_goal in (0, 60, 80, 100) else 60,
        auto_counter_formation=False if args.no_counter_formation else bp.auto_counter_formation,
        use_advisor_plan=args.advisor_plan if args.advisor_plan is not None else bp.use_advisor_plan,
        target_mode=args.target_mode or bp.target_mode,
        auto_refill=True if args.auto_refill else tp.auto_refill,
        allow_partial_refill=True if args.allow_partial_refill else tp.allow_partial_refill,
        auto_balance=True if args.auto_balance else tp.auto_balance,
        refill_mode=refill_mode,
        shared_targets=shared_targets,
        squad_targets=dict(tp.squad_targets),
        auto_recruit=True if args.auto_recruit else tp.auto_recruit,
        recruit_reserve_pop=args.reserve_pop if args.reserve_pop is not None else tp.recruit_reserve_pop,
        recruit_reserve_gold=args.reserve_gold if args.reserve_gold is not None else tp.recruit_reserve_gold,
        recruit_unit_id=tp.recruit_unit_id,
        recruit_target_count=tp.recruit_target_count,
        max_runs=args.max_runs if args.max_runs is not None else tp.max_runs,
        notify=lambda m: print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True),
    )
    if args.once:
        print("Kết quả:", task.run_step(), flush=True)
        return 0
    engine = AutomationEngine(log_cb=lambda t, m: print(m, flush=True))
    engine.start("thaophat", task, interval=args.interval or tp.interval_seconds)
    return _run_loop(engine, "Thảo phạt")


def _cmd_binh_man(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    profile = ProfileStore(username, server_id).load()
    bm = profile.binh_man
    bp = profile.battle

    if args.auto_capture:
        bp.auto_capture_elite = True
    if args.capture_min_coin is not None:
        bp.capture_min_coin = max(0, int(args.capture_min_coin))
    if args.capture_max_hp_pct is not None:
        bp.capture_max_hp_pct = max(1, min(100, int(args.capture_max_hp_pct)))
    if args.capture_max_attempts is not None:
        bp.capture_max_attempts = max(1, min(50, int(args.capture_max_attempts)))
    if args.auto_claim_emblems:
        bm.auto_claim_emblems = True

    state = gw.get_state(full_sync=True)
    live_cities = DThienHaGateway.list_cities(state)
    live_outposts = list(((state.get("outposts") or {}).get("items")) or [])

    if args.base_id:
        bm.bases = merge_binh_man_bases(bm.bases, live_cities, live_outposts)
        bid = str(args.base_id).strip()
        base_cfg = bm.bases.get(bid) or BinhManBaseConfig(base_id=bid, base_kind="city", name=bid, from_city_id=bid)
        base_cfg.enabled = True
        if args.from_city:
            base_cfg.from_city_id = str(args.from_city).strip()
        if args.radius is not None:
            base_cfg.radius = max(1, int(args.radius))
        if args.man_types:
            base_cfg.man_types = [t.strip() for t in str(args.man_types).split(",") if t.strip() in MAN_CATALOG]
        if args.armies:
            base_cfg.army_ids = [a.strip() for a in str(args.armies).split(",") if a.strip()]
        if args.min_morale is not None:
            base_cfg.min_morale = max(20, min(100, int(args.min_morale)))
        if args.auto_train:
            base_cfg.auto_train_morale = True
        if args.auto_refill:
            base_cfg.auto_refill = True
        if args.auto_balance:
            base_cfg.auto_balance = True
        if args.auto_move:
            base_cfg.auto_move_camp = True
        if args.no_auto_move:
            base_cfg.auto_move_camp = False
        if args.approach_distance is not None:
            base_cfg.approach_distance = max(0, min(20, int(args.approach_distance)))
        if args.army_threshold is not None:
            base_cfg.army_threshold = max(0, min(95, int(args.army_threshold)))
        if args.allow_reinforce:
            base_cfg.allow_reinforce = True
        if args.skip_wounded:
            base_cfg.skip_wounded = True
        if args.max_runs is not None:
            base_cfg.max_runs = max(0, int(args.max_runs))
        bm.bases[bid] = base_cfg

    if args.scan_only:
        if not bm.bases:
            bm.bases = merge_binh_man_bases(bm.bases, live_cities, live_outposts)
        target_id = str(args.base_id or "").strip()
        if not target_id:
            target_id = next((k for k, v in bm.bases.items() if v.enabled), next(iter(bm.bases), ""))
        if not target_id:
            raise ValueError("Không tìm thấy căn cứ nào để quét Trại Man.")
        bcfg = bm.bases[target_id]
        ox, oy, sites = scan_man_sites_for_base(gw, state, bcfg, limit=30)
        print(f"Quét quanh {bcfg.name or target_id} ({ox}, {oy}) · R={bcfg.radius}: {len(sites)} mục tiêu")
        for s in sites:
            flag = " [Đang đánh]" if s.fighting else ""
            march_txt = f" | hành quân ~{format_duration_s(s.march_seconds)}" if s.march_seconds is not None else ""
            print(f"  - {format_man_target_label(s.camp)} @ ({s.x}, {s.y}) cách {s.distance:.1f} ô{march_txt} | id={s.site_id}{flag}")
        return 0

    task = BinhManTask(
        gw,
        bm,
        BattleTacticsConfig.from_profile(bp),
        notify=lambda m: print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True),
    )
    if args.once:
        print("Kết quả:", task.run_step(), flush=True)
        return 0
    engine = AutomationEngine(log_cb=lambda _t, m: print(m, flush=True))
    engine.start("binhman", task, interval=args.interval or bm.interval_seconds)
    return _run_loop(engine, "Bình Man")


def _resolve_cli_helper_caller(
    caller_key: str,
    server_id: str,
    cfg: dict,
    *,
    friendly_logins_sink: Optional[set[str]] = None,
) -> tuple[Optional[DThienHaGateway], str, str]:
    """Khởi tạo gateway Tài khoản Gọi hộ từ Kho Phiên cục bộ (không hỏi mật khẩu)."""
    ck = str(caller_key or "").strip()
    if not ck:
        return None, "", "Chưa chọn Tài khoản Gọi hộ."
    reg = AccountRegistryStore().load()
    entry = reg.accounts.get(ck)
    if entry is None:
        return None, ck, "Không tìm thấy hồ sơ tài khoản gọi hộ."
    if entry.server_id.strip().upper() != str(server_id or "").strip().upper():
        return None, ck, f"Khác máy chủ ({entry.server_id} ≠ {server_id})."
    cookie_store = SessionCookieStore()
    cookie_hdr = cookie_store.load(entry.canonical_key)
    if not cookie_hdr:
        return None, ck, "Tài khoản gọi hộ chưa có phiên đăng nhập lưu sẵn."
    sess = requests.Session()
    base_url = entry.base_url or cfg.get("base_url") or DEFAULT_BASE_URL
    if entry.proxy:
        apply_proxy_to_session(sess, entry.proxy, entry.proxy_user, entry.proxy_pass)
    try:
        info = login_with_cookie(sess, cookie_hdr, base_url=base_url)
    except Exception as exc:
        return None, ck, f"Phiên tài khoản gọi hộ lỗi/hết hạn: {exc}"
    if friendly_logins_sink is not None and info.login:
        friendly_logins_sink.add(str(info.login).strip().lower())
    gw = DThienHaGateway(sess, info.user_id, base_url=base_url)
    install_response_cookie_hook(sess, base_url=base_url)
    return gw, entry.canonical_key, ""


def _cmd_goi_man(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    profile = ProfileStore(username, server_id).load()
    gm = profile.goi_man
    bp = profile.battle

    if args.auto_claim_emblems:
        gm.auto_claim_emblems = True
    if args.avoid_other_radius is not None:
        gm.avoid_other_city_radius = max(
            MIN_GOI_MAN_AVOID_OTHER_RADIUS,
            min(MAX_GOI_MAN_AVOID_OTHER_RADIUS, int(args.avoid_other_radius)),
        )
    if args.caller_key is not None:
        ck = str(args.caller_key).strip()
        if ck:
            gm.caller_enabled = True
            gm.caller_account_key = ck
        else:
            gm.caller_enabled = False
            gm.caller_account_key = ""

    caller_cache: dict[str, tuple[Optional[DThienHaGateway], str, str]] = {}
    registry = AccountRegistryStore().load()
    srv_up = str(server_id or "").strip().upper()
    live_friendly_logins: set[str] = set(
        normalize_friendly_logins(
            [
                entry.username
                for entry in registry.accounts.values()
                if entry.server_id.strip().upper() == srv_up
            ]
            + [username]
        )
    )

    def _caller_resolver(key: str) -> tuple[Optional[DThienHaGateway], str, str]:
        if key == f"{username} @ {server_id}":
            return None, key, "Tài khoản Gọi hộ phải khác tài khoản chính."
        if key not in caller_cache:
            caller_cache[key] = _resolve_cli_helper_caller(
                key,
                server_id,
                cfg,
                friendly_logins_sink=live_friendly_logins,
            )
        return caller_cache[key]

    state = gw.get_state(full_sync=True)
    live_cities = DThienHaGateway.list_cities(state)
    live_outposts = list(((state.get("outposts") or {}).get("items")) or [])

    if args.base_id:
        gm.bases = merge_goi_man_bases(gm.bases, live_cities, live_outposts)
        bid = str(args.base_id).strip()
        base_cfg = gm.bases.get(bid) or GoiManBaseConfig(base_id=bid, base_kind="city", name=bid, from_city_id=bid)
        base_cfg.enabled = True
        if args.from_city:
            base_cfg.from_city_id = str(args.from_city).strip()
        if args.near_radius is not None:
            base_cfg.near_radius = max(MIN_GOI_MAN_NEAR_RADIUS, min(MAX_GOI_MAN_NEAR_RADIUS, int(args.near_radius)))
        if args.man_types:
            base_cfg.man_types = [t.strip() for t in str(args.man_types).split(",") if t.strip() in MAN_CATALOG]
        if args.armies:
            base_cfg.army_ids = [a.strip() for a in str(args.armies).split(",") if a.strip()]
        if args.min_morale is not None:
            base_cfg.min_morale = max(20, min(100, int(args.min_morale)))
        if args.auto_train:
            base_cfg.auto_train_morale = True
        if args.auto_refill:
            base_cfg.auto_refill = True
        if args.auto_balance:
            base_cfg.auto_balance = True
        if args.army_threshold is not None:
            base_cfg.army_threshold = max(0, min(95, int(args.army_threshold)))
        if args.skip_wounded:
            base_cfg.skip_wounded = True
        if args.max_runs is not None:
            base_cfg.max_runs = max(0, int(args.max_runs))
        gm.bases[bid] = base_cfg

    if args.scan_only:
        if not gm.bases:
            gm.bases = merge_goi_man_bases(gm.bases, live_cities, live_outposts)
        target_id = str(args.base_id or "").strip()
        if not target_id:
            target_id = next((k for k, v in gm.bases.items() if v.enabled), next(iter(gm.bases), ""))
        if not target_id:
            raise ValueError("Không tìm thấy căn cứ nào để quét Gọi Man.")
        gcfg = gm.bases[target_id]
        res = scan_goi_man_sites_for_base(
            gw,
            gcfg.base_id,
            gcfg.base_kind,
            gcfg.from_city_id,
            gcfg.near_radius,
            gcfg.man_types,
            state=state,
            army_ids=gcfg.army_ids,
        )
        stock = res.get("token_stock") or {}
        print(
            f"Tồn kho Man tộc lệnh: Sơ cấp={stock.get('basic', 0)}, Trung cấp={stock.get('medium', 0)}, Cao cấp={stock.get('advanced', 0)}"
        )
        counts = res.get("map_counts") or {}
        if counts:
            print("Nguồn toàn bản đồ:", ", ".join(f"{format_man_target_label(k)}={v}" for k, v in counts.items()))
        ox, oy = res["origin"]["x"], res["origin"]["y"]
        sites = res.get("sites") or []
        print(f"Bãi gần quanh {gcfg.name or target_id} ({ox}, {oy}) · R gần={gcfg.near_radius}: {len(sites)} mục tiêu")
        for s in sites:
            march_txt = f" | hành quân ~{format_duration_s(s['march_seconds'])}" if s.get("march_seconds") is not None else ""
            print(f"  - {format_man_target_label(s['camp'])} @ ({s['x']}, {s['y']}) cách {s['distance']:.1f} ô{march_txt} | id={s['site_id']}")
        return 0

    task = GoiManTask(
        gw,
        gm,
        BattleTacticsConfig.from_profile(bp),
        binh_man_profile_getter=lambda: profile.binh_man,
        caller_resolver=_caller_resolver,
        friendly_logins_getter=lambda: frozenset(live_friendly_logins),
        notify=lambda m: print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True),
    )
    if args.once:
        print("Kết quả:", task.run_step(), flush=True)
        return 0
    engine = AutomationEngine(log_cb=lambda _t, m: print(m, flush=True))
    engine.start("goiman", task, interval=args.interval or gm.interval_seconds)
    return _run_loop(engine, "Gọi Man")


def _cmd_arena(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    profile = ProfileStore(username, server_id).load()
    ap = profile.arena
    if args.city_id:
        ap.city_id = args.city_id
    if args.session:
        ap.session_filter = args.session
    if args.no_auto_register:
        ap.auto_register = False
    task = ArenaTask(
        gw,
        ap,
        notify=lambda m: print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True),
    )
    if args.once:
        print("Kết quả:", task.run_step(), flush=True)
        return 0
    engine = AutomationEngine(log_cb=lambda _t, m: print(m, flush=True))
    engine.start("arena", task, interval=args.interval or ap.interval_seconds)
    return _run_loop(engine, "Lôi Đài")


def _cmd_welfare(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    profile = ProfileStore(username, server_id).load()
    wf = profile.welfare
    if args.no_stipend:
        wf.auto_stipend = False
    if args.no_online_gift:
        wf.auto_online_gift = False
    if args.no_festival_dice:
        wf.auto_festival_dice = False
    if args.interval is not None:
        wf.interval_seconds = max(10.0, float(args.interval))
    if not wf.enabled:
        raise ValueError("Cả Bổng lộc, Quà Online và Hành trình Đèn Sao đều đang tắt.")
    task = WelfareTask(
        gw,
        wf,
        notify=lambda m: print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True),
    )
    if args.once:
        try:
            print("Kết quả:", task.run_step(), flush=True)
        finally:
            task.on_stop()
        return 0
    engine = AutomationEngine(log_cb=lambda _t, m: print(m, flush=True))
    engine.start("welfare", task, interval=wf.interval_seconds)
    return _run_loop(engine, "Phúc lợi")


def _cmd_tutorial(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    profile = ProfileStore(username, server_id).load()
    tut = profile.tutorial
    if args.no_build_pass:
        tut.auto_build_pass = False
    if args.no_expand:
        tut.auto_expand = False
    if args.no_economy:
        tut.auto_economy = False
    if args.interval is not None:
        tut.interval_seconds = max(3.0, min(300.0, float(args.interval)))
    task = TutorialTask(
        gw,
        tut,
        battle_config=BattleTacticsConfig.from_profile(profile.battle),
        notify=lambda m: print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True),
    )
    if args.once:
        print("Kết quả:", task.run_step(), flush=True)
        return 0
    engine = AutomationEngine(log_cb=lambda _t, m: print(m, flush=True))
    engine.start("tutorial", task, interval=tut.interval_seconds)
    return _run_loop(engine, "Hành trình Tân thủ")


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = _load_json_config(args.config)
    gw, username, server_id = _authenticate(args, cfg)
    profile = ProfileStore(username, server_id).load()
    city_id = args.city_id or cfg.get("city_id") or ""
    engine = AutomationEngine(log_cb=lambda t, m: print(f"[{t}] {m}"))

    bp = profile.building
    if bp.cities:
        b_tasks = [
            BuildingTask(gw, cid, c.plans, even_upgrade=bp.even_upgrade, use_queue=bp.use_queue)
            for cid, c in bp.cities.items()
            if c.enabled and c.plans
        ]
        if b_tasks:
            engine.start("building", b_tasks if len(b_tasks) > 1 else b_tasks[0], interval=bp.interval_seconds)

    rp = profile.research
    if rp.plans:
        engine.start(
            "research",
            ResearchTask(gw, rp.city_id or city_id, rp.plans, even_research=rp.even_research, use_queue=rp.use_queue),
            interval=rp.interval_seconds,
        )

    cp = profile.craft
    if cp.cities:
        c_tasks = build_craft_tasks(gw, cp)
        if c_tasks:
            engine.start("craft", c_tasks if len(c_tasks) > 1 else c_tasks[0], interval=cp.interval_seconds)

    tp = profile.thao_phat
    bp_tactics = profile.battle
    engine.start(
        "thaophat",
        ThaoPhatTask(
            gw,
            tp.city_id or city_id,
            camp_id=tp.camp_id,
            stage_mode=tp.stage_mode,
            stage_level=tp.stage_level,
            army_ids=tp.army_ids,
            formation=bp_tactics.formation,
            tactic=bp_tactics.tactic,
            retreat_below=bp_tactics.retreat_below,
            auto_counter_formation=bp_tactics.auto_counter_formation,
            use_advisor_plan=bp_tactics.use_advisor_plan,
            target_mode=bp_tactics.target_mode,
            min_morale=tp.min_morale,
            auto_train_morale=tp.auto_train_morale,
            train_morale_goal=tp.train_morale_goal,
            auto_refill=tp.auto_refill,
            allow_partial_refill=tp.allow_partial_refill,
            auto_balance=tp.auto_balance,
            refill_mode=tp.refill_mode,
            shared_targets=dict(tp.shared_targets),
            squad_targets=dict(tp.squad_targets),
            auto_recruit=tp.auto_recruit,
            recruit_reserve_pop=tp.recruit_reserve_pop,
            recruit_reserve_gold=tp.recruit_reserve_gold,
            max_runs=tp.max_runs,
        ),
        interval=tp.interval_seconds,
    )
    wf = profile.welfare
    if wf.enabled:
        engine.start("welfare", WelfareTask(gw, wf), interval=wf.interval_seconds)
    return _run_loop(engine, "Tất cả tác vụ")


def _cmd_web(args: argparse.Namespace) -> int:
    from .web.server import main as web_main

    web_args = ["--host", args.host, "--port", str(args.port)]
    if getattr(args, "data_dir", None):
        web_args.extend(["--data-dir", str(args.data_dir)])
    if getattr(args, "no_auth", False):
        web_args.append("--no-auth")
    return web_main(web_args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dthienha",
        description="Auto Xây dựng, Nghiên cứu, Thảo phạt cho D-Game: Thiên Hạ (play.dgamethienha.xyz)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_log = sub.add_parser("login", help="Mở trình duyệt đăng nhập và lưu phiên cookie mã hóa cục bộ")
    p_log.add_argument("--config", help="Đường dẫn file JSON cấu hình")
    p_log.add_argument("--base-url", default=None, help=f"Địa chỉ game (mặc định {DEFAULT_BASE_URL})")
    p_log.add_argument("--server", default=None, help="Mã máy chủ (mặc định S1)")
    p_log.add_argument("--username", default=None, help="Tên tài khoản cần kiểm tra khớp (tùy chọn)")
    p_log.add_argument("--proxy", default=None, help="Proxy (http/https/socks5)")
    p_log.add_argument("--timeout", type=float, default=300.0, help="Thời gian chờ tối đa (giây, mặc định 300)")
    p_log.add_argument("--browser-path", default=None, help="Đường dẫn tùy chọn tới Chrome/Edge executable")
    p_log.set_defaults(func=_cmd_login)

    p_ins = sub.add_parser("inspect", help="Kiểm tra trạng thái thành, công trình, khoa kỹ và Thảo phạt")
    _add_auth_args(p_ins)
    p_ins.set_defaults(func=_cmd_inspect)

    p_bld = sub.add_parser("build", help="Chạy tự động Xây dựng")
    _add_auth_args(p_bld)
    p_bld.add_argument("--once", action="store_true", help="Chỉ chạy 1 bước rồi thoát")
    p_bld.set_defaults(func=_cmd_build)

    p_res = sub.add_parser("research", help="Chạy tự động Nghiên cứu")
    _add_auth_args(p_res)
    p_res.add_argument("--once", action="store_true", help="Chỉ chạy 1 bước rồi thoát")
    p_res.set_defaults(func=_cmd_research)

    p_craft = sub.add_parser("craft", help="Chạy tự động Chế tạo Quân giới")
    _add_auth_args(p_craft)
    p_craft.add_argument("--gear", default=None, help="Mã quân giới (cách nhau bằng dấu phẩy, vd gear:armor:1,gear:weapon:1)")
    p_craft.add_argument("--target", type=int, default=0, help="Mục tiêu tồn kho khi dùng --gear (0 = liên tục)")
    p_craft.add_argument("--craft-now", type=int, default=None, help="Chế tạo thủ công ngay 1 mẻ với số lượng chỉ định")
    p_craft.add_argument("--cancel", default=None, help="Hủy mẻ chế tạo đang chạy theo mã lệnh command")
    p_craft.add_argument("--even", action="store_true", help="Chế đều (ưu tiên món tồn kho thấp hơn)")
    p_craft.add_argument("--no-even", action="store_true", help="Tắt chế đều (ưu tiên theo thứ tự danh sách)")
    p_craft.add_argument("--keep-monitoring", action="store_true", help="Duy trì theo dõi và bù kho khi tụt dưới mục tiêu")
    p_craft.add_argument("--no-keep-monitoring", action="store_true", help="Tự dừng khi đạt mục tiêu")
    p_craft.add_argument("--min-batch", type=int, default=None, help="Cỡ mẻ tối thiểu")
    p_craft.add_argument("--max-batch", type=int, default=None, help="Cỡ mẻ tối đa (0 = tối đa theo xưởng)")
    p_craft.add_argument("--once", action="store_true", help="Chỉ chạy 1 bước rồi thoát")
    p_craft.set_defaults(func=_cmd_craft)

    p_pa = sub.add_parser("prepare-armies", help="Biên chế quân đội (tướng, mưu sĩ, quân số) và luyện sĩ khí")
    _add_auth_args(p_pa)
    p_pa.add_argument("--num-armies", type=int, default=3)
    p_pa.add_argument("--infantry", type=int, default=1000)
    p_pa.add_argument("--archery", type=int, default=1000)
    p_pa.add_argument("--cavalry", type=int, default=0)
    p_pa.add_argument("--no-advisor", action="store_true")
    p_pa.add_argument("--formation", default="truy")
    p_pa.add_argument("--tactic", default="assault")
    p_pa.add_argument("--retreat-below", type=int, default=0)
    p_pa.add_argument("--train-morale", type=int, default=100, help="Luyện sĩ khí đến mức này (0 = không luyện)")
    p_pa.set_defaults(func=_cmd_prepare_armies)

    p_army = sub.add_parser("army", help="Quản lý Biên chế Quân đội (list/save/equip/release/recruit/transfer/balance/apply-shared)")
    _add_auth_args(p_army)
    p_army.add_argument("--action", choices=["list", "save", "equip", "release", "recruit", "transfer", "balance", "apply-shared"], default="list")
    p_army.add_argument("--army-id", default=None)
    p_army.add_argument("--officer", default=None)
    p_army.add_argument("--advisor", default=None)
    p_army.add_argument("--infantry", type=int, default=0)
    p_army.add_argument("--archery", type=int, default=0)
    p_army.add_argument("--cavalry", type=int, default=0)
    p_army.add_argument("--siege", type=int, default=0)
    p_army.add_argument("--formation", default="truy")
    p_army.add_argument("--tactic", default="balanced")
    p_army.add_argument("--retreat-below", type=int, default=0)
    p_army.add_argument("--plan", default="")
    p_army.add_argument("--no-update-target", action="store_true")
    p_army.add_argument("--select", action="store_true")
    p_army.add_argument("--unit", default=None)
    p_army.add_argument("--gear", default=None, help="VD: infantry_1=gear:armor:1,,;archery_1=gear:weapon:1,,")
    p_army.add_argument("--qty", type=int, default=None)
    p_army.add_argument("--barracks-copy", type=int, default=None)
    p_army.add_argument("--from-army", default=None)
    p_army.add_argument("--to-army", default=None)
    p_army.add_argument("--family", choices=list(TROOP_ORDER), default=None)
    p_army.add_argument("--release", action="store_true")
    p_army.add_argument("--army-ids", default=None)
    p_army.add_argument("--auto-recruit", action="store_true")
    p_army.add_argument("--reserve-pop", type=int, default=None)
    p_army.add_argument("--reserve-gold", type=int, default=None)
    p_army.set_defaults(func=_cmd_army)

    p_tp = sub.add_parser("thao-phat", help="Chạy tự động Thảo phạt")
    _add_auth_args(p_tp)
    p_tp.add_argument("--camp", choices=list(CAMPAIGN_CATALOG.keys()), default=None)
    p_tp.add_argument("--stage-mode", choices=["auto_next", "repeat_cleared", "fixed"], default=None)
    p_tp.add_argument("--stage", type=int, default=None)
    p_tp.add_argument("--army-ids", default=None, help="Danh sách army_id cách nhau bằng dấu phẩy")
    p_tp.add_argument("--formation", default=None)
    p_tp.add_argument("--tactic", default=None)
    p_tp.add_argument("--retreat-below", type=int, default=None)
    p_tp.add_argument("--min-morale", type=int, default=None)
    p_tp.add_argument("--train-morale", type=int, default=None, help="Mục tiêu sĩ khí (0|60|80|100)")
    p_tp.add_argument("--no-counter-formation", action="store_true")
    p_tp.add_argument("--target-mode", choices=list(TARGET_MODES.keys()), default=None, help="Chế độ phân bổ mục tiêu")
    p_tp.add_argument("--advisor-plan", default=None, help="Mưu kế Mưu sĩ: auto|ambush|onslaught|flood|fire|counter")
    p_tp.add_argument("--auto-refill", action="store_true", help="Tự bù quân theo Định mức Biên chế")
    p_tp.add_argument("--allow-partial-refill", action="store_true", help="Cho phép xuất quân khi bù chưa đủ")
    p_tp.add_argument("--auto-balance", action="store_true", help="Tự san đều quân giữa các đội đã chọn")
    p_tp.add_argument("--refill-mode", choices=["per_squad", "shared"], default=None, help="Chế độ định mức (per_squad|shared)")
    p_tp.add_argument("--shared-infantry", type=int, default=None, help="Số Bộ binh trong Biên chế chung")
    p_tp.add_argument("--shared-cavalry", type=int, default=None, help="Số Kỵ binh trong Biên chế chung")
    p_tp.add_argument("--shared-archery", type=int, default=None, help="Số Cung thủ trong Biên chế chung")
    p_tp.add_argument("--auto-recruit", action="store_true", help="Tự chiêu binh khi kho dự bị thiếu")
    p_tp.add_argument("--reserve-pop", type=int, default=None, help="Ngưỡng Dự trữ Dân nhàn rỗi")
    p_tp.add_argument("--reserve-gold", type=int, default=None, help="Ngưỡng Dự trữ Vàng")
    p_tp.add_argument("--snapshot-targets", action="store_true", help="Chụp quân số hiện tại làm Định mức Biên chế")
    p_tp.add_argument("--max-runs", type=int, default=None)
    p_tp.add_argument("--once", action="store_true", help="Chỉ chạy 1 bước rồi thoát")
    p_tp.set_defaults(func=_cmd_thao_phat)

    p_bm = sub.add_parser("binh-man", help="Chạy tự động Bình Man đa căn cứ (Thành trì & Doanh trại)")
    _add_auth_args(p_bm)
    p_bm.add_argument("--base-id", default=None, help="ID căn cứ (Thành hoặc Doanh trại)")
    p_bm.add_argument("--from-city", default=None, help="Thành quản quân cho Doanh trại")
    p_bm.add_argument("--man-types", default=None, help="Danh sách bộ tộc/Quân hội cách nhau dấu phẩy (VD: uy-quoc,tien-ti,vd27-snow,vd27-wind)")
    p_bm.add_argument("--radius", type=int, default=None, help="Bán kính quét (ô)")
    p_bm.add_argument("--armies", default=None, help="Danh sách army_id cách nhau dấu phẩy")
    p_bm.add_argument("--min-morale", type=int, default=None, help="Sĩ khí tối thiểu (20..100)")
    p_bm.add_argument("--auto-train", action="store_true", help="Tự luyện sĩ khí trước khi xuất quân")
    p_bm.add_argument("--auto-refill", action="store_true", help="Tự bù quân theo định mức")
    p_bm.add_argument("--auto-balance", action="store_true", help="Tự san đều quân")
    p_bm.add_argument("--auto-move", action="store_true", help="Bật tự dời Doanh trại áp sát")
    p_bm.add_argument("--no-auto-move", action="store_true", help="Tắt tự dời Doanh trại áp sát")
    p_bm.add_argument("--approach-distance", type=int, default=None, help="Cự ly tiếp cận Doanh trại (0..20 ô)")
    p_bm.add_argument("--army-threshold", type=int, default=None, help="Ngưỡng quân hồi Thành của Doanh trại (0..95%%, 0=tắt)")
    p_bm.add_argument("--allow-reinforce", action="store_true", help="Cho phép tiếp viện Trại Man đang giao chiến")
    p_bm.add_argument("--skip-wounded", action="store_true", help="Bỏ qua đội trọng thương thay vì tạm dừng")
    p_bm.add_argument("--max-runs", type=int, default=None, help="Số lượt tối đa mỗi căn cứ (0 = không giới hạn)")
    p_bm.add_argument("--auto-capture", action="store_true", help="Bật Tự động Bắt sống Tướng Man")
    p_bm.add_argument("--capture-min-coin", type=int, default=None, help="Sàn Coin tối thiểu khi Bắt sống")
    p_bm.add_argument("--capture-max-hp-pct", type=int, default=None, help="Ngưỡng %% quân địch tối đa để Bắt sống")
    p_bm.add_argument("--capture-max-attempts", type=int, default=None, help="Giới hạn số lần thử Bắt sống mỗi trận")
    p_bm.add_argument("--auto-claim-emblems", action="store_true", help="Tự đổi Phù hiệu Man tộc đủ mốc")
    p_bm.add_argument("--scan-only", action="store_true", help="Chỉ quét xem trước Trại Man rồi thoát")
    p_bm.add_argument("--once", action="store_true", help="Chỉ chạy 1 bước rồi thoát")
    p_bm.set_defaults(func=_cmd_binh_man)

    p_gm = sub.add_parser("goi-man", help="Chạy tự động Gọi Man đa căn cứ bằng Man tộc lệnh")
    _add_auth_args(p_gm)
    p_gm.add_argument("--base-id", default=None, help="ID căn cứ (Thành hoặc Doanh trại)")
    p_gm.add_argument("--from-city", default=None, help="Thành quản quân cho Doanh trại")
    p_gm.add_argument("--man-types", default=None, help="Danh sách bộ tộc/Quân hội cách nhau dấu phẩy")
    p_gm.add_argument("--near-radius", type=int, default=None, help=f"Bán kính gần quanh căn cứ ({MIN_GOI_MAN_NEAR_RADIUS}..{MAX_GOI_MAN_NEAR_RADIUS} ô)")
    p_gm.add_argument(
        "--avoid-other-radius",
        type=int,
        default=None,
        help=(
            f"Bán kính né Thành Lv.3+/Doanh trại người chơi khác "
            f"({MIN_GOI_MAN_AVOID_OTHER_RADIUS}..{MAX_GOI_MAN_AVOID_OTHER_RADIUS} ô, 0 = tắt, mặc định {DEFAULT_GOI_MAN_AVOID_OTHER_RADIUS})"
        ),
    )
    p_gm.add_argument("--caller-key", default=None, help="Khóa Tài khoản Gọi hộ đã lưu phiên cùng máy chủ (VD: 'helper @ S1')")
    p_gm.add_argument("--armies", default=None, help="Danh sách army_id cách nhau dấu phẩy")
    p_gm.add_argument("--min-morale", type=int, default=None, help="Sĩ khí tối thiểu (20..100)")
    p_gm.add_argument("--auto-train", action="store_true", help="Tự luyện sĩ khí trước khi gọi/xuất quân")
    p_gm.add_argument("--auto-refill", action="store_true", help="Tự bù quân theo định mức")
    p_gm.add_argument("--auto-balance", action="store_true", help="Tự san đều quân")
    p_gm.add_argument("--army-threshold", type=int, default=None, help="Ngưỡng quân hồi Thành của Doanh trại (0..95%%, 0=tắt)")
    p_gm.add_argument("--skip-wounded", action="store_true", help="Bỏ qua đội trọng thương thay vì tạm dừng")
    p_gm.add_argument("--max-runs", type=int, default=None, help="Số lượt tối đa mỗi căn cứ (0 = không giới hạn)")
    p_gm.add_argument("--auto-claim-emblems", action="store_true", help="Tự đổi Phù hiệu Man tộc đủ mốc")
    p_gm.add_argument("--scan-only", action="store_true", help="Chỉ quét bãi gần, nguồn toàn bản đồ & tồn kho lệnh rồi thoát")
    p_gm.add_argument("--once", action="store_true", help="Chỉ chạy 1 bước rồi thoát")
    p_gm.set_defaults(func=_cmd_goi_man)

    p_bt = sub.add_parser("battle", help="Chạy Giám sát Chiến trường tự động cho mọi trận đang diễn ra")
    _add_auth_args(p_bt)
    p_bt.add_argument("--target-mode", choices=list(TARGET_MODES.keys()), default=None, help="Chế độ phân bổ mục tiêu")
    p_bt.add_argument("--formation", default=None)
    p_bt.add_argument("--tactic", default=None)
    p_bt.add_argument("--retreat-below", type=int, default=None)
    p_bt.add_argument("--no-counter-formation", action="store_true")
    p_bt.add_argument("--advisor-plan", default=None, help="Mưu kế Mưu sĩ: auto|ambush|onslaught|flood|fire|counter")
    p_bt.add_argument("--once", action="store_true", help="Chỉ chạy 1 bước rồi thoát")
    p_bt.set_defaults(func=_cmd_battle)

    p_ar = sub.add_parser("arena", help="Chạy tự động đăng ký, lưu biên chế và giám sát Lôi Đài")
    _add_auth_args(p_ar)
    p_ar.add_argument("--session", choices=["all", "morning", "evening"], default=None, help="Khung giờ Lôi Đài")
    p_ar.add_argument("--no-auto-register", action="store_true", help="Không tự đăng ký / lưu biên chế, chỉ giám sát trận")
    p_ar.add_argument("--once", action="store_true", help="Chỉ chạy 1 bước rồi thoát")
    p_ar.set_defaults(func=_cmd_arena)

    p_wf = sub.add_parser("welfare", help="Chạy tự động nhận Phúc lợi (Bổng lộc, Quà Online & Hành trình Đèn Sao)")
    _add_auth_args(p_wf)
    p_wf.add_argument("--no-stipend", action="store_true", help="Không tự nhận Bổng lộc")
    p_wf.add_argument("--no-online-gift", action="store_true", help="Không tự nhận Quà Online")
    p_wf.add_argument("--no-festival-dice", action="store_true", help="Không tự gieo xúc xắc Hành trình Đèn Sao")
    p_wf.add_argument("--once", action="store_true", help="Chỉ chạy 1 bước rồi thoát")
    p_wf.set_defaults(func=_cmd_welfare)

    p_tut = sub.add_parser("tutorial", help="Chạy tự động Hành trình Tân thủ (01 → 60 & 4 mốc Phồn vinh)")
    _add_auth_args(p_tut)
    p_tut.add_argument("--no-build-pass", action="store_true", help="Không tự mua gói 3 suất xây (01A, 50 Coin)")
    p_tut.add_argument("--no-expand", action="store_true", help="Không tự khởi công mở Thành cấp 2/3 (30/60)")
    p_tut.add_argument("--no-economy", action="store_true", help="Tắt tự điều phối Đoàn khai thác & thuế suất")
    p_tut.add_argument("--once", action="store_true", help="Chỉ chạy 1 bước rồi thoát")
    p_tut.set_defaults(func=_cmd_tutorial)

    p_run = sub.add_parser("run", help="Chạy đồng thời Xây dựng + Nghiên cứu + Thảo phạt")
    _add_auth_args(p_run)
    p_run.set_defaults(func=_cmd_run)

    p_web = sub.add_parser("web", help="Khởi động Bảng điều khiển Web Dashboard")
    p_web.add_argument("--host", default=os.environ.get("DTHIENHA_WEB_HOST") or "127.0.0.1")
    p_web.add_argument("--port", type=int, default=int(os.environ.get("DTHIENHA_WEB_PORT") or "8080"))
    p_web.add_argument("--data-dir", default=None, help="Thư mục lưu cấu hình, hồ sơ, logs và web_auth.json")
    p_web.add_argument(
        "--no-auth",
        action="store_true",
        help="Tắt xác thực Phiên Quản Trị Web (chỉ có hiệu lực khi bind loopback)",
    )
    p_web.set_defaults(func=_cmd_web)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except TurnstileRequiredError as exc:
        print(f"[Turnstile] {exc}", file=sys.stderr)
        return 2
    except (LoginError, GatewayError, ValueError, OSError) as exc:
        print(f"[Lỗi] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
