"""Giao diện Desktop (Tkinter) theo bố cục & bảng màu tối của auto-linhvuong-tq."""

import json
import shutil
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Any, Mapping, Optional

from .auth import LoginError, TurnstileRequiredError
from .browser_login import BrowserLoginCancelledError, login_via_browser
from .catalog import (
    ADVISOR_PLAN_OPTIONS,
    ARENA_ADVISOR_PLANS,
    ARENA_DEFAULT_PLAN_OPTIONS,
    ARENA_FORMATIONS,
    ARENA_GEARS,
    ARENA_MAIN_GEAR_TYPE,
    ARENA_MAX_TROOPS,
    ARENA_SESSIONS,
    ARENA_TACTICS,
    ARENA_TROOP_KINDS,
    ARMY_DEFAULT_PLAN_OPTIONS,
    ARMY_FORMATIONS,
    ARMY_RETREAT_OPTIONS,
    ARMY_TACTICS,
    BUILDING_LABELS,
    CAMPAIGN_LABELS,
    CIVIC_AID_LABELS,
    DEFAULT_CAPTURE_MAX_ATTEMPTS,
    DEFAULT_CAPTURE_MAX_HP_PCT,
    DEFAULT_CAPTURE_MIN_COIN,
    DEFAULT_GOI_MAN_NEAR_RADIUS,
    FORMATIONS,
    GEAR_CATALOG,
    GEAR_TIER_ROMAN,
    LOG_CHANNEL_LABELS,
    MAN_CATALOG,
    MAN_ORDER,
    MAN_TOKENS,
    MAN_TOKEN_ORDER,
    MAX_GOI_MAN_NEAR_RADIUS,
    MIN_COMBAT_MORALE,
    MIN_GOI_MAN_NEAR_RADIUS,
    REFILL_MODES,
    RESOURCE_LABELS,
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
    WORKSHOP_CATALOG,
    WORKSHOP_LABELS,
    WORLD_MAP_SIZE,
    format_man_target_label,
    is_festival_man,
)
from .gateway import GatewayError
from .military import calc_gear_limited_troop_cap, evaluate_transfer, resolve_shared_squad_plan
from .paths import browser_profile_dir, ephemeral_browser_profile_dir
from .profile import (
    BinhManBaseConfig,
    BuildingCityConfig,
    BuildingPlan,
    CraftCityConfig,
    Profile,
    TechPlan,
    dedupe_army_ids,
    filter_army_order_by_present,
    group_building_plans_by_type,
    group_craft_plans_by_workshop,
    merge_city_craft_plans,
    merge_research_plans,
    move_army_id_order,
    sort_armies_by_order,
    toggle_army_id_order,
)
from .runtime import AccountSession, WorkspaceManager
from .tasks.base import format_duration_s

BG = "#14161f"
BG_DEEP = "#0d0e15"
CARD = "#1e2130"
CARD_2 = "#25293d"
BORDER = "#2f354d"
FG = "#e8eaf2"
MUTED = "#8a90b0"
ACCENT = "#6c7bff"
SUCCESS = "#28a745"
DANGER = "#dc3545"
INFO = "#38bdf8"


def _format_army_status_label(a: dict[str, Any]) -> str:
    """Định dạng trạng thái đội quân dùng chung giữa Thảo Phạt và Bình Man."""
    if a.get("wounded"):
        if a.get("healing") and a.get("healing_until"):
            eta = time.strftime("%d/%m %H:%M", time.localtime(int(a["healing_until"]) / 1000.0))
            return f"Đang chữa đến {eta}"
        return "Trọng thương"
    if a.get("missingCore"):
        return "Thiếu Lõi xa"
    return "Sẵn sàng" if a.get("ready") else str(a.get("status") or "Bận")


class LabelMapping:
    """Ánh xạ 2 chiều giữa mã kỹ thuật nội bộ và nhãn tiếng Việt hiển thị trên dropbox."""

    def __init__(self, mapping: Mapping[str, str]):
        self._key_to_label: dict[str, str] = {}
        self._label_to_key: dict[str, str] = {}
        self.set_options(mapping)

    def set_options(self, mapping: Mapping[str, str]) -> list[str]:
        self._key_to_label = {str(k): str(v) for k, v in mapping.items()}
        self._label_to_key = {v: k for k, v in self._key_to_label.items()}
        return list(self._key_to_label.values())

    @property
    def labels(self) -> list[str]:
        return list(self._key_to_label.values())

    def label_for(self, key: str, default: str = "") -> str:
        k = str(key if key is not None else "")
        if k in self._key_to_label:
            return self._key_to_label[k]
        if default in self._key_to_label:
            return self._key_to_label[default]
        return next(iter(self._key_to_label.values()), "")

    def key_for(self, label: str, default: str = "") -> str:
        lbl = str(label if label is not None else "")
        if lbl in self._label_to_key:
            return self._label_to_key[lbl]
        if lbl in self._key_to_label:
            return lbl
        if default in self._key_to_label:
            return default
        return next(iter(self._key_to_label.keys()), default)


class _LabeledCombobox:
    """Wrapper `ttk.Combobox(state='readonly')` hiển thị thuần tiếng Việt, đọc/ghi bằng mã kỹ thuật."""

    def __init__(
        self,
        parent: tk.Misc,
        mapping: Mapping[str, str],
        *,
        initial_key: Optional[str] = None,
        width: Optional[int] = None,
        on_change=None,
    ):
        self.mapping = LabelMapping(mapping)
        self.var = tk.StringVar()
        kwargs: dict = {"textvariable": self.var, "values": self.mapping.labels, "state": "readonly"}
        if width is not None:
            kwargs["width"] = width
        self.widget = ttk.Combobox(parent, **kwargs)
        if initial_key is not None:
            self.set_key(initial_key)
        elif self.mapping.labels:
            self.var.set(self.mapping.labels[0])
        if on_change is not None:
            self.widget.bind("<<ComboboxSelected>>", lambda _e: on_change())

    def set_options(self, mapping: Mapping[str, str], selected_key: Optional[str] = None) -> None:
        cur = self.get_key() if selected_key is None else str(selected_key)
        labels = self.mapping.set_options(mapping)
        self.widget.configure(values=labels)
        if labels:
            self.set_key(cur)
        else:
            self.var.set("")

    def get_key(self) -> str:
        return self.mapping.key_for(self.var.get())

    def set_key(self, key: str) -> None:
        self.var.set(self.mapping.label_for(key))


def _clamp_level(raw: str | int, default: int = 10, lo: int = 1, hi: int = 35) -> int:
    try:
        val = int(str(raw).strip())
    except (TypeError, ValueError):
        val = default
    return max(lo, min(hi, val))


class DThienHaApp(tk.Tk):
    def __init__(self, manager: Optional[WorkspaceManager] = None):
        super().__init__()
        self.title("Auto D-Game: Thiên Hạ")
        self.geometry("1220x780")
        self.minsize(980, 640)
        self.configure(bg=BG)

        self.manager = manager or WorkspaceManager()
        self.current_session: Optional[AccountSession] = None
        self._adding_new: bool = False
        self._current_state: Optional[dict] = None
        self._state_by_city: dict[str, dict] = {}
        self._selected_bld_city_id: str = ""
        self._selected_craft_city_id: str = ""
        self._craft_ws_commands: dict[str, str] = {}
        self._selected_army_order: list[str] = []
        self._selected_battle_run_id: str = ""
        self._battle_run_labels: dict[str, str] = {}
        self._save_timer_id: Optional[str] = None
        self._syncing_ui: bool = False
        self._browser_cancel: Optional[threading.Event] = None
        self._browser_running: bool = False
        self._last_sidebar_sig: tuple = ()

        self._setup_styles()
        self._build_shell()
        self._refresh_sidebar()
        self._load_initial_selection()
        self.after(2000, self._poll_ui)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(".", background=BG, foreground=FG, fieldbackground=BG_DEEP)
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("TLabel", background=BG, foreground=FG, font=("Segoe UI", 9))
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=CARD, foreground=FG, font=("Segoe UI", 13, "bold"))
        style.configure("TCheckbutton", background=CARD, foreground=FG)
        style.map("TCheckbutton", background=[("active", CARD)])
        style.configure("Card.TLabelframe", background=CARD, bordercolor=BORDER, relief="solid")
        style.configure(
            "Card.TLabelframe.Label",
            background=CARD,
            foreground=FG,
            font=("Segoe UI", 9, "bold"),
        )
        style.configure("TEntry", fieldbackground=BG_DEEP, foreground=FG, bordercolor=BORDER)
        style.configure("TCombobox", fieldbackground=BG_DEEP, foreground=FG, background=CARD_2)
        style.map("TCombobox", fieldbackground=[("readonly", BG_DEEP)], foreground=[("readonly", FG)])

        style.configure("Action.TButton", background=CARD_2, foreground=FG, bordercolor=BORDER, padding=(8, 4))
        style.map("Action.TButton", background=[("active", "#323854")])
        style.configure("Primary.TButton", background=ACCENT, foreground="#ffffff", bordercolor=ACCENT, padding=(8, 4))
        style.map("Primary.TButton", background=[("active", "#8591ff")])
        style.configure("Success.TButton", background=SUCCESS, foreground="#ffffff", bordercolor=SUCCESS, padding=(8, 4))
        style.map("Success.TButton", background=[("active", "#31bd52")])
        style.configure("Danger.TButton", background=DANGER, foreground="#ffffff", bordercolor=DANGER, padding=(8, 4))
        style.map("Danger.TButton", background=[("active", "#e84858")])

        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=CARD, foreground=MUTED, padding=(12, 6), font=("Segoe UI", 9, "bold"))
        style.map("TNotebook.Tab", background=[("selected", BG)], foreground=[("selected", ACCENT)])

        style.configure(
            "Treeview",
            background=BG_DEEP,
            foreground=FG,
            fieldbackground=BG_DEEP,
            bordercolor=BORDER,
            rowheight=24,
        )
        style.configure("Treeview.Heading", background="#1a1d2b", foreground=MUTED, font=("Segoe UI", 9, "bold"))
        style.map("Treeview", background=[("selected", "#2e3556")], foreground=[("selected", "#ffffff")])

    # -----------------------------------------------------------------------
    # SHELL: SIDEBAR + WORKSPACE
    # -----------------------------------------------------------------------
    def _build_shell(self) -> None:
        shell = tk.Frame(self, bg=BG)
        shell.pack(fill="both", expand=True)

        # Sidebar trái (không có nút tổng Chạy/Dừng tất cả)
        sidebar = tk.Frame(shell, bg=CARD, width=230, highlightbackground=BORDER, highlightthickness=1)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        tk.Label(
            sidebar,
            text="⚔️ Auto D-Game: Thiên Hạ",
            bg=CARD,
            fg=ACCENT,
            font=("Segoe UI", 11, "bold"),
            anchor="w",
        ).pack(fill="x", padx=12, pady=(12, 8))

        ttk.Button(
            sidebar,
            text="➕ Thêm tài khoản",
            style="Primary.TButton",
            command=self._on_add_account_click,
        ).pack(fill="x", padx=10, pady=(0, 8))

        self.acc_tree = ttk.Treeview(sidebar, columns=("status",), show="tree headings", selectmode="browse")
        self.acc_tree.heading("#0", text="Tài khoản")
        self.acc_tree.heading("status", text="TT")
        self.acc_tree.column("#0", width=150)
        self.acc_tree.column("status", width=60, anchor="center")
        self.acc_tree.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.acc_tree.bind("<<TreeviewSelect>>", self._on_account_selected)

        # Workspace phải
        self.workspace = tk.Frame(shell, bg=BG)
        self.workspace.pack(side="left", fill="both", expand=True)

        # Topbar
        topbar = tk.Frame(self.workspace, bg="#181b27", highlightbackground=BORDER, highlightthickness=1)
        topbar.pack(fill="x")
        self.lbl_ws_title = tk.Label(topbar, text="Chưa chọn tài khoản", bg="#181b27", fg=FG, font=("Segoe UI", 11, "bold"))
        self.lbl_ws_title.pack(side="left", padx=12, pady=8)
        self.lbl_ws_status = tk.Label(topbar, text="⚪ Chờ", bg="#181b27", fg=MUTED, font=("Segoe UI", 9, "bold"))
        self.lbl_ws_status.pack(side="left", padx=6)

        self.btn_logout = ttk.Button(topbar, text="🚪 Đăng xuất", style="Danger.TButton", command=self._on_logout)
        self.btn_refresh = ttk.Button(topbar, text="🔄 Làm mới", style="Action.TButton", command=self._on_refresh_all)
        self.btn_renew_session = ttk.Button(topbar, text="🔄 Gia hạn phiên", style="Action.TButton", command=self._on_renew_session)
        self.btn_relogin = ttk.Button(topbar, text="🔑 Đăng nhập lại", style="Primary.TButton", command=self._on_relogin_click)

        # Profile bar (chỉ hiện khi vào Dashboard)
        self.profile_bar = tk.Frame(self.workspace, bg="#141724", highlightbackground=BORDER, highlightthickness=1)
        self.lbl_profile_name = tk.Label(self.profile_bar, text="📁 Hồ sơ: -", bg="#141724", fg=MUTED, font=("Segoe UI", 9))
        self.lbl_profile_name.pack(side="left", padx=12, pady=5)
        self.var_sess_auto_renew = tk.BooleanVar(value=True)
        self.var_sess_auto_resume = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.profile_bar, text="Tự gia hạn", variable=self.var_sess_auto_renew, command=self._schedule_auto_save).pack(
            side="left", padx=(8, 4), pady=3
        )
        ttk.Checkbutton(self.profile_bar, text="Tự chạy lại tác vụ", variable=self.var_sess_auto_resume, command=self._schedule_auto_save).pack(
            side="left", padx=4, pady=3
        )
        ttk.Button(self.profile_bar, text="📂 Nạp JSON", style="Action.TButton", command=self._import_profile_json).pack(
            side="right", padx=(4, 10), pady=3
        )
        ttk.Button(self.profile_bar, text="💾 Tải JSON", style="Action.TButton", command=self._export_profile_json).pack(
            side="right", padx=4, pady=3
        )
        ttk.Button(self.profile_bar, text="💾 Lưu", style="Action.TButton", command=self._save_profile_manual).pack(
            side="right", padx=4, pady=3
        )

        # Container chứa Login View hoặc Dashboard View
        self.content_holder = tk.Frame(self.workspace, bg=BG)
        self.content_holder.pack(fill="both", expand=True)

        self._build_login_view(self.content_holder)
        self._build_dashboard_view(self.content_holder)

    def _build_login_view(self, parent: tk.Misc) -> None:
        self.login_view = tk.Frame(parent, bg=BG)
        card = tk.Frame(self.login_view, bg=CARD, padx=28, pady=22, highlightbackground=BORDER, highlightthickness=1)
        card.place(relx=0.5, rely=0.5, anchor="center")

        self.lbl_login_title = ttk.Label(card, text="🔑 Đăng Nhập Tài Khoản", style="Title.TLabel")
        self.lbl_login_title.grid(row=0, column=0, columnspan=2, pady=(0, 8))

        tk.Label(
            card,
            text="Cổng đăng nhập game dùng Cloudflare Turnstile.\nBấm Mở trình duyệt đăng nhập để tool tự lấy cookie và lưu mã hóa cục bộ.",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
            justify="center",
        ).grid(row=1, column=0, columnspan=2, pady=(0, 12))

        self.var_user = tk.StringVar()
        self.var_server = tk.StringVar(value="S1")
        self.var_proxy = tk.StringVar()
        self.var_cookie = tk.StringVar()
        self.var_connect = tk.StringVar()

        for row, (label, var) in enumerate(
            [
                ("Tài khoản (tùy chọn):", self.var_user),
                ("Máy chủ:", self.var_server),
                ("Proxy (tùy chọn):", self.var_proxy),
                ("Cookie (thủ công):", self.var_cookie),
                ("Connect URL (thủ công):", self.var_connect),
            ],
            start=2,
        ):
            tk.Label(card, text=label, bg=CARD, fg=MUTED, font=("Segoe UI", 9)).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 10))
            ttk.Entry(card, textvariable=var, width=38).grid(row=row, column=1, sticky="ew", pady=4)

        b_row = tk.Frame(card, bg=CARD)
        b_row.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(12, 6))
        self.btn_browser_login = ttk.Button(
            b_row,
            text="🌐 Mở trình duyệt đăng nhập",
            style="Primary.TButton",
            command=self._on_browser_login,
        )
        self.btn_browser_login.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.btn_browser_cancel = ttk.Button(
            b_row,
            text="Hủy",
            style="Danger.TButton",
            command=self._on_browser_cancel,
            state="disabled",
        )
        self.btn_browser_cancel.pack(side="left", padx=(4, 0))

        m_row = tk.Frame(card, bg=CARD)
        m_row.grid(row=8, column=0, columnspan=2, sticky="ew", pady=4)
        ttk.Button(m_row, text="🔑 Đăng nhập thủ công", style="Success.TButton", command=self._on_login).pack(side="left", padx=(0, 4))
        ttk.Button(m_row, text="💾 Lưu tài khoản", style="Action.TButton", command=self._on_save_account_only).pack(side="left", padx=4)
        self.btn_delete_acc = ttk.Button(m_row, text="🗑️ Xóa", style="Danger.TButton", command=self._on_delete_account)
        self.btn_delete_acc.pack(side="right")

        self.lbl_login_status = tk.Label(card, text="", bg=CARD, fg=INFO, font=("Segoe UI", 9), wraplength=400)
        self.lbl_login_status.grid(row=9, column=0, columnspan=2, pady=(8, 0))

    def _build_dashboard_view(self, parent: tk.Misc) -> None:
        self.dashboard_view = tk.Frame(parent, bg=BG)
        self.notebook = ttk.Notebook(self.dashboard_view)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=8)

        self._build_tab_internal(self.notebook)
        self._build_tab_craft(self.notebook)
        self._build_tab_thaophat(self.notebook)
        self._build_tab_binhman(self.notebook)
        self._build_tab_goiman(self.notebook)
        self._build_tab_battle(self.notebook)
        self._build_tab_arena(self.notebook)
        self._build_tab_overview(self.notebook)
        self._build_tab_logs(self.notebook)
        self.notebook.bind("<<NotebookTabChanged>>", self._on_notebook_tab_changed)

    def _on_notebook_tab_changed(self, _event: Any = None) -> None:
        try:
            selected = self.notebook.nametowidget(self.notebook.select())
        except Exception:
            return
        if selected is getattr(self, "tab_binhman", None):
            self._refresh_bm_overview()
        elif selected is getattr(self, "tab_goiman", None):
            self._refresh_gm_overview()

    # -----------------------------------------------------------------------
    # TAB 1: NỘI CHÍNH & NGHIÊN CỨU
    # -----------------------------------------------------------------------
    def _build_tab_internal(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG)
        nb.add(tab, text="🏛️ Nội Chính & Nghiên Cứu")
        tab.columnconfigure(0, weight=0, minsize=255)
        tab.columnconfigure(1, weight=1)
        tab.rowconfigure(0, weight=1)

        # Cột trái
        col_l = tk.Frame(tab, bg=BG)
        col_l.grid(row=0, column=0, sticky="nsew", padx=(4, 6), pady=4)

        f_ctrl = ttk.LabelFrame(col_l, text="⚙️ Điều khiển Nội Chính", style="Card.TLabelframe")
        f_ctrl.pack(fill="x", pady=(0, 6))
        self.btn_tgl_bld = ttk.Button(f_ctrl, text="▶️ Bắt đầu Xây dựng", style="Success.TButton", command=lambda: self._toggle_task("building"))
        self.btn_tgl_bld.pack(fill="x", padx=6, pady=(6, 3))
        self.btn_tgl_res = ttk.Button(f_ctrl, text="▶️ Bắt đầu Nghiên cứu", style="Success.TButton", command=lambda: self._toggle_task("research"))
        self.btn_tgl_res.pack(fill="x", padx=6, pady=3)
        c_row = tk.Frame(f_ctrl, bg=CARD)
        c_row.pack(fill="x", padx=6, pady=(3, 4))
        ttk.Button(c_row, text="☑ Chọn hết thành", style="Action.TButton", command=lambda: self._set_all_cities_enabled(True)).pack(side="left", fill="x", expand=True, padx=(0, 2))
        ttk.Button(c_row, text="☐ Bỏ hết", style="Action.TButton", command=lambda: self._set_all_cities_enabled(False)).pack(side="left", fill="x", expand=True, padx=(2, 0))

        self.var_wf_stipend = tk.BooleanVar(value=True)
        self.var_wf_online = tk.BooleanVar(value=True)
        wf_row = tk.Frame(f_ctrl, bg=CARD)
        wf_row.pack(fill="x", padx=6, pady=(2, 6))
        tk.Label(wf_row, text="🎁 Phúc lợi:", bg=CARD, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 6))
        ttk.Checkbutton(wf_row, text="Bổng lộc", variable=self.var_wf_stipend, command=self._schedule_auto_save).pack(side="left", padx=(0, 6))
        ttk.Checkbutton(wf_row, text="Quà Online", variable=self.var_wf_online, command=self._schedule_auto_save).pack(side="left")

        f_cities = ttk.LabelFrame(col_l, text="🏰 Danh sách Thành trì", style="Card.TLabelframe")
        f_cities.pack(fill="both", expand=True)
        self.bld_bases_tree = ttk.Treeview(
            f_cities,
            columns=("build", "nc"),
            show="tree headings",
            selectmode="browse",
        )
        self.bld_bases_tree.heading("#0", text="Thành")
        self.bld_bases_tree.heading("build", text="Xây")
        self.bld_bases_tree.heading("nc", text="NC")
        self.bld_bases_tree.column("#0", width=140)
        self.bld_bases_tree.column("build", width=42, anchor="center")
        self.bld_bases_tree.column("nc", width=42, anchor="center")
        self.bld_bases_tree.pack(fill="both", expand=True, padx=4, pady=4)
        self.bld_bases_tree.bind("<ButtonRelease-1>", self._on_bld_bases_click)

        # Cột phải (Xây dựng trên, Nghiên cứu dưới)
        col_r = tk.Frame(tab, bg=BG)
        col_r.grid(row=0, column=1, sticky="nsew", padx=(0, 4), pady=4)
        col_r.rowconfigure(0, weight=1)
        col_r.rowconfigure(1, weight=1)
        col_r.columnconfigure(0, weight=1)

        # 1. Xây dựng
        self.f_bld = ttk.LabelFrame(col_r, text="🏗️ Xây Dựng", style="Card.TLabelframe")
        self.f_bld.grid(row=0, column=0, sticky="nsew", pady=(0, 4))

        self.var_bld_even = tk.BooleanVar(value=False)
        self.var_bld_queue = tk.BooleanVar(value=True)
        self.var_bld_speedup = tk.BooleanVar(value=False)
        self.var_bld_civic = tk.BooleanVar(value=False)
        self.var_bld_anger = tk.IntVar(value=20)
        self.var_bld_interval = tk.IntVar(value=20)
        self.var_bld_target = tk.StringVar(value="10")

        b_opt = tk.Frame(self.f_bld, bg=CARD)
        b_opt.pack(fill="x", padx=6, pady=(4, 2))
        ttk.Checkbutton(b_opt, text="Nâng đồng đều", variable=self.var_bld_even, command=self._schedule_auto_save).pack(side="left", padx=3)
        ttk.Checkbutton(b_opt, text="Hàng đợi", variable=self.var_bld_queue, command=self._schedule_auto_save).pack(side="left", padx=3)
        ttk.Checkbutton(b_opt, text="Tăng tốc:", variable=self.var_bld_speedup, command=self._schedule_auto_save).pack(side="left", padx=(6, 1))
        self.cb_bld_speedup_mode = _LabeledCombobox(b_opt, SPEED_BUILD_MODES, initial_key="half", width=22, on_change=self._schedule_auto_save)
        self.cb_bld_speedup_mode.widget.pack(side="left", padx=2)
        ttk.Checkbutton(b_opt, text="An dân:", variable=self.var_bld_civic, command=self._schedule_auto_save).pack(side="left", padx=(6, 1))
        self.cb_bld_civic_id = _LabeledCombobox(b_opt, CIVIC_AID_LABELS, initial_key="alms", width=11, on_change=self._schedule_auto_save)
        self.cb_bld_civic_id.widget.pack(side="left", padx=2)
        tk.Label(b_opt, text="Nộ:", bg=CARD, fg=MUTED).pack(side="left", padx=(4, 1))
        ttk.Spinbox(b_opt, from_=1, to=100, textvariable=self.var_bld_anger, width=4, command=self._schedule_auto_save).pack(side="left")
        ttk.Button(b_opt, text="🔄 Tải công trình", style="Primary.TButton", command=lambda: self._sync_buildings_async(self._selected_bld_city_id)).pack(side="right", padx=2)

        b_bar = tk.Frame(self.f_bld, bg=CARD)
        b_bar.pack(fill="x", padx=6, pady=2)
        ttk.Button(b_bar, text="☑ Tất cả", style="Action.TButton", command=lambda: self._set_all_bld_checked(True)).pack(side="left", padx=2)
        ttk.Button(b_bar, text="☐ Bỏ chọn", style="Action.TButton", command=lambda: self._set_all_bld_checked(False)).pack(side="left", padx=2)
        tk.Label(b_bar, text="Cấp MT (1..35):", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 2))
        ttk.Entry(b_bar, textvariable=self.var_bld_target, width=5).pack(side="left", padx=2)
        ttk.Button(b_bar, text="✏️ Đặt cấp", style="Action.TButton", command=self._apply_bld_target_selected).pack(side="left", padx=2)
        ttk.Button(b_bar, text="🌟 Đặt tất cả", style="Action.TButton", command=self._apply_bld_target_all).pack(side="left", padx=2)
        ttk.Button(b_bar, text="↑", style="Action.TButton", width=3, command=lambda: self._move_bld_selected(-1)).pack(side="left", padx=2)
        ttk.Button(b_bar, text="↓", style="Action.TButton", width=3, command=lambda: self._move_bld_selected(1)).pack(side="left", padx=2)
        tk.Label(b_bar, text="Chu kỳ (s):", bg=CARD, fg=MUTED).pack(side="right", padx=(4, 2))
        ttk.Spinbox(b_bar, from_=3, to=3600, textvariable=self.var_bld_interval, width=5, command=self._schedule_auto_save).pack(side="right")

        b_wrap = tk.Frame(self.f_bld, bg=CARD)
        b_wrap.pack(fill="both", expand=True, padx=6, pady=(2, 6))
        self.bld_tree = ttk.Treeview(
            b_wrap,
            columns=("copy", "cur", "target", "run"),
            show="tree headings",
            selectmode="browse",
        )
        self.bld_tree.heading("#0", text="Công trình")
        self.bld_tree.heading("copy", text="Ô (#)")
        self.bld_tree.heading("cur", text="Cấp HT")
        self.bld_tree.heading("target", text="Cấp MT")
        self.bld_tree.heading("run", text="Chạy")
        self.bld_tree.column("#0", width=210)
        self.bld_tree.column("copy", width=65, anchor="center")
        self.bld_tree.column("cur", width=70, anchor="center")
        self.bld_tree.column("target", width=70, anchor="center")
        self.bld_tree.column("run", width=55, anchor="center")
        self.bld_tree.tag_configure("completed", background=CARD, foreground="#4ade80")
        self.bld_tree.tag_configure("upgrade", background="#173322", foreground="#e8eaf2")
        self.bld_tree.tag_configure("group", background="#1c2136", foreground="#93c5fd")
        bsb = ttk.Scrollbar(b_wrap, orient="vertical", command=self.bld_tree.yview)
        self.bld_tree.configure(yscrollcommand=bsb.set)
        bsb.pack(side="right", fill="y")
        self.bld_tree.pack(side="left", fill="both", expand=True)
        self.bld_tree.bind("<ButtonRelease-1>", self._on_bld_tree_click)

        # 2. Nghiên cứu (21 khoa kỹ)
        self.f_res = ttk.LabelFrame(col_r, text="🔬 Nghiên Cứu Khoa Kỹ (21 Khoa Kỹ)", style="Card.TLabelframe")
        self.f_res.grid(row=1, column=0, sticky="nsew", pady=(4, 0))

        self.var_res_even = tk.BooleanVar(value=False)
        self.var_res_queue = tk.BooleanVar(value=True)
        self.var_res_interval = tk.IntVar(value=25)
        self.var_res_target = tk.StringVar(value="10")

        r_opt = tk.Frame(self.f_res, bg=CARD)
        r_opt.pack(fill="x", padx=6, pady=(4, 2))
        ttk.Checkbutton(r_opt, text="Nghiên cứu đồng đều", variable=self.var_res_even, command=self._schedule_auto_save).pack(side="left", padx=3)
        ttk.Checkbutton(r_opt, text="Hàng đợi (tối đa 3)", variable=self.var_res_queue, command=self._schedule_auto_save).pack(side="left", padx=3)
        self.lbl_res_active = tk.Label(r_opt, text="", bg=CARD, fg=INFO, font=("Segoe UI", 9))
        self.lbl_res_active.pack(side="left", padx=10)
        ttk.Button(r_opt, text="🔄 Tải khoa kỹ", style="Primary.TButton", command=self._sync_techs_async).pack(side="right", padx=2)

        r_bar = tk.Frame(self.f_res, bg=CARD)
        r_bar.pack(fill="x", padx=6, pady=2)
        ttk.Button(r_bar, text="☑ Tất cả", style="Action.TButton", command=lambda: self._set_all_res_checked(True)).pack(side="left", padx=2)
        ttk.Button(r_bar, text="☐ Bỏ chọn", style="Action.TButton", command=lambda: self._set_all_res_checked(False)).pack(side="left", padx=2)
        tk.Label(r_bar, text="Cấp MT (1..35):", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 2))
        ttk.Entry(r_bar, textvariable=self.var_res_target, width=5).pack(side="left", padx=2)
        ttk.Button(r_bar, text="✏️ Đặt cấp", style="Action.TButton", command=self._apply_res_target_selected).pack(side="left", padx=2)
        ttk.Button(r_bar, text="🌟 Đặt tất cả", style="Action.TButton", command=self._apply_res_target_all).pack(side="left", padx=2)
        ttk.Button(r_bar, text="↑", style="Action.TButton", width=3, command=lambda: self._move_res_selected(-1)).pack(side="left", padx=2)
        ttk.Button(r_bar, text="↓", style="Action.TButton", width=3, command=lambda: self._move_res_selected(1)).pack(side="left", padx=2)
        tk.Label(r_bar, text="Chu kỳ (s):", bg=CARD, fg=MUTED).pack(side="right", padx=(4, 2))
        ttk.Spinbox(r_bar, from_=3, to=3600, textvariable=self.var_res_interval, width=5, command=self._schedule_auto_save).pack(side="right")

        r_wrap = tk.Frame(self.f_res, bg=CARD)
        r_wrap.pack(fill="both", expand=True, padx=6, pady=(2, 6))
        self.res_tree = ttk.Treeview(
            r_wrap,
            columns=("cur", "target", "run"),
            show="tree headings",
            selectmode="browse",
        )
        self.res_tree.heading("#0", text="Khoa kỹ")
        self.res_tree.heading("cur", text="Cấp HT")
        self.res_tree.heading("target", text="Cấp MT")
        self.res_tree.heading("run", text="Chạy")
        self.res_tree.column("#0", width=250)
        self.res_tree.column("cur", width=75, anchor="center")
        self.res_tree.column("target", width=75, anchor="center")
        self.res_tree.column("run", width=55, anchor="center")
        self.res_tree.tag_configure("completed", background=CARD, foreground="#4ade80")
        self.res_tree.tag_configure("upgrade", background="#173322", foreground="#e8eaf2")
        rsb = ttk.Scrollbar(r_wrap, orient="vertical", command=self.res_tree.yview)
        self.res_tree.configure(yscrollcommand=rsb.set)
        rsb.pack(side="right", fill="y")
        self.res_tree.pack(side="left", fill="both", expand=True)
        self.res_tree.bind("<ButtonRelease-1>", self._on_res_tree_click)

    # -----------------------------------------------------------------------
    # TAB 2: QUÂN GIỚI (CHẾ TẠO ĐA THÀNH)
    # -----------------------------------------------------------------------
    def _build_tab_craft(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG)
        nb.add(tab, text="⚒️ Quân Giới")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(3, weight=1)

        # 1. Điều khiển tác vụ & Dự trữ tài nguyên
        f_ctrl = ttk.LabelFrame(tab, text="⚒️ Điều khiển Tự động Chế tạo Quân giới", style="Card.TLabelframe")
        f_ctrl.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 4))

        self.var_craft_even = tk.BooleanVar(value=False)
        self.var_craft_keep_mon = tk.BooleanVar(value=False)
        self.var_craft_min_batch = tk.IntVar(value=10)
        self.var_craft_max_batch = tk.IntVar(value=0)
        self.var_craft_interval = tk.IntVar(value=20)
        self.var_craft_city_enabled = tk.BooleanVar(value=True)
        self.var_craft_target = tk.StringVar(value="0")
        self.var_craft_manual_qty = tk.StringVar(value="10")
        self._craft_reserve_vars: dict[str, tk.IntVar] = {
            "grain": tk.IntVar(value=0),
            "wood": tk.IntVar(value=0),
            "stone": tk.IntVar(value=0),
            "iron": tk.IntVar(value=0),
            "gold": tk.IntVar(value=0),
        }

        row1 = tk.Frame(f_ctrl, bg=CARD)
        row1.pack(fill="x", padx=6, pady=(4, 2))
        self.btn_tgl_craft = ttk.Button(
            row1,
            text="▶️ Bắt đầu Quân giới",
            style="Success.TButton",
            command=lambda: self._toggle_task("craft"),
        )
        self.btn_tgl_craft.pack(side="left", padx=(0, 8))
        ttk.Checkbutton(row1, text="Chế đều", variable=self.var_craft_even, command=self._schedule_auto_save).pack(side="left", padx=4)
        ttk.Checkbutton(row1, text="Duy trì tồn kho", variable=self.var_craft_keep_mon, command=self._schedule_auto_save).pack(side="left", padx=4)
        tk.Label(row1, text="Mẻ min:", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 2))
        ttk.Spinbox(row1, from_=1, to=100000, textvariable=self.var_craft_min_batch, width=6, command=self._schedule_auto_save).pack(side="left")
        tk.Label(row1, text="Mẻ max (0=max):", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 2))
        ttk.Spinbox(row1, from_=0, to=1000000, textvariable=self.var_craft_max_batch, width=7, command=self._schedule_auto_save).pack(side="left")
        tk.Label(row1, text="Chu kỳ (s):", bg=CARD, fg=MUTED).pack(side="right", padx=(4, 2))
        ttk.Spinbox(row1, from_=3, to=3600, textvariable=self.var_craft_interval, width=5, command=self._schedule_auto_save).pack(side="right")

        row_rsv = tk.Frame(f_ctrl, bg=CARD)
        row_rsv.pack(fill="x", padx=6, pady=(2, 5))
        tk.Label(row_rsv, text="🛡️ Dự trữ tối thiểu:", bg=CARD, fg=MUTED).pack(side="left", padx=(0, 6))
        for res_key, res_lbl in RESOURCE_LABELS.items():
            tk.Label(row_rsv, text=f"{res_lbl}:", bg=CARD, fg=FG).pack(side="left", padx=(6, 2))
            ttk.Spinbox(
                row_rsv,
                from_=0,
                to=1000000000,
                increment=1000,
                textvariable=self._craft_reserve_vars[res_key],
                width=9,
                command=self._schedule_auto_save,
            ).pack(side="left")

        # 2. Chọn thành trì & đồng bộ xưởng
        f_city = tk.Frame(tab, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        f_city.grid(row=1, column=0, sticky="ew", padx=6, pady=2)
        tk.Label(f_city, text="Thành trì:", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 4), pady=5)
        self.cb_craft_city = _LabeledCombobox(f_city, {"": "(Chưa có thành)"}, width=26, on_change=self._on_craft_city_changed)
        self.cb_craft_city.widget.pack(side="left", padx=2, pady=5)
        ttk.Checkbutton(
            f_city,
            text="Bật chế tạo ở thành này",
            variable=self.var_craft_city_enabled,
            command=self._on_craft_city_enabled_toggle,
        ).pack(side="left", padx=10)
        self.lbl_craft_res = tk.Label(f_city, text="", bg=CARD, fg=INFO, font=("Segoe UI", 9))
        self.lbl_craft_res.pack(side="left", padx=8)
        ttk.Button(
            f_city,
            text="🔄 Tải xưởng & kho",
            style="Primary.TButton",
            command=lambda: self._sync_craft_async(self._selected_craft_city_id),
        ).pack(side="right", padx=6, pady=4)

        # 3. Xưởng & Mẻ đang chế tạo
        f_ws = ttk.LabelFrame(tab, text="🔥 Xưởng & Mẻ đang chế tạo (Hủy không hoàn tài nguyên)", style="Card.TLabelframe")
        f_ws.grid(row=2, column=0, sticky="ew", padx=6, pady=4)
        ws_top = tk.Frame(f_ws, bg=CARD)
        ws_top.pack(fill="x", padx=6, pady=(4, 2))
        ttk.Button(ws_top, text="✖ Hủy chế tạo đã chọn", style="Danger.TButton", command=self._on_craft_cancel_selected).pack(side="right")
        tk.Label(ws_top, text="Chọn một dòng xưởng đang chế rồi bấm Hủy nếu cần dừng mẻ đó.", bg=CARD, fg=MUTED).pack(side="left")

        ws_wrap = tk.Frame(f_ws, bg=CARD)
        ws_wrap.pack(fill="x", padx=6, pady=(0, 6))
        self.craft_ws_tree = ttk.Treeview(
            ws_wrap,
            columns=("copy", "level", "cap", "speed", "status"),
            show="tree headings",
            selectmode="browse",
            height=5,
        )
        self.craft_ws_tree.heading("#0", text="Xưởng")
        self.craft_ws_tree.heading("copy", text="Ô (#)")
        self.craft_ws_tree.heading("level", text="Cấp")
        self.craft_ws_tree.heading("cap", text="Max/mẻ")
        self.craft_ws_tree.heading("speed", text="Tốc độ")
        self.craft_ws_tree.heading("status", text="Trạng thái / Mẻ đang chế")
        self.craft_ws_tree.column("#0", width=165)
        self.craft_ws_tree.column("copy", width=70, anchor="center")
        self.craft_ws_tree.column("level", width=60, anchor="center")
        self.craft_ws_tree.column("cap", width=80, anchor="center")
        self.craft_ws_tree.column("speed", width=70, anchor="center")
        self.craft_ws_tree.column("status", width=400)
        wsb = ttk.Scrollbar(ws_wrap, orient="vertical", command=self.craft_ws_tree.yview)
        self.craft_ws_tree.configure(yscrollcommand=wsb.set)
        wsb.pack(side="right", fill="y")
        self.craft_ws_tree.pack(side="left", fill="x", expand=True)

        # 4. Bảng Quy hoạch Quân giới (16 loại gom nhóm theo 3 xưởng)
        f_plan = ttk.LabelFrame(tab, text="📋 Quy hoạch Quân giới (16 loại · Mục tiêu 0 = chế liên tục)", style="Card.TLabelframe")
        f_plan.grid(row=3, column=0, sticky="nsew", padx=6, pady=(2, 6))

        p_bar = tk.Frame(f_plan, bg=CARD)
        p_bar.pack(fill="x", padx=6, pady=(4, 2))
        tk.Label(p_bar, text="Mục tiêu (0=liên tục):", bg=CARD, fg=MUTED).pack(side="left", padx=(2, 2))
        ttk.Entry(p_bar, textvariable=self.var_craft_target, width=8).pack(side="left", padx=2)
        ttk.Button(p_bar, text="✏️ Đặt mục tiêu", style="Action.TButton", command=self._apply_craft_target_selected).pack(side="left", padx=2)
        ttk.Button(p_bar, text="↑", style="Action.TButton", width=3, command=lambda: self._move_craft_selected(-1)).pack(side="left", padx=2)
        ttk.Button(p_bar, text="↓", style="Action.TButton", width=3, command=lambda: self._move_craft_selected(1)).pack(side="left", padx=2)
        ttk.Button(p_bar, text="⚒️ Chế ngay", style="Primary.TButton", command=self._on_craft_manual_selected).pack(side="right", padx=2)
        ttk.Entry(p_bar, textvariable=self.var_craft_manual_qty, width=8).pack(side="right", padx=2)
        tk.Label(p_bar, text="SL chế ngay:", bg=CARD, fg=MUTED).pack(side="right", padx=(6, 2))

        p_wrap = tk.Frame(f_plan, bg=CARD)
        p_wrap.pack(fill="both", expand=True, padx=6, pady=(2, 6))
        self.craft_tree = ttk.Treeview(
            p_wrap,
            columns=("unlock", "stock", "crafting", "target", "run"),
            show="tree headings",
            selectmode="browse",
        )
        self.craft_tree.heading("#0", text="Quân giới")
        self.craft_tree.heading("unlock", text="Mở khóa")
        self.craft_tree.heading("stock", text="Tồn kho")
        self.craft_tree.heading("crafting", text="Đang chế")
        self.craft_tree.heading("target", text="Mục tiêu")
        self.craft_tree.heading("run", text="Chạy")
        self.craft_tree.column("#0", width=260)
        self.craft_tree.column("unlock", width=160, anchor="center")
        self.craft_tree.column("stock", width=95, anchor="center")
        self.craft_tree.column("crafting", width=95, anchor="center")
        self.craft_tree.column("target", width=110, anchor="center")
        self.craft_tree.column("run", width=60, anchor="center")
        self.craft_tree.tag_configure("group", background="#1c2136", foreground="#93c5fd")
        self.craft_tree.tag_configure("done", background=CARD, foreground="#4ade80")
        self.craft_tree.tag_configure("locked", background=CARD, foreground=MUTED)
        csb = ttk.Scrollbar(p_wrap, orient="vertical", command=self.craft_tree.yview)
        self.craft_tree.configure(yscrollcommand=csb.set)
        csb.pack(side="right", fill="y")
        self.craft_tree.pack(side="left", fill="both", expand=True)
        self.craft_tree.bind("<ButtonRelease-1>", self._on_craft_tree_click)

    # -----------------------------------------------------------------------
    # TAB 3: THẢO PHẠT
    # -----------------------------------------------------------------------
    def _build_tab_thaophat(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG)
        nb.add(tab, text="⚔️ Thảo Phạt")

        f_cfg = ttk.LabelFrame(tab, text="⚔️ Cấu hình Thảo Phạt", style="Card.TLabelframe")
        f_cfg.pack(fill="x", padx=8, pady=(8, 6))

        self.var_tp_stage = tk.IntVar(value=1)
        self.var_tp_retreat = tk.StringVar()
        self.var_tp_max_runs = tk.IntVar(value=0)
        self.var_tp_min_morale = tk.IntVar(value=20)
        self.var_tp_train = tk.BooleanVar(value=False)
        self.var_tp_interval = tk.IntVar(value=10)
        self.var_tp_auto_refill = tk.BooleanVar(value=False)
        self.var_tp_allow_partial = tk.BooleanVar(value=False)
        self.var_tp_auto_balance = tk.BooleanVar(value=False)
        self.var_tp_auto_recruit = tk.BooleanVar(value=False)
        self.var_tp_rsv_pop = tk.IntVar(value=0)
        self.var_tp_rsv_gold = tk.IntVar(value=0)
        self.var_tp_shared_inf = tk.IntVar(value=0)
        self.var_tp_shared_cav = tk.IntVar(value=0)
        self.var_tp_shared_arc = tk.IntVar(value=0)

        grid = tk.Frame(f_cfg, bg=CARD)
        grid.pack(fill="x", padx=8, pady=6)
        tk.Label(grid, text="Thành trì:", bg=CARD, fg=MUTED).grid(row=0, column=0, sticky="w", pady=3)
        self.cb_tp_city = _LabeledCombobox(grid, {"": "Mặc định (Thành chính)"}, width=20, on_change=self._on_tp_city_changed)
        self.cb_tp_city.widget.grid(row=0, column=1, padx=4, sticky="w")

        tk.Label(grid, text="Chiến dịch:", bg=CARD, fg=MUTED).grid(row=0, column=2, sticky="w")
        self.cb_tp_camp = _LabeledCombobox(grid, CAMPAIGN_LABELS, initial_key="grass-bandits", width=18, on_change=self._schedule_auto_save)
        self.cb_tp_camp.widget.grid(row=0, column=3, padx=4, sticky="w")

        tk.Label(grid, text="Chế độ ải:", bg=CARD, fg=MUTED).grid(row=0, column=4, sticky="w")
        self.cb_tp_mode = _LabeledCombobox(grid, STAGE_MODES, initial_key="auto_next", width=20, on_change=self._schedule_auto_save)
        self.cb_tp_mode.widget.grid(row=0, column=5, padx=4, sticky="w")

        tk.Label(grid, text="Số ải:", bg=CARD, fg=MUTED).grid(row=1, column=0, sticky="w", pady=3)
        ttk.Spinbox(grid, from_=1, to=500, textvariable=self.var_tp_stage, width=8, command=self._schedule_auto_save).grid(row=1, column=1, padx=4, sticky="w")

        tk.Label(grid, text="Trận hình:", bg=CARD, fg=MUTED).grid(row=1, column=2, sticky="w")
        self.cb_tp_fmt = _LabeledCombobox(grid, FORMATIONS, initial_key="auto", width=18, on_change=self._schedule_auto_save)
        self.cb_tp_fmt.widget.grid(row=1, column=3, padx=4, sticky="w")

        tk.Label(grid, text="Lệnh chiến thuật:", bg=CARD, fg=MUTED).grid(row=1, column=4, sticky="w")
        self.cb_tp_tac = _LabeledCombobox(grid, TACTICS, initial_key="auto", width=20, on_change=self._schedule_auto_save)
        self.cb_tp_tac.widget.grid(row=1, column=5, padx=4, sticky="w")

        tk.Label(grid, text="Mưu kế Mưu sĩ:", bg=CARD, fg=MUTED).grid(row=2, column=0, sticky="w", pady=3)
        self.cb_tp_plan = _LabeledCombobox(grid, ADVISOR_PLAN_OPTIONS, initial_key="", width=20, on_change=self._schedule_auto_save)
        self.cb_tp_plan.widget.grid(row=2, column=1, padx=4, sticky="w")

        tk.Label(grid, text="Rút khi <= %:", bg=CARD, fg=MUTED).grid(row=2, column=2, sticky="w")
        ttk.Entry(grid, textvariable=self.var_tp_retreat, width=8).grid(row=2, column=3, padx=4, sticky="w")

        tk.Label(grid, text="Giới hạn lượt:", bg=CARD, fg=MUTED).grid(row=2, column=4, sticky="w")
        ttk.Spinbox(grid, from_=0, to=9999, textvariable=self.var_tp_max_runs, width=8, command=self._schedule_auto_save).grid(row=2, column=5, padx=4, sticky="w")

        act = tk.Frame(f_cfg, bg=CARD)
        act.pack(fill="x", padx=8, pady=(2, 6))
        tk.Label(act, text="Sĩ khí tối thiểu:", bg=CARD, fg=MUTED).pack(side="left")
        ttk.Spinbox(act, from_=20, to=100, textvariable=self.var_tp_min_morale, width=5, command=self._schedule_auto_save).pack(side="left", padx=(4, 10))
        ttk.Checkbutton(act, text="Tự luyện sĩ khí:", variable=self.var_tp_train, command=self._schedule_auto_save).pack(side="left")
        self.cb_tp_train_goal = _LabeledCombobox(act, TRAIN_MORALE_GOALS, initial_key="60", width=18, on_change=self._schedule_auto_save)
        self.cb_tp_train_goal.widget.pack(side="left", padx=6)
        tk.Label(act, text="Chu kỳ (s):", bg=CARD, fg=MUTED).pack(side="left", padx=(10, 2))
        ttk.Spinbox(act, from_=2, to=600, textvariable=self.var_tp_interval, width=6, command=self._schedule_auto_save).pack(side="left")

        self.btn_tgl_tp = ttk.Button(act, text="▶️ Bắt đầu Thảo phạt", style="Success.TButton", command=lambda: self._toggle_task("thaophat"))
        self.btn_tgl_tp.pack(side="right", padx=4)
        self.btn_tp_train_now = ttk.Button(act, text="🏋️ Luyện sĩ khí", style="Action.TButton", command=self._on_manual_train_morale)
        self.btn_tp_train_now.pack(side="right", padx=4)
        ttk.Button(act, text="🔄 Tải quân", style="Primary.TButton", command=self._on_tp_refresh).pack(side="right", padx=4)

        act2 = tk.Frame(f_cfg, bg=CARD)
        act2.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Checkbutton(act2, text="Tự bù quân", variable=self.var_tp_auto_refill, command=self._schedule_auto_save).pack(side="left")
        ttk.Checkbutton(act2, text="Cho phép xuất quân thiếu", variable=self.var_tp_allow_partial, command=self._schedule_auto_save).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(act2, text="Tự san đều quân", variable=self.var_tp_auto_balance, command=self._schedule_auto_save).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(act2, text="Tự chiêu binh", variable=self.var_tp_auto_recruit, command=self._schedule_auto_save).pack(side="left", padx=(8, 0))
        tk.Label(act2, text="Dự trữ Dân:", bg=CARD, fg=MUTED).pack(side="left", padx=(10, 2))
        ttk.Spinbox(act2, from_=0, to=9999999, textvariable=self.var_tp_rsv_pop, width=8, command=self._schedule_auto_save).pack(side="left")
        tk.Label(act2, text="Dự trữ Vàng:", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 2))
        ttk.Spinbox(act2, from_=0, to=999999999, textvariable=self.var_tp_rsv_gold, width=10, command=self._schedule_auto_save).pack(side="left")

        act3 = tk.Frame(f_cfg, bg=CARD)
        act3.pack(fill="x", padx=8, pady=(0, 6))
        tk.Label(act3, text="Chế độ định mức:", bg=CARD, fg=MUTED).pack(side="left")
        self.cb_tp_refill_mode = _LabeledCombobox(
            act3,
            REFILL_MODES,
            initial_key="per_squad",
            width=16,
            on_change=self._on_tp_shared_changed,
        )
        self.cb_tp_refill_mode.widget.pack(side="left", padx=(4, 10))
        for lbl_txt, var_obj in (
            ("Bộ:", self.var_tp_shared_inf),
            ("Kỵ:", self.var_tp_shared_cav),
            ("Cung:", self.var_tp_shared_arc),
        ):
            var_obj.trace_add("write", self._on_tp_shared_changed)
            tk.Label(act3, text=lbl_txt, bg=CARD, fg=MUTED).pack(side="left")
            sp_sh = ttk.Spinbox(act3, from_=0, to=9999999, textvariable=var_obj, width=8, command=self._on_tp_shared_changed)
            sp_sh.pack(side="left", padx=(2, 8))
            sp_sh.bind("<FocusOut>", lambda _e: self._schedule_auto_save())
        ttk.Button(act3, text="📋 Áp dụng biên chế chung", style="Primary.TButton", command=self._on_apply_shared_tp_targets).pack(side="left")

        f_armies = ttk.LabelFrame(tab, text="🛡️ Đội quân & Biên chế Quân đội", style="Card.TLabelframe")
        f_armies.pack(fill="x", padx=8, pady=4)
        mbar = tk.Frame(f_armies, bg=CARD)
        mbar.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Button(mbar, text="➕ Lập đội mới", style="Primary.TButton", command=lambda: self._open_save_army_dialog(None)).pack(side="left", padx=(0, 4))
        ttk.Button(mbar, text="✏️ Sửa", style="Action.TButton", command=self._on_edit_selected_army).pack(side="left", padx=2)
        ttk.Button(mbar, text="🛡️ Quân giới", style="Action.TButton", command=self._on_equip_selected_army).pack(side="left", padx=2)
        ttk.Button(mbar, text="⇄ Chuyển quân", style="Action.TButton", command=self._on_transfer_selected_army).pack(side="left", padx=2)
        ttk.Button(mbar, text="🗑️ Giải đội", style="Action.TButton", command=self._on_release_selected_army).pack(side="left", padx=2)
        ttk.Button(mbar, text="🪖 Chiêu binh", style="Action.TButton", command=self._open_recruit_dialog).pack(side="left", padx=(10, 2))
        ttk.Button(mbar, text="📌 Lấy làm Định mức", style="Action.TButton", command=self._on_snapshot_tp_targets).pack(side="left", padx=2)
        ttk.Button(mbar, text="⚖️ San đều Quân", style="Action.TButton", command=self._on_balance_tp_squads).pack(side="left", padx=2)
        ttk.Button(mbar, text="⬆️ Lên", style="Action.TButton", command=lambda: self._move_tp_selected_army(-1)).pack(side="left", padx=(10, 2))
        ttk.Button(mbar, text="⬇️ Xuống", style="Action.TButton", command=lambda: self._move_tp_selected_army(1)).pack(side="left", padx=2)
        self.lbl_tp_mil_info = tk.Label(mbar, text="", bg=CARD, fg=MUTED, font=("Segoe UI", 9))
        self.lbl_tp_mil_info.pack(side="right")

        self.army_tree = ttk.Treeview(
            f_armies,
            columns=("slot", "sel", "units", "target", "gear", "morale", "status"),
            show="tree headings",
            height=6,
        )
        self.army_tree.heading("#0", text="Võ tướng / Mưu sĩ")
        self.army_tree.heading("slot", text="#")
        self.army_tree.heading("sel", text="Chọn")
        self.army_tree.heading("units", text="Quân / Sức chứa")
        self.army_tree.heading("target", text="Định mức Biên chế")
        self.army_tree.heading("gear", text="Quân giới")
        self.army_tree.heading("morale", text="Sĩ khí")
        self.army_tree.heading("status", text="Trạng thái")
        self.army_tree.column("#0", width=200)
        self.army_tree.column("slot", width=42, anchor="center")
        self.army_tree.column("sel", width=46, anchor="center")
        self.army_tree.column("units", width=130, anchor="e")
        self.army_tree.column("target", width=165)
        self.army_tree.column("gear", width=190)
        self.army_tree.column("morale", width=56, anchor="center")
        self.army_tree.column("status", width=105)
        self.army_tree.pack(fill="x", padx=6, pady=(2, 6))
        self.army_tree.bind("<ButtonRelease-1>", self._on_army_tree_click)

        f_log = ttk.LabelFrame(tab, text="📜 Nhật ký Thảo Phạt", style="Card.TLabelframe")
        f_log.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        lbar = tk.Frame(f_log, bg=CARD)
        lbar.pack(fill="x", padx=6, pady=2)
        ttk.Button(lbar, text="🗑️ Xóa", style="Action.TButton", command=lambda: self._clear_logs("thaophat")).pack(side="right")
        self.txt_tp_logs = scrolledtext.ScrolledText(f_log, bg="#0a0c12", fg=FG, font=("Consolas", 9), state="disabled", height=8)
        self.txt_tp_logs.pack(fill="both", expand=True, padx=6, pady=(0, 6))

    # -----------------------------------------------------------------------
    # TAB: BÌNH MAN ĐA CĂN CỨ
    # -----------------------------------------------------------------------
    def _build_tab_binhman(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG)
        self.tab_binhman = tab
        nb.add(tab, text="🏹 Bình Man")

        self._bm_data: dict[str, Any] = {}
        self._bm_selected_base_id: str = ""
        self._bm_loading_base: bool = False
        self._bm_inspecting: bool = False
        self.var_bm_auto_claim = tk.BooleanVar(value=False)
        self.var_bm_interval = tk.IntVar(value=10)
        self.var_bm_radius = tk.IntVar(value=30)
        self.var_bm_max_runs = tk.IntVar(value=0)
        self.var_bm_reinforce = tk.BooleanVar(value=False)
        self.var_bm_skip_wounded = tk.BooleanVar(value=False)
        self.var_bm_min_morale = tk.IntVar(value=20)
        self.var_bm_auto_train = tk.BooleanVar(value=False)
        self.var_bm_auto_move = tk.BooleanVar(value=True)
        self.var_bm_approach = tk.IntVar(value=2)
        self.var_bm_army_thr = tk.IntVar(value=30)
        self.var_bm_auto_refill = tk.BooleanVar(value=False)
        self.var_bm_partial_refill = tk.BooleanVar(value=False)
        self.var_bm_auto_balance = tk.BooleanVar(value=False)
        self.var_bm_auto_recruit = tk.BooleanVar(value=False)
        self.var_bm_res_pop = tk.IntVar(value=0)
        self.var_bm_res_gold = tk.IntVar(value=0)
        self.var_bm_sh_inf = tk.IntVar(value=0)
        self.var_bm_sh_cav = tk.IntVar(value=0)
        self.var_bm_sh_arc = tk.IntVar(value=0)
        self._bm_tribe_vars: dict[str, tk.BooleanVar] = {tid: tk.BooleanVar(value=False) for tid in MAN_ORDER}
        self._bm_army_order: list[str] = []
        self._bm_armies_present_ids: list[str] = []
        for _v in (
            self.var_bm_radius,
            self.var_bm_max_runs,
            self.var_bm_reinforce,
            self.var_bm_skip_wounded,
            self.var_bm_min_morale,
            self.var_bm_auto_train,
            self.var_bm_auto_move,
            self.var_bm_approach,
            self.var_bm_army_thr,
            self.var_bm_auto_refill,
            self.var_bm_partial_refill,
            self.var_bm_auto_balance,
            self.var_bm_auto_recruit,
            self.var_bm_res_pop,
            self.var_bm_res_gold,
            self.var_bm_sh_inf,
            self.var_bm_sh_cav,
            self.var_bm_sh_arc,
            *self._bm_tribe_vars.values(),
        ):
            _v.trace_add("write", lambda *_a: self._on_bm_editor_changed())

        top = ttk.LabelFrame(tab, text="🏹 Điều khiển Bình Man Đa Căn Cứ", style="Card.TLabelframe")
        top.pack(fill="x", padx=8, pady=(8, 4))
        tr = tk.Frame(top, bg=CARD)
        tr.pack(fill="x", padx=8, pady=6)
        ttk.Checkbutton(tr, text="Tự đổi Phù hiệu khi đủ mốc", variable=self.var_bm_auto_claim, command=self._schedule_auto_save).pack(side="left", padx=4)
        tk.Label(tr, text="Chu kỳ (s):", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 2))
        ttk.Spinbox(tr, from_=2, to=600, textvariable=self.var_bm_interval, width=5, command=self._schedule_auto_save).pack(side="left")
        self.lbl_bm_festival = tk.Label(tr, text="", bg=CARD, fg=INFO, font=("Segoe UI", 9))
        self.lbl_bm_festival.pack(side="left", padx=(10, 4))
        self.btn_tgl_bm = ttk.Button(tr, text="▶️ Bắt đầu Bình Man", style="Success.TButton", command=lambda: self._toggle_task("binhman"))
        self.btn_tgl_bm.pack(side="right", padx=2)
        ttk.Button(tr, text="🏅 Đổi Phù hiệu", style="Action.TButton", command=self._on_bm_claim_emblems).pack(side="right", padx=4)
        ttk.Button(tr, text="🔍 Quét mục tiêu", style="Action.TButton", command=self._on_bm_scan).pack(side="right", padx=4)
        ttk.Button(tr, text="🔄 Đồng bộ Căn cứ", style="Primary.TButton", command=self._on_bm_sync).pack(side="right", padx=4)

        mid = tk.Frame(tab, bg=BG)
        mid.pack(fill="both", expand=True, padx=8, pady=4)
        mid.columnconfigure(0, weight=2)
        mid.columnconfigure(1, weight=3)
        mid.rowconfigure(0, weight=1)

        f_list = ttk.LabelFrame(mid, text="🗺️ Danh sách Căn cứ (nhấp đúp dòng để bật/tắt)", style="Card.TLabelframe")
        f_list.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.bm_bases_tree = ttk.Treeview(f_list, columns=("kind", "radius", "tribes"), show="tree headings", height=8)
        self.bm_bases_tree.heading("#0", text="Bật / Căn cứ")
        self.bm_bases_tree.heading("kind", text="Loại")
        self.bm_bases_tree.heading("radius", text="R")
        self.bm_bases_tree.heading("tribes", text="Mục tiêu")
        self.bm_bases_tree.column("#0", width=155)
        self.bm_bases_tree.column("kind", width=65, anchor="center")
        self.bm_bases_tree.column("radius", width=40, anchor="center")
        self.bm_bases_tree.column("tribes", width=130)
        self.bm_bases_tree.pack(fill="both", expand=True, padx=4, pady=4)
        self.bm_bases_tree.bind("<<TreeviewSelect>>", self._on_bm_base_selected)
        self.bm_bases_tree.bind("<Double-1>", self._on_bm_base_toggle)

        f_cfg = ttk.LabelFrame(mid, text="⚙️ Cấu hình Căn cứ đang chọn", style="Card.TLabelframe")
        f_cfg.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        r1 = tk.Frame(f_cfg, bg=CARD)
        r1.pack(fill="x", padx=6, pady=3)
        self.lbl_bm_cur = tk.Label(r1, text="Chưa chọn căn cứ", bg=CARD, fg=INFO, font=("Segoe UI", 9, "bold"))
        self.lbl_bm_cur.pack(side="left")
        ttk.Button(r1, text="💾 Lưu căn cứ", style="Primary.TButton", command=self._save_bm_current_base).pack(side="right")
        tk.Label(r1, text="Lượt max:", bg=CARD, fg=MUTED).pack(side="right", padx=(6, 2))
        ttk.Spinbox(r1, from_=0, to=9999, textvariable=self.var_bm_max_runs, width=5).pack(side="right")
        tk.Label(r1, text="R:", bg=CARD, fg=MUTED).pack(side="right", padx=(6, 2))
        ttk.Spinbox(r1, from_=1, to=512, textvariable=self.var_bm_radius, width=5).pack(side="right")

        r_tr = tk.Frame(f_cfg, bg=CARD)
        r_tr.pack(fill="x", padx=6, pady=2)
        for idx, tid in enumerate(MAN_ORDER):
            ttk.Checkbutton(
                r_tr,
                text=format_man_target_label(tid, include_troops=is_festival_man(tid)),
                variable=self._bm_tribe_vars[tid],
            ).grid(row=idx // 5, column=idx % 5, sticky="w", padx=4, pady=1)

        r2 = tk.Frame(f_cfg, bg=CARD)
        r2.pack(fill="x", padx=6, pady=2)
        ttk.Checkbutton(r2, text="Cho tiếp viện", variable=self.var_bm_reinforce).pack(side="left", padx=3)
        ttk.Checkbutton(r2, text="Bỏ qua trọng thương", variable=self.var_bm_skip_wounded).pack(side="left", padx=3)
        tk.Label(r2, text="SK tối thiểu:", bg=CARD, fg=MUTED).pack(side="left", padx=(6, 2))
        ttk.Spinbox(r2, from_=20, to=100, textvariable=self.var_bm_min_morale, width=4).pack(side="left")
        ttk.Checkbutton(r2, text="Tự luyện SK", variable=self.var_bm_auto_train).pack(side="left", padx=4)
        self.cb_bm_train_goal = _LabeledCombobox(r2, TRAIN_MORALE_GOALS, initial_key="60", width=11, on_change=self._on_bm_editor_changed)
        self.cb_bm_train_goal.widget.pack(side="left", padx=2)

        r_op = tk.Frame(f_cfg, bg=CARD)
        r_op.pack(fill="x", padx=6, pady=2)
        tk.Label(r_op, text="Thành quản quân:", bg=CARD, fg=MUTED).pack(side="left")
        self.cb_bm_from_city = _LabeledCombobox(r_op, {"": "--"}, initial_key="", width=16, on_change=self._on_bm_from_city_changed)
        self.cb_bm_from_city.widget.pack(side="left", padx=4)
        ttk.Checkbutton(r_op, text="Tự dời trại", variable=self.var_bm_auto_move).pack(side="left", padx=4)
        tk.Label(r_op, text="Cự ly:", bg=CARD, fg=MUTED).pack(side="left")
        ttk.Spinbox(r_op, from_=0, to=20, textvariable=self.var_bm_approach, width=3).pack(side="left", padx=2)
        tk.Label(r_op, text="Hồi Thành %:", bg=CARD, fg=MUTED).pack(side="left", padx=(4, 0))
        ttk.Spinbox(r_op, from_=0, to=95, textvariable=self.var_bm_army_thr, width=3).pack(side="left", padx=2)

        r_rf = tk.Frame(f_cfg, bg=CARD)
        r_rf.pack(fill="x", padx=6, pady=2)
        ttk.Checkbutton(r_rf, text="Tự bù quân", variable=self.var_bm_auto_refill).pack(side="left", padx=2)
        self.cb_bm_refill_mode = _LabeledCombobox(r_rf, REFILL_MODES, initial_key="per_squad", width=13, on_change=self._on_bm_editor_changed)
        self.cb_bm_refill_mode.widget.pack(side="left", padx=2)
        ttk.Checkbutton(r_rf, text="Xuất thiếu", variable=self.var_bm_partial_refill).pack(side="left", padx=2)
        ttk.Checkbutton(r_rf, text="San đều", variable=self.var_bm_auto_balance).pack(side="left", padx=2)
        ttk.Checkbutton(r_rf, text="Chiêu binh", variable=self.var_bm_auto_recruit).pack(side="left", padx=2)
        tk.Label(r_rf, text="DT Dân:", bg=CARD, fg=MUTED).pack(side="left", padx=(4, 1))
        ttk.Entry(r_rf, textvariable=self.var_bm_res_pop, width=6).pack(side="left")
        tk.Label(r_rf, text="DT Vàng:", bg=CARD, fg=MUTED).pack(side="left", padx=(4, 1))
        ttk.Entry(r_rf, textvariable=self.var_bm_res_gold, width=6).pack(side="left")

        r_sh = tk.Frame(f_cfg, bg=CARD)
        r_sh.pack(fill="x", padx=6, pady=1)
        tk.Label(r_sh, text="Biên chế chung (Bộ/Kỵ/Cung):", bg=CARD, fg=MUTED).pack(side="left")
        ttk.Entry(r_sh, textvariable=self.var_bm_sh_inf, width=7).pack(side="left", padx=2)
        ttk.Entry(r_sh, textvariable=self.var_bm_sh_cav, width=7).pack(side="left", padx=2)
        ttk.Entry(r_sh, textvariable=self.var_bm_sh_arc, width=7).pack(side="left", padx=2)

        self.bm_armies_frame = ttk.LabelFrame(f_cfg, text="Đội quân xuất kích", style="Card.TLabelframe")
        self.bm_armies_frame.pack(fill="both", expand=True, padx=6, pady=(2, 6))
        bm_abar = tk.Frame(self.bm_armies_frame, bg=CARD)
        bm_abar.pack(fill="x", padx=4, pady=(4, 2))
        ttk.Button(bm_abar, text="⬆️ Lên", style="Action.TButton", command=lambda: self._move_bm_selected_army(-1)).pack(side="left", padx=(0, 3))
        ttk.Button(bm_abar, text="⬇️ Xuống", style="Action.TButton", command=lambda: self._move_bm_selected_army(1)).pack(side="left", padx=2)
        tk.Label(bm_abar, text="Nhấp cột Chọn để tick; Lên/Xuống xếp Thứ tự Xuất quân", bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(side="left", padx=6)
        self.bm_armies_tree = ttk.Treeview(
            self.bm_armies_frame,
            columns=("slot", "sel", "officer", "units", "morale", "status"),
            show="headings",
            height=5,
        )
        self.bm_armies_tree.heading("slot", text="#")
        self.bm_armies_tree.heading("sel", text="Chọn")
        self.bm_armies_tree.heading("officer", text="Võ tướng")
        self.bm_armies_tree.heading("units", text="Quân")
        self.bm_armies_tree.heading("morale", text="SK")
        self.bm_armies_tree.heading("status", text="Trạng thái")
        self.bm_armies_tree.column("slot", width=38, anchor="center")
        self.bm_armies_tree.column("sel", width=44, anchor="center")
        self.bm_armies_tree.column("officer", width=130)
        self.bm_armies_tree.column("units", width=70, anchor="e")
        self.bm_armies_tree.column("morale", width=42, anchor="center")
        self.bm_armies_tree.column("status", width=105)
        self.bm_armies_tree.pack(fill="both", expand=True, padx=4, pady=(0, 2))
        self.lbl_bm_armies_empty = tk.Label(
            self.bm_armies_frame,
            text="Chưa có dữ liệu đội quân (bấm Đồng bộ Căn cứ).",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 8),
        )
        self.lbl_bm_armies_empty.pack(anchor="w", padx=6, pady=(0, 4))
        self.bm_armies_tree.bind("<ButtonRelease-1>", self._on_bm_army_tree_click)

        bot = tk.Frame(tab, bg=BG)
        bot.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        bot.columnconfigure(0, weight=1)
        bot.columnconfigure(1, weight=1)
        bot.rowconfigure(0, weight=1)

        f_scan = ttk.LabelFrame(bot, text="📍 Xem trước mục tiêu", style="Card.TLabelframe")
        f_scan.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.bm_scan_tree = ttk.Treeview(f_scan, columns=("coords", "dist", "march", "state"), show="tree headings", height=6)
        self.bm_scan_tree.heading("#0", text="Mục tiêu")
        self.bm_scan_tree.heading("coords", text="Tọa độ")
        self.bm_scan_tree.heading("dist", text="Cách")
        self.bm_scan_tree.heading("march", text="Hành quân")
        self.bm_scan_tree.heading("state", text="Trạng thái")
        self.bm_scan_tree.column("#0", width=130)
        self.bm_scan_tree.column("coords", width=85, anchor="center")
        self.bm_scan_tree.column("dist", width=60, anchor="e")
        self.bm_scan_tree.column("march", width=75, anchor="e")
        self.bm_scan_tree.column("state", width=90, anchor="center")
        self.bm_scan_tree.pack(fill="both", expand=True, padx=4, pady=4)

        f_log = ttk.LabelFrame(bot, text="📜 Nhật ký Bình Man", style="Card.TLabelframe")
        f_log.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        bl = tk.Frame(f_log, bg=CARD)
        bl.pack(fill="x", padx=6, pady=2)
        ttk.Button(bl, text="🗑️ Xóa", style="Action.TButton", command=lambda: self._clear_logs("binhman")).pack(side="right")
        self.txt_bm_logs = scrolledtext.ScrolledText(f_log, bg="#0a0c12", fg=FG, font=("Consolas", 9), state="disabled", height=6)
        self.txt_bm_logs.pack(fill="both", expand=True, padx=6, pady=(0, 6))

    def _render_bm_bases_tree(self) -> None:
        if not self.current_session:
            return
        self.bm_bases_tree.delete(*self.bm_bases_tree.get_children())
        bm = self.current_session.profile.binh_man
        for bid, cfg in bm.bases.items():
            mark = "☑" if cfg.enabled else "☐"
            kind_lbl = "Trại" if cfg.base_kind == "outpost" else "Thành"
            tribes = ", ".join(MAN_CATALOG[t]["title"] for t in cfg.man_types if t in MAN_CATALOG) or "—"
            self.bm_bases_tree.insert("", "end", iid=bid, text=f"{mark} {cfg.name or bid}", values=(kind_lbl, cfg.radius, tribes))
        if self._bm_selected_base_id and self.bm_bases_tree.exists(self._bm_selected_base_id):
            self.bm_bases_tree.selection_set(self._bm_selected_base_id)

    def _render_bm_armies_tree(self, owner_city_id: str, selected_ids: list[str]) -> None:
        self.bm_armies_tree.delete(*self.bm_armies_tree.get_children(""))
        armies = (self._bm_data.get("armies_by_city") or {}).get(owner_city_id) or []
        present_ids = [str(a.get("id") or "") for a in armies if isinstance(a, dict) and a.get("id")]
        self._bm_armies_present_ids = present_ids
        clean_order = dedupe_army_ids(selected_ids)
        self._bm_army_order = clean_order
        if not armies:
            self.lbl_bm_armies_empty.pack(anchor="w", padx=6, pady=(0, 4))
            return
        self.lbl_bm_armies_empty.pack_forget()
        active_order = filter_army_order_by_present(clean_order, present_ids)
        order_pos = {aid: i for i, aid in enumerate(active_order)}
        sel_set = set(clean_order)
        for a in sort_armies_by_order(armies, clean_order):
            aid = str(a.get("id") or "")
            if not aid:
                continue
            slot_txt = f"#{order_pos[aid] + 1}" if aid in order_pos else "—"
            mark = "☑" if aid in sel_set else "☐"
            status = _format_army_status_label(a)
            self.bm_armies_tree.insert(
                "",
                "end",
                iid=aid,
                values=(slot_txt, mark, str(a.get("officerTitle") or aid), f"{a.get('units', 0):,}", a.get("morale", 0), status),
            )

    def _apply_bm_army_order_change(self, new_order: list[str], focus_id: str) -> None:
        self._bm_army_order = new_order
        if self.current_session and self._bm_selected_base_id:
            cfg = self.current_session.profile.binh_man.bases.get(self._bm_selected_base_id)
            if cfg:
                owner_cid = cfg.from_city_id if cfg.base_kind == "outpost" else cfg.base_id
                self._render_bm_armies_tree(owner_cid, self._bm_army_order)
                if self.bm_armies_tree.exists(focus_id):
                    self.bm_armies_tree.selection_set(focus_id)
        self._on_bm_editor_changed()

    def _on_bm_army_tree_click(self, event) -> None:
        iid = self.bm_armies_tree.identify_row(event.y)
        col = self.bm_armies_tree.identify_column(event.x)
        if not iid or col != "#2":
            return
        active = filter_army_order_by_present(self._bm_army_order, self._bm_armies_present_ids)
        checked = iid not in active
        self._apply_bm_army_order_change(toggle_army_id_order(active, iid, checked), iid)

    def _move_bm_selected_army(self, delta: int) -> None:
        sel = self.bm_armies_tree.selection()
        if not sel:
            return
        aid = str(sel[0])
        active = filter_army_order_by_present(self._bm_army_order, self._bm_armies_present_ids)
        new_active = move_army_id_order(active, aid, delta)
        if new_active == active and new_active == self._bm_army_order:
            return
        self._apply_bm_army_order_change(new_active, aid)

    def _load_bm_base_editor(self, bid: str) -> None:
        if not self.current_session or bid not in self.current_session.profile.binh_man.bases:
            return
        cfg = self.current_session.profile.binh_man.bases[bid]
        self._bm_selected_base_id = bid
        self._bm_loading_base = True
        try:
            kind_txt = "Doanh trại" if cfg.base_kind == "outpost" else "Thành trì"
            self.lbl_bm_cur.config(text=f"{kind_txt}: {cfg.name or bid}")
            self.var_bm_radius.set(int(cfg.radius))
            self.var_bm_max_runs.set(int(cfg.max_runs))
            self.var_bm_reinforce.set(bool(cfg.allow_reinforce))
            self.var_bm_skip_wounded.set(bool(cfg.skip_wounded))
            self.var_bm_min_morale.set(int(cfg.min_morale))
            self.var_bm_auto_train.set(bool(cfg.auto_train_morale))
            self.cb_bm_train_goal.set_key(str(cfg.train_morale_goal))
            self.var_bm_auto_move.set(bool(cfg.auto_move_camp))
            self.var_bm_approach.set(int(cfg.approach_distance))
            self.var_bm_army_thr.set(int(cfg.army_threshold))
            self.var_bm_auto_refill.set(bool(cfg.auto_refill))
            self.cb_bm_refill_mode.set_key(cfg.refill_mode or "per_squad")
            self.var_bm_partial_refill.set(bool(cfg.allow_partial_refill))
            self.var_bm_auto_balance.set(bool(cfg.auto_balance))
            self.var_bm_auto_recruit.set(bool(cfg.auto_recruit))
            self.var_bm_res_pop.set(int(cfg.recruit_reserve_pop))
            self.var_bm_res_gold.set(int(cfg.recruit_reserve_gold))
            sh = cfg.shared_targets or {}
            self.var_bm_sh_inf.set(int(sh.get("infantry") or 0))
            self.var_bm_sh_cav.set(int(sh.get("cavalry") or 0))
            self.var_bm_sh_arc.set(int(sh.get("archery") or 0))
            for tid, var in self._bm_tribe_vars.items():
                var.set(tid in cfg.man_types)
            city_opts = {str(c["id"]): str(c["title"]) for c in (self._bm_data.get("cities") or []) if c.get("id")}
            owner_cid = cfg.from_city_id if cfg.base_kind == "outpost" else cfg.base_id
            if not owner_cid and city_opts:
                owner_cid = next(iter(city_opts))
            self.cb_bm_from_city.set_options(city_opts or {"": "--"}, selected_key=owner_cid)
            self._render_bm_armies_tree(owner_cid, cfg.army_ids)
        finally:
            self._bm_loading_base = False

    @staticmethod
    def _safe_int(var: tk.Variable, default: int) -> int:
        try:
            raw = var.get()
        except (tk.TclError, ValueError):
            return default
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            return default
        try:
            return int(float(str(raw).strip()))
        except (TypeError, ValueError):
            return default

    def _update_bm_base_tree_row(self, bid: str) -> None:
        if not self.current_session or not bid:
            return
        cfg = self.current_session.profile.binh_man.bases.get(bid)
        if not cfg or not self.bm_bases_tree.exists(bid):
            return
        mark = "☑" if cfg.enabled else "☐"
        kind_lbl = "Trại" if cfg.base_kind == "outpost" else "Thành"
        tribes = ", ".join(MAN_CATALOG[t]["title"] for t in cfg.man_types if t in MAN_CATALOG) or "—"
        self.bm_bases_tree.item(bid, text=f"{mark} {cfg.name or bid}", values=(kind_lbl, cfg.radius, tribes))

    def _apply_bm_editor_to_profile(self) -> bool:
        if (
            self._bm_loading_base
            or self._syncing_ui
            or not self.current_session
            or not self._bm_selected_base_id
        ):
            return False
        bid = self._bm_selected_base_id
        cfg = self.current_session.profile.binh_man.bases.get(bid)
        if not cfg:
            return False
        cfg.radius = max(1, min(WORLD_MAP_SIZE, self._safe_int(self.var_bm_radius, 30)))
        cfg.max_runs = max(0, self._safe_int(self.var_bm_max_runs, 0))
        cfg.allow_reinforce = bool(self.var_bm_reinforce.get())
        cfg.skip_wounded = bool(self.var_bm_skip_wounded.get())
        cfg.min_morale = max(MIN_COMBAT_MORALE, min(100, self._safe_int(self.var_bm_min_morale, MIN_COMBAT_MORALE)))
        cfg.auto_train_morale = bool(self.var_bm_auto_train.get())
        cfg.train_morale_goal = int(self.cb_bm_train_goal.get_key() or 60)
        cfg.auto_move_camp = bool(self.var_bm_auto_move.get())
        cfg.approach_distance = max(0, min(20, self._safe_int(self.var_bm_approach, 2)))
        cfg.army_threshold = max(0, min(95, self._safe_int(self.var_bm_army_thr, 30)))
        cfg.auto_refill = bool(self.var_bm_auto_refill.get())
        cfg.refill_mode = self.cb_bm_refill_mode.get_key() or "per_squad"
        cfg.shared_targets = {
            "infantry": max(0, self._safe_int(self.var_bm_sh_inf, 0)),
            "cavalry": max(0, self._safe_int(self.var_bm_sh_cav, 0)),
            "archery": max(0, self._safe_int(self.var_bm_sh_arc, 0)),
        }
        cfg.allow_partial_refill = bool(self.var_bm_partial_refill.get())
        cfg.auto_balance = bool(self.var_bm_auto_balance.get())
        cfg.auto_recruit = bool(self.var_bm_auto_recruit.get())
        cfg.recruit_reserve_pop = max(0, self._safe_int(self.var_bm_res_pop, 0))
        cfg.recruit_reserve_gold = max(0, self._safe_int(self.var_bm_res_gold, 0))
        if cfg.base_kind == "outpost":
            cfg.from_city_id = self.cb_bm_from_city.get_key().strip()
        cfg.man_types = [tid for tid, v in self._bm_tribe_vars.items() if v.get()]
        if self._bm_armies_present_ids:
            cfg.army_ids = filter_army_order_by_present(self._bm_army_order, self._bm_armies_present_ids)
        return True

    def _on_bm_editor_changed(self) -> None:
        if self._bm_loading_base or self._syncing_ui or not self.current_session:
            return
        if self._apply_bm_editor_to_profile():
            self._update_bm_base_tree_row(self._bm_selected_base_id)
            self._schedule_auto_save()

    def _save_bm_current_base(self) -> None:
        if not self.current_session or not self._bm_selected_base_id:
            return
        if not self._apply_bm_editor_to_profile():
            return
        self.current_session.save_profile()
        bid = self._bm_selected_base_id
        if self.bm_bases_tree.exists(bid):
            self._update_bm_base_tree_row(bid)
        else:
            self._render_bm_bases_tree()

    def _on_bm_base_selected(self, _evt: Any = None) -> None:
        sel = self.bm_bases_tree.selection()
        if not sel:
            return
        next_bid = str(sel[0])
        if (
            not self._bm_loading_base
            and self._bm_selected_base_id
            and self._bm_selected_base_id != next_bid
        ):
            self._save_bm_current_base()
        self._load_bm_base_editor(next_bid)

    def _on_bm_base_toggle(self, _evt: Any = None) -> None:
        if not self.current_session:
            return
        sel = self.bm_bases_tree.selection()
        if not sel:
            return
        bid = str(sel[0])
        cfg = self.current_session.profile.binh_man.bases.get(bid)
        if cfg:
            cfg.enabled = not cfg.enabled
            self.current_session.save_profile()
            self._render_bm_bases_tree()

    def _on_bm_from_city_changed(self) -> None:
        if self._bm_loading_base or self._syncing_ui:
            return
        self._bm_loading_base = True
        try:
            self._bm_army_order = []
            self._bm_armies_present_ids = []
            self._render_bm_armies_tree(self.cb_bm_from_city.get_key().strip(), [])
        finally:
            self._bm_loading_base = False
        if self.current_session and self._bm_selected_base_id:
            cfg = self.current_session.profile.binh_man.bases.get(self._bm_selected_base_id)
            if cfg and cfg.base_kind == "outpost":
                cfg.from_city_id = self.cb_bm_from_city.get_key().strip()
                cfg.army_ids = []
                self._schedule_auto_save()

    def _update_bm_festival_label(self, data: dict[str, Any]) -> None:
        fest = (data or {}).get("festival") or {}
        if not fest:
            self.lbl_bm_festival.config(text="")
            return
        if fest.get("active") and fest.get("counters"):
            cap = int(fest.get("cap") or 0)
            parts = []
            for c in fest["counters"].values():
                if not isinstance(c, dict):
                    continue
                held = int(c.get("held") or 0)
                held_txt = f" (giữ {held})" if held else ""
                parts.append(f"{c.get('title')} {c.get('left', 0)}/{cap}{held_txt}")
            self.lbl_bm_festival.config(text=f"Quân hội: {' · '.join(parts)}", fg=INFO)
        elif fest.get("phase") == "before":
            self.lbl_bm_festival.config(text="Quân hội: Chưa mở", fg=MUTED)
        elif fest.get("error"):
            self.lbl_bm_festival.config(text="Quân hội: Không tải được", fg=MUTED)
        else:
            self.lbl_bm_festival.config(text="Quân hội: Hết sự kiện", fg=MUTED)

    def _refresh_bm_overview(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in or self._bm_inspecting:
            return
        self._bm_inspecting = True
        target_key = sess.key

        def _work():
            return sess.inspect_binh_man()

        def _done(data, err):
            self._bm_inspecting = False
            if err or not self.current_session or self.current_session.key != target_key:
                return
            self._bm_data = data or {}
            self._update_bm_festival_label(self._bm_data)
            if self._bm_selected_base_id:
                cfg = self.current_session.profile.binh_man.bases.get(self._bm_selected_base_id)
                if cfg:
                    owner_cid = cfg.from_city_id if cfg.base_kind == "outpost" else cfg.base_id
                    selected_armies = list(self._bm_army_order) if self._bm_armies_present_ids else list(cfg.army_ids)
                    self._render_bm_armies_tree(owner_cid, selected_armies)

        self._run_bg(_work, _done)

    def _on_bm_sync(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        self._save_bm_current_base()
        def _work():
            return sess.sync_binh_man_bases()
        def _done(data, err):
            if err:
                messagebox.showerror("Đồng bộ Bình Man", str(err))
                return
            self._bm_data = data or {}
            self._update_bm_festival_label(self._bm_data)
            self._render_bm_bases_tree()
            if self._bm_selected_base_id:
                self._load_bm_base_editor(self._bm_selected_base_id)
            elif sess.profile.binh_man.bases:
                self._load_bm_base_editor(next(iter(sess.profile.binh_man.bases)))
        self._run_bg(_work, _done)

    def _on_bm_scan(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in or not self._bm_selected_base_id:
            return
        self._save_bm_current_base()
        bid = self._bm_selected_base_id
        def _work():
            return sess.scan_man_targets(bid)
        def _done(data, err):
            if err:
                messagebox.showerror("Quét Trại Man", str(err))
                return
            self.bm_scan_tree.delete(*self.bm_scan_tree.get_children())
            for s in (data or {}).get("sites") or []:
                st_lbl = "Đang đánh" if s.get("fighting") else "Trống"
                camp = str(s.get("camp") or "")
                lbl = format_man_target_label(camp) if camp in MAN_CATALOG else str(s.get("title") or camp)
                march_lbl = format_duration_s(s["march_seconds"]) if s.get("march_seconds") is not None else "—"
                self.bm_scan_tree.insert("", "end", text=lbl, values=(f"({s.get('x')}, {s.get('y')})", f"{s.get('distance')} ô", march_lbl, st_lbl))
        self._run_bg(_work, _done)

    def _on_bm_claim_emblems(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        def _work():
            return sess.manual_claim_man_emblems()
        def _done(data, err):
            if err:
                messagebox.showerror("Đổi Phù hiệu", str(err))
                return
            cnt = len((data or {}).get("claimed") or [])
            messagebox.showinfo("Đổi Phù hiệu", f"Đã đổi {cnt} mốc Phù hiệu Man tộc.")
        self._run_bg(_work, _done)

    # -----------------------------------------------------------------------
    # TAB: GỌI MAN ĐA CĂN CỨ
    # -----------------------------------------------------------------------
    def _build_tab_goiman(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG)
        self.tab_goiman = tab
        nb.add(tab, text="📣 Gọi Man")

        self._gm_data: dict[str, Any] = {}
        self._gm_selected_base_id: str = ""
        self._gm_loading_base: bool = False
        self._gm_inspecting: bool = False
        self.var_gm_auto_claim = tk.BooleanVar(value=False)
        self.var_gm_caller_enabled = tk.BooleanVar(value=False)
        self.var_gm_interval = tk.IntVar(value=10)
        self.var_gm_near_radius = tk.IntVar(value=DEFAULT_GOI_MAN_NEAR_RADIUS)
        self.var_gm_max_runs = tk.IntVar(value=0)
        self.var_gm_skip_wounded = tk.BooleanVar(value=False)
        self.var_gm_min_morale = tk.IntVar(value=20)
        self.var_gm_auto_train = tk.BooleanVar(value=False)
        self.var_gm_army_thr = tk.IntVar(value=30)
        self.var_gm_auto_balance = tk.BooleanVar(value=False)
        self.var_gm_auto_refill = tk.BooleanVar(value=False)
        self.var_gm_partial_refill = tk.BooleanVar(value=False)
        self.var_gm_auto_recruit = tk.BooleanVar(value=False)
        self.var_gm_res_pop = tk.IntVar(value=0)
        self.var_gm_res_gold = tk.IntVar(value=0)
        self.var_gm_sh_inf = tk.IntVar(value=0)
        self.var_gm_sh_cav = tk.IntVar(value=0)
        self.var_gm_sh_arc = tk.IntVar(value=0)
        self._gm_tribe_vars: dict[str, tk.BooleanVar] = {tid: tk.BooleanVar(value=False) for tid in MAN_ORDER}
        self._gm_army_order: list[str] = []
        self._gm_armies_present_ids: list[str] = []
        for _v in (
            self.var_gm_near_radius,
            self.var_gm_max_runs,
            self.var_gm_skip_wounded,
            self.var_gm_min_morale,
            self.var_gm_auto_train,
            self.var_gm_army_thr,
            self.var_gm_auto_balance,
            self.var_gm_auto_refill,
            self.var_gm_partial_refill,
            self.var_gm_auto_recruit,
            self.var_gm_res_pop,
            self.var_gm_res_gold,
            self.var_gm_sh_inf,
            self.var_gm_sh_cav,
            self.var_gm_sh_arc,
            *self._gm_tribe_vars.values(),
        ):
            _v.trace_add("write", lambda *_a: self._on_gm_editor_changed())

        top = ttk.LabelFrame(tab, text="📣 Điều khiển Gọi Man Đa Căn Cứ", style="Card.TLabelframe")
        top.pack(fill="x", padx=8, pady=(8, 4))
        tr = tk.Frame(top, bg=CARD)
        tr.pack(fill="x", padx=8, pady=(6, 2))
        ttk.Checkbutton(tr, text="Tự đổi Phù hiệu", variable=self.var_gm_auto_claim, command=self._schedule_auto_save).pack(side="left", padx=4)
        tk.Label(tr, text="Chu kỳ (s):", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 2))
        ttk.Spinbox(tr, from_=2, to=600, textvariable=self.var_gm_interval, width=5, command=self._schedule_auto_save).pack(side="left")
        self.lbl_gm_tokens = tk.Label(tr, text="", bg=CARD, fg=INFO, font=("Segoe UI", 9))
        self.lbl_gm_tokens.pack(side="left", padx=(10, 4))
        self.btn_tgl_gm = ttk.Button(tr, text="▶️ Bắt đầu Gọi Man", style="Success.TButton", command=lambda: self._toggle_task("goiman"))
        self.btn_tgl_gm.pack(side="right", padx=2)
        ttk.Button(tr, text="🔍 Quét thử", style="Action.TButton", command=self._on_gm_scan).pack(side="right", padx=4)
        ttk.Button(tr, text="🔄 Đồng bộ Căn cứ", style="Primary.TButton", command=self._on_gm_sync).pack(side="right", padx=4)

        tr2 = tk.Frame(top, bg=CARD)
        tr2.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Checkbutton(tr2, text="Dùng Tài khoản Gọi hộ", variable=self.var_gm_caller_enabled, command=self._on_gm_global_changed).pack(side="left", padx=4)
        self.cb_gm_caller = _LabeledCombobox(tr2, {"": "-- Chọn tài khoản gọi hộ --"}, initial_key="", width=28, on_change=self._on_gm_global_changed)
        self.cb_gm_caller.widget.pack(side="left", padx=4)
        self.lbl_gm_caller_status = tk.Label(tr2, text="Dừng cứng khi hết lệnh / hết phiên (không fallback)", bg=CARD, fg=MUTED, font=("Segoe UI", 8))
        self.lbl_gm_caller_status.pack(side="left", padx=6)

        mid = tk.Frame(tab, bg=BG)
        mid.pack(fill="both", expand=True, padx=8, pady=4)
        mid.columnconfigure(0, weight=2)
        mid.columnconfigure(1, weight=3)
        mid.rowconfigure(0, weight=1)

        f_list = ttk.LabelFrame(mid, text="🗺️ Danh sách Căn cứ (nhấp đúp dòng để bật/tắt)", style="Card.TLabelframe")
        f_list.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.gm_bases_tree = ttk.Treeview(f_list, columns=("kind", "near_radius", "tribes"), show="tree headings", height=8)
        self.gm_bases_tree.heading("#0", text="Bật / Căn cứ")
        self.gm_bases_tree.heading("kind", text="Loại")
        self.gm_bases_tree.heading("near_radius", text="R gần")
        self.gm_bases_tree.heading("tribes", text="Mục tiêu")
        self.gm_bases_tree.column("#0", width=155)
        self.gm_bases_tree.column("kind", width=65, anchor="center")
        self.gm_bases_tree.column("near_radius", width=48, anchor="center")
        self.gm_bases_tree.column("tribes", width=130)
        self.gm_bases_tree.pack(fill="both", expand=True, padx=4, pady=4)
        self.gm_bases_tree.bind("<<TreeviewSelect>>", self._on_gm_base_selected)
        self.gm_bases_tree.bind("<Double-1>", self._on_gm_base_toggle)

        f_cfg = ttk.LabelFrame(mid, text="⚙️ Cấu hình Căn cứ đang chọn (San đều → Bù lính → Luyện sĩ khí)", style="Card.TLabelframe")
        f_cfg.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        r1 = tk.Frame(f_cfg, bg=CARD)
        r1.pack(fill="x", padx=6, pady=3)
        self.lbl_gm_cur = tk.Label(r1, text="Chưa chọn căn cứ", bg=CARD, fg=INFO, font=("Segoe UI", 9, "bold"))
        self.lbl_gm_cur.pack(side="left")
        ttk.Button(r1, text="💾 Lưu căn cứ", style="Primary.TButton", command=self._save_gm_current_base).pack(side="right")
        tk.Label(r1, text="Lượt max:", bg=CARD, fg=MUTED).pack(side="right", padx=(6, 2))
        ttk.Spinbox(r1, from_=0, to=9999, textvariable=self.var_gm_max_runs, width=5).pack(side="right")
        tk.Label(r1, text="R gần:", bg=CARD, fg=MUTED).pack(side="right", padx=(6, 2))
        ttk.Spinbox(r1, from_=MIN_GOI_MAN_NEAR_RADIUS, to=MAX_GOI_MAN_NEAR_RADIUS, textvariable=self.var_gm_near_radius, width=4).pack(side="right")

        r_tr = tk.Frame(f_cfg, bg=CARD)
        r_tr.pack(fill="x", padx=6, pady=2)
        for idx, tid in enumerate(MAN_ORDER):
            ttk.Checkbutton(
                r_tr,
                text=format_man_target_label(tid, include_troops=is_festival_man(tid)),
                variable=self._gm_tribe_vars[tid],
            ).grid(row=idx // 5, column=idx % 5, sticky="w", padx=4, pady=1)

        r2 = tk.Frame(f_cfg, bg=CARD)
        r2.pack(fill="x", padx=6, pady=2)
        ttk.Checkbutton(r2, text="Bỏ qua trọng thương", variable=self.var_gm_skip_wounded).pack(side="left", padx=3)
        tk.Label(r2, text="SK tối thiểu:", bg=CARD, fg=MUTED).pack(side="left", padx=(6, 2))
        ttk.Spinbox(r2, from_=20, to=100, textvariable=self.var_gm_min_morale, width=4).pack(side="left")
        ttk.Checkbutton(r2, text="Tự luyện SK", variable=self.var_gm_auto_train).pack(side="left", padx=4)
        self.cb_gm_train_goal = _LabeledCombobox(r2, TRAIN_MORALE_GOALS, initial_key="60", width=11, on_change=self._on_gm_editor_changed)
        self.cb_gm_train_goal.widget.pack(side="left", padx=2)

        r_op = tk.Frame(f_cfg, bg=CARD)
        r_op.pack(fill="x", padx=6, pady=2)
        tk.Label(r_op, text="Thành quản quân (Trại):", bg=CARD, fg=MUTED).pack(side="left")
        self.cb_gm_from_city = _LabeledCombobox(r_op, {"": "--"}, initial_key="", width=16, on_change=self._on_gm_from_city_changed)
        self.cb_gm_from_city.widget.pack(side="left", padx=4)
        tk.Label(r_op, text="Hồi Thành %:", bg=CARD, fg=MUTED).pack(side="left", padx=(4, 0))
        ttk.Spinbox(r_op, from_=0, to=95, textvariable=self.var_gm_army_thr, width=3).pack(side="left", padx=2)

        r_rf = tk.Frame(f_cfg, bg=CARD)
        r_rf.pack(fill="x", padx=6, pady=2)
        ttk.Checkbutton(r_rf, text="1. San đều", variable=self.var_gm_auto_balance).pack(side="left", padx=2)
        ttk.Checkbutton(r_rf, text="2. Tự bù quân", variable=self.var_gm_auto_refill).pack(side="left", padx=2)
        self.cb_gm_refill_mode = _LabeledCombobox(r_rf, REFILL_MODES, initial_key="per_squad", width=13, on_change=self._on_gm_editor_changed)
        self.cb_gm_refill_mode.widget.pack(side="left", padx=2)
        ttk.Checkbutton(r_rf, text="Xuất thiếu", variable=self.var_gm_partial_refill).pack(side="left", padx=2)
        ttk.Checkbutton(r_rf, text="Chiêu binh", variable=self.var_gm_auto_recruit).pack(side="left", padx=2)
        tk.Label(r_rf, text="DT Dân:", bg=CARD, fg=MUTED).pack(side="left", padx=(4, 1))
        ttk.Entry(r_rf, textvariable=self.var_gm_res_pop, width=6).pack(side="left")
        tk.Label(r_rf, text="DT Vàng:", bg=CARD, fg=MUTED).pack(side="left", padx=(4, 1))
        ttk.Entry(r_rf, textvariable=self.var_gm_res_gold, width=6).pack(side="left")

        r_sh = tk.Frame(f_cfg, bg=CARD)
        r_sh.pack(fill="x", padx=6, pady=1)
        tk.Label(r_sh, text="Biên chế chung (Bộ/Kỵ/Cung):", bg=CARD, fg=MUTED).pack(side="left")
        ttk.Entry(r_sh, textvariable=self.var_gm_sh_inf, width=7).pack(side="left", padx=2)
        ttk.Entry(r_sh, textvariable=self.var_gm_sh_cav, width=7).pack(side="left", padx=2)
        ttk.Entry(r_sh, textvariable=self.var_gm_sh_arc, width=7).pack(side="left", padx=2)

        self.gm_armies_frame = ttk.LabelFrame(f_cfg, text="Đội quân xuất kích", style="Card.TLabelframe")
        self.gm_armies_frame.pack(fill="both", expand=True, padx=6, pady=(2, 6))
        gm_abar = tk.Frame(self.gm_armies_frame, bg=CARD)
        gm_abar.pack(fill="x", padx=4, pady=(4, 2))
        ttk.Button(gm_abar, text="⬆️ Lên", style="Action.TButton", command=lambda: self._move_gm_selected_army(-1)).pack(side="left", padx=(0, 3))
        ttk.Button(gm_abar, text="⬇️ Xuống", style="Action.TButton", command=lambda: self._move_gm_selected_army(1)).pack(side="left", padx=2)
        tk.Label(gm_abar, text="Nhấp cột Chọn để tick; Lên/Xuống xếp Thứ tự Xuất quân", bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(side="left", padx=6)
        self.gm_armies_tree = ttk.Treeview(
            self.gm_armies_frame,
            columns=("slot", "sel", "officer", "units", "morale", "status"),
            show="headings",
            height=5,
        )
        self.gm_armies_tree.heading("slot", text="#")
        self.gm_armies_tree.heading("sel", text="Chọn")
        self.gm_armies_tree.heading("officer", text="Võ tướng")
        self.gm_armies_tree.heading("units", text="Quân")
        self.gm_armies_tree.heading("morale", text="SK")
        self.gm_armies_tree.heading("status", text="Trạng thái")
        self.gm_armies_tree.column("slot", width=38, anchor="center")
        self.gm_armies_tree.column("sel", width=44, anchor="center")
        self.gm_armies_tree.column("officer", width=130)
        self.gm_armies_tree.column("units", width=70, anchor="e")
        self.gm_armies_tree.column("morale", width=42, anchor="center")
        self.gm_armies_tree.column("status", width=105)
        self.gm_armies_tree.pack(fill="both", expand=True, padx=4, pady=(0, 2))
        self.lbl_gm_armies_empty = tk.Label(
            self.gm_armies_frame,
            text="Chưa có dữ liệu đội quân (bấm Đồng bộ Căn cứ).",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 8),
        )
        self.lbl_gm_armies_empty.pack(anchor="w", padx=6, pady=(0, 4))
        self.gm_armies_tree.bind("<ButtonRelease-1>", self._on_gm_army_tree_click)

        bot = tk.Frame(tab, bg=BG)
        bot.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        bot.columnconfigure(0, weight=1)
        bot.columnconfigure(1, weight=1)
        bot.rowconfigure(0, weight=1)

        f_scan = ttk.LabelFrame(bot, text="📍 Bãi gần sẵn có & Nguồn toàn bản đồ", style="Card.TLabelframe")
        f_scan.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.lbl_gm_map_counts = tk.Label(f_scan, text="", bg=CARD, fg=INFO, font=("Segoe UI", 8), anchor="w")
        self.lbl_gm_map_counts.pack(fill="x", padx=6, pady=(3, 0))
        self.gm_scan_tree = ttk.Treeview(f_scan, columns=("coords", "dist", "march", "state"), show="tree headings", height=5)
        self.gm_scan_tree.heading("#0", text="Mục tiêu")
        self.gm_scan_tree.heading("coords", text="Tọa độ")
        self.gm_scan_tree.heading("dist", text="Cách")
        self.gm_scan_tree.heading("march", text="Hành quân")
        self.gm_scan_tree.heading("state", text="Trạng thái")
        self.gm_scan_tree.column("#0", width=130)
        self.gm_scan_tree.column("coords", width=85, anchor="center")
        self.gm_scan_tree.column("dist", width=60, anchor="e")
        self.gm_scan_tree.column("march", width=75, anchor="e")
        self.gm_scan_tree.column("state", width=90, anchor="center")
        self.gm_scan_tree.pack(fill="both", expand=True, padx=4, pady=4)

        f_log = ttk.LabelFrame(bot, text="📜 Nhật ký Gọi Man", style="Card.TLabelframe")
        f_log.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        bl = tk.Frame(f_log, bg=CARD)
        bl.pack(fill="x", padx=6, pady=2)
        ttk.Button(bl, text="🗑️ Xóa", style="Action.TButton", command=lambda: self._clear_logs("goiman")).pack(side="right")
        self.txt_gm_logs = scrolledtext.ScrolledText(f_log, bg="#0a0c12", fg=FG, font=("Consolas", 9), state="disabled", height=6)
        self.txt_gm_logs.pack(fill="both", expand=True, padx=6, pady=(0, 6))

    def _on_gm_global_changed(self) -> None:
        if self._gm_loading_base or self._syncing_ui or not self.current_session:
            return
        gm = self.current_session.profile.goi_man
        gm.caller_enabled = bool(self.var_gm_caller_enabled.get())
        gm.caller_account_key = self.cb_gm_caller.get_key().strip()
        self._schedule_auto_save()

    def _render_gm_bases_tree(self) -> None:
        if not self.current_session:
            return
        self.gm_bases_tree.delete(*self.gm_bases_tree.get_children())
        gm = self.current_session.profile.goi_man
        for bid, cfg in gm.bases.items():
            mark = "☑" if cfg.enabled else "☐"
            kind_lbl = "Trại" if cfg.base_kind == "outpost" else "Thành"
            tribes = ", ".join(MAN_CATALOG[t]["title"] for t in cfg.man_types if t in MAN_CATALOG) or "—"
            self.gm_bases_tree.insert("", "end", iid=bid, text=f"{mark} {cfg.name or bid}", values=(kind_lbl, cfg.near_radius, tribes))
        if self._gm_selected_base_id and self.gm_bases_tree.exists(self._gm_selected_base_id):
            self.gm_bases_tree.selection_set(self._gm_selected_base_id)

    def _render_gm_armies_tree(self, owner_city_id: str, selected_ids: list[str]) -> None:
        self.gm_armies_tree.delete(*self.gm_armies_tree.get_children(""))
        armies = (self._gm_data.get("armies_by_city") or {}).get(owner_city_id) or []
        present_ids = [str(a.get("id") or "") for a in armies if isinstance(a, dict) and a.get("id")]
        self._gm_armies_present_ids = present_ids
        clean_order = dedupe_army_ids(selected_ids)
        self._gm_army_order = clean_order
        if not armies:
            self.lbl_gm_armies_empty.pack(anchor="w", padx=6, pady=(0, 4))
            return
        self.lbl_gm_armies_empty.pack_forget()
        active_order = filter_army_order_by_present(clean_order, present_ids)
        order_pos = {aid: i for i, aid in enumerate(active_order)}
        sel_set = set(clean_order)
        for a in sort_armies_by_order(armies, clean_order):
            aid = str(a.get("id") or "")
            if not aid:
                continue
            slot_txt = f"#{order_pos[aid] + 1}" if aid in order_pos else "—"
            mark = "☑" if aid in sel_set else "☐"
            status = _format_army_status_label(a)
            self.gm_armies_tree.insert(
                "",
                "end",
                iid=aid,
                values=(slot_txt, mark, str(a.get("officerTitle") or aid), f"{a.get('units', 0):,}", a.get("morale", 0), status),
            )

    def _apply_gm_army_order_change(self, new_order: list[str], focus_id: str) -> None:
        self._gm_army_order = new_order
        if self.current_session and self._gm_selected_base_id:
            cfg = self.current_session.profile.goi_man.bases.get(self._gm_selected_base_id)
            if cfg:
                owner_cid = cfg.from_city_id if cfg.base_kind == "outpost" else cfg.base_id
                self._render_gm_armies_tree(owner_cid, self._gm_army_order)
                if self.gm_armies_tree.exists(focus_id):
                    self.gm_armies_tree.selection_set(focus_id)
        self._on_gm_editor_changed()

    def _on_gm_army_tree_click(self, event) -> None:
        iid = self.gm_armies_tree.identify_row(event.y)
        col = self.gm_armies_tree.identify_column(event.x)
        if not iid or col != "#2":
            return
        active = filter_army_order_by_present(self._gm_army_order, self._gm_armies_present_ids)
        checked = iid not in active
        self._apply_gm_army_order_change(toggle_army_id_order(active, iid, checked), iid)

    def _move_gm_selected_army(self, delta: int) -> None:
        sel = self.gm_armies_tree.selection()
        if not sel:
            return
        aid = str(sel[0])
        active = filter_army_order_by_present(self._gm_army_order, self._gm_armies_present_ids)
        new_active = move_army_id_order(active, aid, delta)
        if new_active == active and new_active == self._gm_army_order:
            return
        self._apply_gm_army_order_change(new_active, aid)

    def _load_gm_base_editor(self, bid: str) -> None:
        if not self.current_session or bid not in self.current_session.profile.goi_man.bases:
            return
        cfg = self.current_session.profile.goi_man.bases[bid]
        self._gm_selected_base_id = bid
        self._gm_loading_base = True
        try:
            kind_txt = "Doanh trại" if cfg.base_kind == "outpost" else "Thành trì"
            self.lbl_gm_cur.config(text=f"{kind_txt}: {cfg.name or bid}")
            self.var_gm_near_radius.set(int(cfg.near_radius))
            self.var_gm_max_runs.set(int(cfg.max_runs))
            self.var_gm_skip_wounded.set(bool(cfg.skip_wounded))
            self.var_gm_min_morale.set(int(cfg.min_morale))
            self.var_gm_auto_train.set(bool(cfg.auto_train_morale))
            self.cb_gm_train_goal.set_key(str(cfg.train_morale_goal))
            self.var_gm_army_thr.set(int(cfg.army_threshold))
            self.var_gm_auto_balance.set(bool(cfg.auto_balance))
            self.var_gm_auto_refill.set(bool(cfg.auto_refill))
            self.cb_gm_refill_mode.set_key(cfg.refill_mode or "per_squad")
            self.var_gm_partial_refill.set(bool(cfg.allow_partial_refill))
            self.var_gm_auto_recruit.set(bool(cfg.auto_recruit))
            self.var_gm_res_pop.set(int(cfg.recruit_reserve_pop))
            self.var_gm_res_gold.set(int(cfg.recruit_reserve_gold))
            sh = cfg.shared_targets or {}
            self.var_gm_sh_inf.set(int(sh.get("infantry") or 0))
            self.var_gm_sh_cav.set(int(sh.get("cavalry") or 0))
            self.var_gm_sh_arc.set(int(sh.get("archery") or 0))
            for tid, var in self._gm_tribe_vars.items():
                var.set(tid in cfg.man_types)
            city_opts = {str(c["id"]): str(c["title"]) for c in (self._gm_data.get("cities") or []) if c.get("id")}
            owner_cid = cfg.from_city_id if cfg.base_kind == "outpost" else cfg.base_id
            if not owner_cid and city_opts:
                owner_cid = next(iter(city_opts))
            self.cb_gm_from_city.set_options(city_opts or {"": "--"}, selected_key=owner_cid)
            self._render_gm_armies_tree(owner_cid, cfg.army_ids)
        finally:
            self._gm_loading_base = False

    def _update_gm_base_tree_row(self, bid: str) -> None:
        if not self.current_session or not bid:
            return
        cfg = self.current_session.profile.goi_man.bases.get(bid)
        if not cfg or not self.gm_bases_tree.exists(bid):
            return
        mark = "☑" if cfg.enabled else "☐"
        kind_lbl = "Trại" if cfg.base_kind == "outpost" else "Thành"
        tribes = ", ".join(MAN_CATALOG[t]["title"] for t in cfg.man_types if t in MAN_CATALOG) or "—"
        self.gm_bases_tree.item(bid, text=f"{mark} {cfg.name or bid}", values=(kind_lbl, cfg.near_radius, tribes))

    def _apply_gm_editor_to_profile(self) -> bool:
        if (
            self._gm_loading_base
            or self._syncing_ui
            or not self.current_session
            or not self._gm_selected_base_id
        ):
            return False
        bid = self._gm_selected_base_id
        cfg = self.current_session.profile.goi_man.bases.get(bid)
        if not cfg:
            return False
        cfg.near_radius = max(MIN_GOI_MAN_NEAR_RADIUS, min(MAX_GOI_MAN_NEAR_RADIUS, self._safe_int(self.var_gm_near_radius, DEFAULT_GOI_MAN_NEAR_RADIUS)))
        cfg.max_runs = max(0, self._safe_int(self.var_gm_max_runs, 0))
        cfg.skip_wounded = bool(self.var_gm_skip_wounded.get())
        cfg.min_morale = max(MIN_COMBAT_MORALE, min(100, self._safe_int(self.var_gm_min_morale, MIN_COMBAT_MORALE)))
        cfg.auto_train_morale = bool(self.var_gm_auto_train.get())
        cfg.train_morale_goal = int(self.cb_gm_train_goal.get_key() or 60)
        cfg.army_threshold = max(0, min(95, self._safe_int(self.var_gm_army_thr, 30)))
        cfg.auto_balance = bool(self.var_gm_auto_balance.get())
        cfg.auto_refill = bool(self.var_gm_auto_refill.get())
        cfg.refill_mode = self.cb_gm_refill_mode.get_key() or "per_squad"
        cfg.shared_targets = {
            "infantry": max(0, self._safe_int(self.var_gm_sh_inf, 0)),
            "cavalry": max(0, self._safe_int(self.var_gm_sh_cav, 0)),
            "archery": max(0, self._safe_int(self.var_gm_sh_arc, 0)),
        }
        cfg.allow_partial_refill = bool(self.var_gm_partial_refill.get())
        cfg.auto_recruit = bool(self.var_gm_auto_recruit.get())
        cfg.recruit_reserve_pop = max(0, self._safe_int(self.var_gm_res_pop, 0))
        cfg.recruit_reserve_gold = max(0, self._safe_int(self.var_gm_res_gold, 0))
        if cfg.base_kind == "outpost":
            cfg.from_city_id = self.cb_gm_from_city.get_key().strip()
        cfg.man_types = [tid for tid, v in self._gm_tribe_vars.items() if v.get()]
        if self._gm_armies_present_ids:
            cfg.army_ids = filter_army_order_by_present(self._gm_army_order, self._gm_armies_present_ids)
        return True

    def _on_gm_editor_changed(self) -> None:
        if self._gm_loading_base or self._syncing_ui or not self.current_session:
            return
        if self._apply_gm_editor_to_profile():
            self._update_gm_base_tree_row(self._gm_selected_base_id)
            self._schedule_auto_save()

    def _save_gm_current_base(self) -> None:
        if not self.current_session or not self._gm_selected_base_id:
            return
        if not self._apply_gm_editor_to_profile():
            return
        self.current_session.save_profile()
        bid = self._gm_selected_base_id
        if self.gm_bases_tree.exists(bid):
            self._update_gm_base_tree_row(bid)
        else:
            self._render_gm_bases_tree()

    def _on_gm_base_selected(self, _evt: Any = None) -> None:
        sel = self.gm_bases_tree.selection()
        if not sel:
            return
        next_bid = str(sel[0])
        if (
            not self._gm_loading_base
            and self._gm_selected_base_id
            and self._gm_selected_base_id != next_bid
        ):
            self._save_gm_current_base()
        self._load_gm_base_editor(next_bid)

    def _on_gm_base_toggle(self, _evt: Any = None) -> None:
        if not self.current_session:
            return
        sel = self.gm_bases_tree.selection()
        if not sel:
            return
        bid = str(sel[0])
        cfg = self.current_session.profile.goi_man.bases.get(bid)
        if cfg:
            cfg.enabled = not cfg.enabled
            self.current_session.save_profile()
            self._render_gm_bases_tree()

    def _on_gm_from_city_changed(self) -> None:
        if self._gm_loading_base or self._syncing_ui:
            return
        self._gm_loading_base = True
        try:
            self._gm_army_order = []
            self._gm_armies_present_ids = []
            self._render_gm_armies_tree(self.cb_gm_from_city.get_key().strip(), [])
        finally:
            self._gm_loading_base = False
        if self.current_session and self._gm_selected_base_id:
            cfg = self.current_session.profile.goi_man.bases.get(self._gm_selected_base_id)
            if cfg and cfg.base_kind == "outpost":
                cfg.from_city_id = self.cb_gm_from_city.get_key().strip()
                cfg.army_ids = []
                self._schedule_auto_save()

    def _update_gm_token_labels(self, data: dict[str, Any]) -> None:
        stock = (data or {}).get("token_stock") or {}
        parts = [f"{MAN_TOKENS[t]['short_label']}: {stock.get(t, 0)}" for t in MAN_TOKEN_ORDER]
        caller_stock = (data or {}).get("caller_token_stock")
        if isinstance(caller_stock, dict):
            c_parts = [f"{MAN_TOKENS[t]['short_label']}: {caller_stock.get(t, 0)}" for t in MAN_TOKEN_ORDER]
            self.lbl_gm_tokens.config(text=f"Lệnh [{' · '.join(parts)}] | Gọi hộ [{' · '.join(c_parts)}]", fg=INFO)
        else:
            self.lbl_gm_tokens.config(text=f"Lệnh: {' · '.join(parts)}", fg=INFO)
        c_status = (data or {}).get("caller_status")
        if c_status is not None:
            if c_status:
                self.lbl_gm_caller_status.config(text=str(c_status), fg=INFO)
            else:
                self.lbl_gm_caller_status.config(text="Dừng cứng khi hết lệnh / hết phiên (không fallback)", fg=MUTED)
        if "helper_candidates" in (data or {}):
            candidates = (data or {}).get("helper_candidates") or []
            opts = {"": "-- Chọn tài khoản gọi hộ --"}
            for c in candidates:
                st = "Đã đăng nhập" if c.get("logged_in") else ("Hết phiên" if c.get("session_expired") else "Chưa đăng nhập")
                opts[str(c["key"])] = f"{c['key']} ({st})"
            cur_key = self.current_session.profile.goi_man.caller_account_key if self.current_session else ""
            self.cb_gm_caller.set_options(opts, selected_key=cur_key)

    def _refresh_gm_overview(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in or self._gm_inspecting:
            return
        self._gm_inspecting = True
        target_key = sess.key

        def _work():
            return sess.inspect_goi_man()

        def _done(data, err):
            self._gm_inspecting = False
            if err or not self.current_session or self.current_session.key != target_key:
                return
            self._gm_data = data or {}
            self._update_gm_token_labels(self._gm_data)
            if self._gm_selected_base_id:
                cfg = self.current_session.profile.goi_man.bases.get(self._gm_selected_base_id)
                if cfg:
                    owner_cid = cfg.from_city_id if cfg.base_kind == "outpost" else cfg.base_id
                    selected_armies = list(self._gm_army_order) if self._gm_armies_present_ids else list(cfg.army_ids)
                    self._render_gm_armies_tree(owner_cid, selected_armies)

        self._run_bg(_work, _done)

    def _on_gm_sync(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        self._save_gm_current_base()
        def _work():
            return sess.sync_goi_man_bases()
        def _done(data, err):
            if err:
                messagebox.showerror("Đồng bộ Gọi Man", str(err))
                return
            self._gm_data = data or {}
            self._update_gm_token_labels(self._gm_data)
            self._render_gm_bases_tree()
            if self._gm_selected_base_id:
                self._load_gm_base_editor(self._gm_selected_base_id)
            elif sess.profile.goi_man.bases:
                self._load_gm_base_editor(next(iter(sess.profile.goi_man.bases)))
        self._run_bg(_work, _done)

    def _on_gm_scan(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in or not self._gm_selected_base_id:
            return
        self._save_gm_current_base()
        bid = self._gm_selected_base_id
        def _work():
            return sess.scan_goi_man_targets(bid)
        def _done(data, err):
            if err:
                messagebox.showerror("Quét Gọi Man", str(err))
                return
            payload = data or {}
            self._update_gm_token_labels(payload)
            counts = payload.get("map_counts") or {}
            c_txt = " · ".join(f"{format_man_target_label(k)}: {v} bãi" for k, v in counts.items())
            self.lbl_gm_map_counts.config(text=f"Nguồn toàn bản đồ: {c_txt}" if c_txt else "")
            self.gm_scan_tree.delete(*self.gm_scan_tree.get_children())
            for s in payload.get("sites") or []:
                st_lbl = "Đang đánh" if s.get("fighting") else "Trống"
                camp = str(s.get("camp") or "")
                lbl = format_man_target_label(camp) if camp in MAN_CATALOG else str(s.get("title") or camp)
                march_lbl = format_duration_s(s["march_seconds"]) if s.get("march_seconds") is not None else "—"
                self.gm_scan_tree.insert("", "end", text=lbl, values=(f"({s.get('x')}, {s.get('y')})", f"{s.get('distance')} ô", march_lbl, st_lbl))
            if payload.get("caller_error"):
                messagebox.showwarning("Tài khoản Gọi hộ", str(payload["caller_error"]))
        self._run_bg(_work, _done)

    # -----------------------------------------------------------------------
    # TAB 2B: GIÁM SÁT CHIẾN TRƯỜNG (LÕI CHIẾN THUẬT CHUNG)
    # -----------------------------------------------------------------------
    def _build_tab_battle(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG)
        nb.add(tab, text="🎯 Chiến Trường")

        f_cfg = ttk.LabelFrame(tab, text="🎯 Giám Sát Chiến Trường & Chiến Thuật Chung", style="Card.TLabelframe")
        f_cfg.pack(fill="x", padx=8, pady=(8, 4))

        self.var_bt_counter = tk.BooleanVar(value=True)
        self.var_bt_retreat = tk.StringVar()
        self.var_bt_cap_auto = tk.BooleanVar(value=False)
        self.var_bt_cap_coin = tk.IntVar(value=DEFAULT_CAPTURE_MIN_COIN)
        self.var_bt_cap_hp = tk.IntVar(value=DEFAULT_CAPTURE_MAX_HP_PCT)
        self.var_bt_cap_max = tk.IntVar(value=DEFAULT_CAPTURE_MAX_ATTEMPTS)
        self.var_bt_interval = tk.IntVar(value=3)

        r1 = tk.Frame(f_cfg, bg=CARD)
        r1.pack(fill="x", padx=8, pady=(6, 2))
        tk.Label(r1, text="Phân bổ mục tiêu:", bg=CARD, fg=MUTED).pack(side="left")
        self.cb_bt_target_mode = _LabeledCombobox(r1, TARGET_MODES, initial_key="spread", width=22, on_change=self._schedule_auto_save)
        self.cb_bt_target_mode.widget.pack(side="left", padx=4)
        ttk.Checkbutton(r1, text="Tự chỉnh đội hình khắc chế", variable=self.var_bt_counter, command=self._schedule_auto_save).pack(side="left", padx=6)
        tk.Label(r1, text="Trận mặc định:", bg=CARD, fg=MUTED).pack(side="left", padx=(4, 2))
        self.cb_bt_fmt = _LabeledCombobox(r1, FORMATIONS, initial_key="auto", width=13, on_change=self._schedule_auto_save)
        self.cb_bt_fmt.widget.pack(side="left", padx=2)
        tk.Label(r1, text="Lệnh:", bg=CARD, fg=MUTED).pack(side="left", padx=(6, 2))
        self.cb_bt_tac = _LabeledCombobox(r1, TACTICS, initial_key="auto", width=13, on_change=self._schedule_auto_save)
        self.cb_bt_tac.widget.pack(side="left", padx=2)
        self.btn_tgl_battle = ttk.Button(r1, text="▶️ Bắt đầu Giám sát", style="Success.TButton", command=lambda: self._toggle_task("battle"))
        self.btn_tgl_battle.pack(side="right", padx=2)
        ttk.Button(r1, text="🔄 Tải trận", style="Primary.TButton", command=self._refresh_battle_async).pack(side="right", padx=4)

        r2 = tk.Frame(f_cfg, bg=CARD)
        r2.pack(fill="x", padx=8, pady=2)
        tk.Label(r2, text="Mưu kế Mưu sĩ:", bg=CARD, fg=MUTED).pack(side="left")
        self.cb_bt_plan = _LabeledCombobox(r2, ADVISOR_PLAN_OPTIONS, initial_key="", width=14, on_change=self._schedule_auto_save)
        self.cb_bt_plan.widget.pack(side="left", padx=4)
        tk.Label(r2, text="Rút khi <= %:", bg=CARD, fg=MUTED).pack(side="left", padx=(6, 2))
        ttk.Entry(r2, textvariable=self.var_bt_retreat, width=6).pack(side="left", padx=2)
        tk.Label(r2, text="Chu kỳ (s):", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 2))
        ttk.Spinbox(r2, from_=2, to=120, textvariable=self.var_bt_interval, width=5, command=self._schedule_auto_save).pack(side="left")

        r2b = tk.Frame(f_cfg, bg=CARD)
        r2b.pack(fill="x", padx=8, pady=2)
        ttk.Checkbutton(r2b, text="Tự động Bắt sống Tướng Man (5 Coin/lượt)", variable=self.var_bt_cap_auto, command=self._schedule_auto_save).pack(side="left", padx=2)
        tk.Label(r2b, text="Sàn Coin:", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 2))
        ttk.Spinbox(r2b, from_=0, to=999999, textvariable=self.var_bt_cap_coin, width=7, command=self._schedule_auto_save).pack(side="left")
        tk.Label(r2b, text="Địch <= %:", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 2))
        ttk.Spinbox(r2b, from_=1, to=100, textvariable=self.var_bt_cap_hp, width=4, command=self._schedule_auto_save).pack(side="left")
        tk.Label(r2b, text="Max lượt/trận:", bg=CARD, fg=MUTED).pack(side="left", padx=(8, 2))
        ttk.Spinbox(r2b, from_=1, to=50, textvariable=self.var_bt_cap_max, width=4, command=self._schedule_auto_save).pack(side="left")

        r3 = tk.Frame(f_cfg, bg=CARD)
        r3.pack(fill="x", padx=8, pady=(2, 6))
        tk.Label(r3, text="Trận đang xem:", bg=CARD, fg=MUTED).pack(side="left")
        self.cb_bt_run = _LabeledCombobox(r3, {"": "Chưa có trận"}, initial_key="", width=28, on_change=self._on_bt_run_selected)
        self.cb_bt_run.widget.pack(side="left", padx=4)
        self.lbl_bt_status = tk.Label(r3, text="Chưa có trận", bg=CARD, fg=INFO, font=("Segoe UI", 9, "bold"))
        self.lbl_bt_status.pack(side="left", padx=8)
        manual_fmts = {k: v for k, v in FORMATIONS.items() if k != "auto"}
        ttk.Button(r3, text="🏳️ Rút quân", style="Danger.TButton", command=self._on_bt_retreat).pack(side="right", padx=2)
        ttk.Button(r3, text="🔄 Đổi trận ngay", style="Action.TButton", command=self._on_bt_manual_formation).pack(side="right", padx=4)
        self.cb_bt_manual_fmt = _LabeledCombobox(r3, manual_fmts, initial_key="truy", width=13)
        self.cb_bt_manual_fmt.widget.pack(side="right", padx=2)

        mid = tk.Frame(tab, bg=BG)
        mid.pack(fill="both", expand=True, padx=8, pady=4)
        mid.columnconfigure(0, weight=3)
        mid.columnconfigure(1, weight=2)
        mid.rowconfigure(0, weight=1)

        f_allies = ttk.LabelFrame(mid, text="🛡️ Phe Ta", style="Card.TLabelframe")
        f_allies.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.bt_allies_tree = ttk.Treeview(
            f_allies,
            columns=("troops", "morale", "fmt", "act", "target", "adv"),
            show="tree headings",
            height=7,
        )
        self.bt_allies_tree.heading("#0", text="Tướng")
        self.bt_allies_tree.heading("troops", text="Quân số")
        self.bt_allies_tree.heading("morale", text="Sĩ khí")
        self.bt_allies_tree.heading("fmt", text="Trận hình")
        self.bt_allies_tree.heading("act", text="Lệnh / Kế")
        self.bt_allies_tree.heading("target", text="Mục tiêu")
        self.bt_allies_tree.heading("adv", text="Ưu thế")
        self.bt_allies_tree.column("#0", width=110)
        self.bt_allies_tree.column("troops", width=70, anchor="e")
        self.bt_allies_tree.column("morale", width=50, anchor="center")
        self.bt_allies_tree.column("fmt", width=85, anchor="center")
        self.bt_allies_tree.column("act", width=95, anchor="center")
        self.bt_allies_tree.column("target", width=95)
        self.bt_allies_tree.column("adv", width=95, anchor="center")
        self.bt_allies_tree.pack(fill="both", expand=True, padx=4, pady=4)

        f_foes = ttk.LabelFrame(mid, text="🎯 Phe Địch", style="Card.TLabelframe")
        f_foes.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self.bt_foes_tree = ttk.Treeview(
            f_foes,
            columns=("troops", "morale", "fmt", "status"),
            show="tree headings",
            height=7,
        )
        self.bt_foes_tree.heading("#0", text="Địch")
        self.bt_foes_tree.heading("troops", text="Quân số")
        self.bt_foes_tree.heading("morale", text="Sĩ khí")
        self.bt_foes_tree.heading("fmt", text="Trận hình")
        self.bt_foes_tree.heading("status", text="Trạng thái")
        self.bt_foes_tree.column("#0", width=115)
        self.bt_foes_tree.column("troops", width=70, anchor="e")
        self.bt_foes_tree.column("morale", width=50, anchor="center")
        self.bt_foes_tree.column("fmt", width=85, anchor="center")
        self.bt_foes_tree.column("status", width=85, anchor="center")
        self.bt_foes_tree.pack(fill="both", expand=True, padx=4, pady=4)

        f_bt_log = ttk.LabelFrame(tab, text="📜 Nhật ký Chiến trường", style="Card.TLabelframe")
        f_bt_log.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        bl_bar = tk.Frame(f_bt_log, bg=CARD)
        bl_bar.pack(fill="x", padx=6, pady=2)
        ttk.Button(bl_bar, text="🗑️ Xóa", style="Action.TButton", command=lambda: self._clear_logs("battle")).pack(side="right")
        self.txt_bt_logs = scrolledtext.ScrolledText(f_bt_log, bg="#0a0c12", fg=FG, font=("Consolas", 9), state="disabled", height=7)
        self.txt_bt_logs.pack(fill="both", expand=True, padx=6, pady=(0, 6))

    # -----------------------------------------------------------------------
    # TAB: LÔI ĐÀI
    # -----------------------------------------------------------------------
    def _build_tab_arena(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG)
        nb.add(tab, text="🏟️ Lôi Đài")

        self._arena_data: Optional[dict] = None
        self.var_ar_auto_reg = tk.BooleanVar(value=True)
        self.var_ar_counter = tk.BooleanVar(value=True)
        self.var_ar_interval = tk.IntVar(value=15)
        self._ar_count_vars: dict[str, tk.IntVar] = {}
        self._ar_gear_cbs: dict[str, list[_LabeledCombobox]] = {}

        f_top = ttk.LabelFrame(tab, text="🏟️ Trạng thái & Điều khiển Lôi Đài", style="Card.TLabelframe")
        f_top.pack(fill="x", padx=8, pady=(8, 4))
        bar = tk.Frame(f_top, bg=CARD)
        bar.pack(fill="x", padx=8, pady=4)
        self.lbl_ar_status = tk.Label(bar, text='Bấm "Tải Lôi Đài" để cập nhật.', bg=CARD, fg=INFO, font=("Segoe UI", 9), anchor="w")
        self.lbl_ar_status.pack(side="left", fill="x", expand=True)
        self.btn_tgl_arena = ttk.Button(bar, text="▶️ Bắt đầu Lôi đài", style="Success.TButton", command=lambda: self._toggle_task("arena"))
        self.btn_tgl_arena.pack(side="right", padx=3)
        ttk.Button(bar, text="🚪 Rút ĐK", style="Danger.TButton", command=self._on_arena_withdraw).pack(side="right", padx=3)
        ttk.Button(bar, text="💾 Lưu biên chế", style="Action.TButton", command=self._on_arena_save).pack(side="right", padx=3)
        ttk.Button(bar, text="📝 Đăng ký", style="Action.TButton", command=self._on_arena_join).pack(side="right", padx=3)
        ttk.Button(bar, text="🔄 Tải Lôi Đài", style="Primary.TButton", command=self._refresh_arena_async).pack(side="right", padx=3)

        self.lbl_ar_live = tk.Label(f_top, text="", bg=CARD, fg=FG, font=("Consolas", 9), anchor="w")
        self.lbl_ar_live.pack(fill="x", padx=8, pady=(0, 4))

        f_off = ttk.LabelFrame(tab, text="👥 Tướng tham gia & Lịch tự động", style="Card.TLabelframe")
        f_off.pack(fill="x", padx=8, pady=4)
        g_off = tk.Frame(f_off, bg=CARD)
        g_off.pack(fill="x", padx=8, pady=4)
        tk.Label(g_off, text="Thành trì:", bg=CARD, fg=MUTED).grid(row=0, column=0, sticky="w", pady=2)
        self.cb_ar_city = _LabeledCombobox(g_off, {"": "Mặc định (Thành chính)"}, width=20, on_change=self._on_arena_city_change)
        self.cb_ar_city.widget.grid(row=0, column=1, padx=4, sticky="w")
        ttk.Checkbutton(g_off, text="Tự đăng ký & lưu biên chế", variable=self.var_ar_auto_reg, command=self._schedule_auto_save).grid(row=0, column=2, padx=8, sticky="w")
        tk.Label(g_off, text="Khung giờ:", bg=CARD, fg=MUTED).grid(row=0, column=3, sticky="w")
        self.cb_ar_session = _LabeledCombobox(g_off, ARENA_SESSIONS, initial_key="all", width=22, on_change=self._schedule_auto_save)
        self.cb_ar_session.widget.grid(row=0, column=4, padx=4, sticky="w")
        tk.Label(g_off, text="Chu kỳ (s):", bg=CARD, fg=MUTED).grid(row=0, column=5, sticky="w", padx=(6, 2))
        ttk.Spinbox(g_off, from_=2, to=300, textvariable=self.var_ar_interval, width=5, command=self._schedule_auto_save).grid(row=0, column=6, sticky="w")

        tk.Label(g_off, text="Võ tướng:", bg=CARD, fg=MUTED).grid(row=1, column=0, sticky="w", pady=3)
        self.cb_ar_warrior = _LabeledCombobox(g_off, {"": "-- Chọn Võ tướng --"}, width=28, on_change=self._schedule_auto_save)
        self.cb_ar_warrior.widget.grid(row=1, column=1, columnspan=2, padx=4, sticky="w")
        tk.Label(g_off, text="Quan văn:", bg=CARD, fg=MUTED).grid(row=1, column=3, sticky="w")
        self.cb_ar_scholar = _LabeledCombobox(g_off, {"": "-- Chọn Quan văn --"}, width=28, on_change=self._schedule_auto_save)
        self.cb_ar_scholar.widget.grid(row=1, column=4, columnspan=3, padx=4, sticky="w")

        f_lu = ttk.LabelFrame(tab, text="🛡️ Biên chế quân đội & Quân giới (tối đa 10.000 quân)", style="Card.TLabelframe")
        f_lu.pack(fill="x", padx=8, pady=4)
        lu_hdr = tk.Frame(f_lu, bg=CARD)
        lu_hdr.pack(fill="x", padx=8, pady=(4, 2))
        self.lbl_ar_total = tk.Label(lu_hdr, text="Tổng quân: 10,000 / 10,000", bg=CARD, fg="#4ade80", font=("Segoe UI", 9, "bold"))
        self.lbl_ar_total.pack(side="left")
        ttk.Button(lu_hdr, text="Xóa quân", style="Action.TButton", command=self._on_arena_clear_troops).pack(side="right")

        g_lu = tk.Frame(f_lu, bg=CARD)
        g_lu.pack(fill="x", padx=8, pady=(2, 6))
        for col, txt in enumerate(("Binh chủng", "Quân số", "", "Chính", "Phụ 1", "Phụ 2")):
            tk.Label(g_lu, text=txt, bg=CARD, fg=MUTED, font=("Segoe UI", 8, "bold")).grid(row=0, column=col, padx=3, sticky="w")

        all_gear_opts = {"": "Để trống", **{gid: g["label"] for gid, g in ARENA_GEARS.items()}}
        for r_idx, (kind, label) in enumerate(ARENA_TROOP_KINDS.items(), start=1):
            tk.Label(g_lu, text=label, bg=CARD, fg=FG).grid(row=r_idx, column=0, padx=3, pady=2, sticky="w")
            v = tk.IntVar(value=(ARENA_MAX_TROOPS if kind == "infantry" else 0))
            v.trace_add("write", lambda *_a: self._update_arena_total_label())
            self._ar_count_vars[kind] = v
            sp = ttk.Spinbox(g_lu, from_=0, to=ARENA_MAX_TROOPS, textvariable=v, width=9, command=self._schedule_auto_save)
            sp.grid(row=r_idx, column=1, padx=3, pady=2, sticky="w")
            sp.bind("<FocusOut>", lambda _e: self._schedule_auto_save())
            ttk.Button(g_lu, text="Tối đa", style="Action.TButton", width=7, command=lambda k=kind: self._on_arena_fill_kind(k)).grid(row=r_idx, column=2, padx=3)
            if kind == "siege":
                tk.Label(g_lu, text="Lõi Công thành xa (tự cấp)", bg=CARD, fg=MUTED).grid(row=r_idx, column=3, columnspan=3, padx=3, sticky="w")
            else:
                main_type = ARENA_MAIN_GEAR_TYPE[kind]
                main_opts = {"": "Để trống", **{gid: g["label"] for gid, g in ARENA_GEARS.items() if g["type"] == main_type}}
                cbs = []
                for slot_idx in range(3):
                    opts = main_opts if slot_idx == 0 else all_gear_opts
                    cb = _LabeledCombobox(g_lu, opts, initial_key="", width=20, on_change=self._schedule_auto_save)
                    cb.widget.grid(row=r_idx, column=3 + slot_idx, padx=3, pady=2, sticky="w")
                    cbs.append(cb)
                self._ar_gear_cbs[kind] = cbs

        f_tac = ttk.LabelFrame(tab, text="🎯 Chiến thuật Lôi Đài (tách riêng khỏi Thảo Phạt)", style="Card.TLabelframe")
        f_tac.pack(fill="x", padx=8, pady=4)
        g_tac = tk.Frame(f_tac, bg=CARD)
        g_tac.pack(fill="x", padx=8, pady=4)
        tk.Label(g_tac, text="Trận hình:", bg=CARD, fg=MUTED).grid(row=0, column=0, sticky="w")
        self.cb_ar_fmt = _LabeledCombobox(g_tac, ARENA_FORMATIONS, initial_key="truy", width=16, on_change=self._schedule_auto_save)
        self.cb_ar_fmt.widget.grid(row=0, column=1, padx=4, sticky="w")
        tk.Label(g_tac, text="Lệnh Võ tướng:", bg=CARD, fg=MUTED).grid(row=0, column=2, sticky="w")
        self.cb_ar_tactic = _LabeledCombobox(g_tac, ARENA_TACTICS, initial_key="assault", width=16, on_change=self._schedule_auto_save)
        self.cb_ar_tactic.widget.grid(row=0, column=3, padx=4, sticky="w")
        tk.Label(g_tac, text="Mưu kế mặc định:", bg=CARD, fg=MUTED).grid(row=0, column=4, sticky="w")
        self.cb_ar_def_plan = _LabeledCombobox(g_tac, ARENA_DEFAULT_PLAN_OPTIONS, initial_key="", width=16, on_change=self._schedule_auto_save)
        self.cb_ar_def_plan.widget.grid(row=0, column=5, padx=4, sticky="w")
        tk.Label(g_tac, text="Mưu kế trong trận:", bg=CARD, fg=MUTED).grid(row=1, column=0, sticky="w", pady=3)
        self.cb_ar_adv_plan = _LabeledCombobox(g_tac, ARENA_ADVISOR_PLANS, initial_key="auto", width=34, on_change=self._schedule_auto_save)
        self.cb_ar_adv_plan.widget.grid(row=1, column=1, columnspan=3, padx=4, sticky="w")
        ttk.Checkbutton(g_tac, text="Tự khắc chế trận hình đối thủ", variable=self.var_ar_counter, command=self._schedule_auto_save).grid(row=1, column=4, columnspan=2, padx=6, sticky="w")

        f_log = ttk.LabelFrame(tab, text="📜 Nhật ký Lôi Đài", style="Card.TLabelframe")
        f_log.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        lbar = tk.Frame(f_log, bg=CARD)
        lbar.pack(fill="x", padx=6, pady=2)
        ttk.Button(lbar, text="🗑️ Xóa", style="Action.TButton", command=lambda: self._clear_logs("arena")).pack(side="right")
        self.txt_arena_logs = scrolledtext.ScrolledText(f_log, bg="#0a0c12", fg=FG, font=("Consolas", 9), state="disabled", height=6)
        self.txt_arena_logs.pack(fill="both", expand=True, padx=6, pady=(0, 6))

    # -----------------------------------------------------------------------
    # TAB 3: TỔNG QUAN & QUÂN ĐỘI
    # -----------------------------------------------------------------------
    def _build_tab_overview(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG)
        nb.add(tab, text="🏰 Tổng Quan & Quân Đội")
        self._tab_overview = tab
        nb.hide(tab)

        f_res = ttk.LabelFrame(tab, text="💰 Tài nguyên & Dân sinh", style="Card.TLabelframe")
        f_res.pack(fill="x", padx=8, pady=(8, 6))
        self.lbl_ov_res = tk.Label(f_res, text="Chưa có dữ liệu.", bg=CARD, fg=FG, font=("Consolas", 10), anchor="w", justify="left")
        self.lbl_ov_res.pack(fill="x", padx=10, pady=8)

        mid = tk.Frame(tab, bg=BG)
        mid.pack(fill="both", expand=True, padx=8, pady=4)
        mid.columnconfigure(0, weight=1)
        mid.columnconfigure(1, weight=1)
        mid.rowconfigure(0, weight=1)

        f_c = ttk.LabelFrame(mid, text="🏰 Danh sách Thành trì", style="Card.TLabelframe")
        f_c.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.ov_cities_tree = ttk.Treeview(f_c, columns=("level", "role"), show="tree headings")
        self.ov_cities_tree.heading("#0", text="Tên thành")
        self.ov_cities_tree.heading("level", text="Cấp")
        self.ov_cities_tree.heading("role", text="Loại")
        self.ov_cities_tree.column("level", width=60, anchor="center")
        self.ov_cities_tree.column("role", width=110, anchor="center")
        self.ov_cities_tree.pack(fill="both", expand=True, padx=6, pady=6)

        f_camp = ttk.LabelFrame(mid, text="⚔️ Tiến độ Chiến dịch Thảo Phạt", style="Card.TLabelframe")
        f_camp.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self.ov_camps_tree = ttk.Treeview(f_camp, columns=("cleared", "unlocked"), show="tree headings")
        self.ov_camps_tree.heading("#0", text="Chiến dịch")
        self.ov_camps_tree.heading("cleared", text="Đã qua")
        self.ov_camps_tree.heading("unlocked", text="Trạng thái")
        self.ov_camps_tree.column("cleared", width=80, anchor="center")
        self.ov_camps_tree.column("unlocked", width=100, anchor="center")
        self.ov_camps_tree.pack(fill="both", expand=True, padx=6, pady=6)

        f_a = ttk.LabelFrame(tab, text="🛡️ Danh sách Đội quân", style="Card.TLabelframe")
        f_a.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        self.ov_armies_tree = ttk.Treeview(f_a, columns=("units", "morale", "status"), show="tree headings", height=7)
        self.ov_armies_tree.heading("#0", text="Tướng")
        self.ov_armies_tree.heading("units", text="Quân số")
        self.ov_armies_tree.heading("morale", text="Sĩ khí")
        self.ov_armies_tree.heading("status", text="Trạng thái")
        self.ov_armies_tree.column("units", width=100, anchor="e")
        self.ov_armies_tree.column("morale", width=80, anchor="center")
        self.ov_armies_tree.column("status", width=150)
        self.ov_armies_tree.pack(fill="both", expand=True, padx=6, pady=6)

    # -----------------------------------------------------------------------
    # TAB 4: NHẬT KÝ
    # -----------------------------------------------------------------------
    def _build_tab_logs(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG)
        nb.add(tab, text="📜 Nhật ký")
        bar = tk.Frame(tab, bg=BG)
        bar.pack(fill="x", padx=8, pady=(8, 4))
        tk.Label(bar, text="Kênh:", bg=BG, fg=MUTED).pack(side="left")
        self.cb_log_channel = _LabeledCombobox(bar, LOG_CHANNEL_LABELS, initial_key="", width=18, on_change=self._render_logs_now)
        self.cb_log_channel.widget.pack(side="left", padx=6)
        ttk.Button(bar, text="🗑️ Xóa", style="Action.TButton", command=lambda: self._clear_logs(self.cb_log_channel.get_key() or None)).pack(side="right")
        self.txt_logs = scrolledtext.ScrolledText(tab, bg="#0a0c12", fg=FG, font=("Consolas", 9), state="disabled")
        self.txt_logs.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    # -----------------------------------------------------------------------
    # SIDEBAR & VIEW SWITCHING
    # -----------------------------------------------------------------------
    def _refresh_sidebar(self) -> None:
        cur = "" if self._adding_new or not self.current_session else self.current_session.key
        self.acc_tree.delete(*self.acc_tree.get_children(""))
        for acc in self.manager.list_accounts():
            badge = "🟠 Hết" if acc.get("session_expired") else ("🟢 On" if acc["logged_in"] else "⚪ Chờ")
            self.acc_tree.insert("", "end", iid=acc["key"], text=acc["key"], values=(badge,))
        if cur and self.acc_tree.exists(cur):
            self.acc_tree.selection_set(cur)

    def _show_login_view(self) -> None:
        self.dashboard_view.pack_forget()
        self.profile_bar.pack_forget()
        self.btn_refresh.pack_forget()
        self.btn_renew_session.pack_forget()
        self.btn_relogin.pack_forget()
        self.btn_logout.pack_forget()
        self.login_view.pack(fill="both", expand=True)

        if self._adding_new or self.current_session is None:
            self.lbl_ws_title.config(text="Thêm tài khoản mới")
            self.lbl_ws_status.config(text="⚪ Chờ đăng nhập", fg=MUTED)
            self.lbl_login_title.config(text="➕ Thêm & Đăng Nhập Tài Khoản")
            self.var_cookie.set("")
            self.var_connect.set("")
            self.btn_delete_acc.config(state="disabled")
        else:
            e = self.current_session.entry
            self.lbl_ws_title.config(text=self.current_session.key)
            self.lbl_ws_status.config(text="⚪ Chưa đăng nhập", fg=MUTED)
            self.lbl_login_title.config(text=f"🔑 Đăng Nhập: {self.current_session.key}")
            self.var_user.set(e.username)
            self.var_server.set(e.server_id)
            self.var_proxy.set(e.proxy)
            self.var_cookie.set("")
            self.var_connect.set("")
            self.btn_delete_acc.config(state="normal")

    def _show_dashboard_view(self) -> None:
        if not self.current_session:
            return
        self.login_view.pack_forget()
        self.btn_logout.pack(side="right", padx=(4, 12), pady=6)
        self.btn_refresh.pack(side="right", padx=4, pady=6)
        self.btn_renew_session.pack(side="right", padx=4, pady=6)
        if self.current_session.session_expired:
            self.btn_relogin.pack(side="right", padx=4, pady=6)
        else:
            self.btn_relogin.pack_forget()
        self.profile_bar.pack(fill="x", before=self.content_holder)
        self.dashboard_view.pack(fill="both", expand=True)
        self.lbl_ws_title.config(text=self.current_session.key)
        self.lbl_profile_name.config(text=f"📁 Hồ sơ: {self.current_session.profile_store.path.name}")
        self._update_toggle_buttons()
        self._sync_profile_to_ui()

    def _load_initial_selection(self) -> None:
        last_key = self.manager.registry.last_account
        sess = self.manager.get_session(last_key) if last_key else None
        if not sess:
            self._adding_new = True
            self._show_login_view()
            return
        self.current_session = sess
        self._show_login_view()
        if self.manager.cookie_store.list_keys():
            if self.manager.cookie_store.load_cookie(sess.key):
                self.lbl_login_status.config(text="Đang khôi phục phiên đã lưu...")

            def _restore() -> None:
                results = self.manager.restore_saved_sessions()
                restored_cur = bool(results.get(sess.key))

                def _apply() -> None:
                    self._refresh_sidebar()
                    if self.current_session is not sess:
                        return
                    if restored_cur or sess.logged_in:
                        self.lbl_login_status.config(text="")
                        self._show_dashboard_view()
                        self._on_refresh_all()
                    elif self.manager.cookie_store.load_cookie(sess.key):
                        self.lbl_login_status.config(text="Phiên cũ đã hết hạn. Vui lòng đăng nhập lại.")

                try:
                    self.after(0, _apply)
                except tk.TclError:
                    pass

            threading.Thread(target=_restore, name="dthienha-gui-restore", daemon=True).start()

    def _on_add_account_click(self) -> None:
        if self._save_timer_id is not None:
            try:
                self.after_cancel(self._save_timer_id)
            except tk.TclError:
                pass
            self._flush_auto_save()
        self._adding_new = True
        self.var_user.set("")
        self.var_server.set("S1")
        self.var_proxy.set("")
        self.var_cookie.set("")
        self.var_connect.set("")
        self.lbl_login_status.config(text="")
        self._show_login_view()

    def _on_account_selected(self, _event=None) -> None:
        sel = self.acc_tree.selection()
        if not sel:
            return
        key = sel[0]
        if not self._adding_new and self.current_session and self.current_session.key == key:
            return
        sess = self.manager.get_session(key)
        if not sess:
            return
        if self._save_timer_id is not None:
            try:
                self.after_cancel(self._save_timer_id)
            except tk.TclError:
                pass
            self._flush_auto_save()
        self._adding_new = False
        self.current_session = sess
        self._current_state = None
        self._state_by_city.clear()
        self._selected_bld_city_id = ""
        self._selected_craft_city_id = ""
        self._craft_ws_commands.clear()
        if sess.logged_in:
            self._show_dashboard_view()
            if not sess.session_expired:
                self._on_refresh_all()
        else:
            self._show_login_view()

    # -----------------------------------------------------------------------
    # PROFILE SYNC & AUTO-SAVE
    # -----------------------------------------------------------------------
    def _schedule_auto_save(self, *_args) -> None:
        if self._syncing_ui or not self.current_session:
            return
        if self._save_timer_id is not None:
            try:
                self.after_cancel(self._save_timer_id)
            except tk.TclError:
                pass
        self._save_timer_id = self.after(350, self._flush_auto_save)

    def _flush_auto_save(self) -> None:
        self._save_timer_id = None
        if self.current_session and self.current_session.logged_in:
            self._save_ui_to_profile()

    def _save_profile_manual(self) -> None:
        if not self.current_session:
            return
        self._save_ui_to_profile()
        messagebox.showinfo("Lưu cấu hình", "Đã lưu hồ sơ cấu hình thành công.")

    def _export_profile_json(self) -> None:
        if not self.current_session:
            return
        self._save_ui_to_profile()
        path = filedialog.asksaveasfilename(
            title="Lưu hồ sơ JSON",
            defaultextension=".json",
            initialfile=self.current_session.profile_store.path.name,
            filetypes=[("JSON files", "*.json")],
        )
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(self.current_session.profile.to_dict(), fh, ensure_ascii=False, indent=2)

    def _import_profile_json(self) -> None:
        if not self.current_session:
            return
        path = filedialog.askopenfilename(title="Nạp hồ sơ JSON", filetypes=[("JSON files", "*.json")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            prof = Profile.from_dict(data, username=self.current_session.entry.username, server_id=self.current_session.entry.server_id)
            prof.research.plans = merge_research_plans(prof.research.plans)
            self.current_session.save_profile(prof)
            self._sync_profile_to_ui()
            messagebox.showinfo("Nạp cấu hình", "Đã nạp hồ sơ JSON thành công.")
        except Exception as exc:
            messagebox.showerror("Lỗi nạp JSON", str(exc))

    def _known_cities(self) -> list[dict]:
        live = (self._current_state or {}).get("cities") or []
        if live:
            return [
                {
                    "id": str(c.get("id") or ""),
                    "title": str(c.get("title") or c.get("id") or ""),
                    "level": int(c.get("level") or 1),
                    "main": bool(c.get("main")),
                }
                for c in live
                if c.get("id")
            ]
        cities: list[dict] = []
        if self.current_session:
            for cid, cfg in self.current_session.profile.building.cities.items():
                if cid == "main":
                    continue
                cities.append({"id": cid, "title": cfg.name or cid, "level": 0, "main": False})
        return cities

    def _sync_profile_to_ui(self) -> None:
        if not self.current_session:
            return
        self._syncing_ui = True
        try:
            prof = self.current_session.profile
            prof.research.plans = merge_research_plans(prof.research.plans)
            bp = prof.building
            cities = self._known_cities()
            if not self._selected_bld_city_id and cities:
                self._selected_bld_city_id = cities[0]["id"]

            self.var_bld_even.set(bp.even_upgrade)
            self.var_bld_queue.set(bp.use_queue)
            self.var_bld_speedup.set(bp.auto_speedup)
            self.cb_bld_speedup_mode.set_key(bp.speedup_mode)
            self.var_bld_civic.set(bp.auto_civic_aid)
            self.cb_bld_civic_id.set_key(bp.civic_aid_id)
            self.var_bld_anger.set(bp.civic_aid_anger_threshold)
            self.var_bld_interval.set(int(bp.interval_seconds))

            rp = prof.research
            self.var_res_even.set(rp.even_research)
            self.var_res_queue.set(rp.use_queue)
            self.var_res_interval.set(int(rp.interval_seconds))

            cp = prof.craft
            self.var_craft_even.set(cp.even_craft)
            self.var_craft_keep_mon.set(cp.keep_monitoring)
            self.var_craft_min_batch.set(cp.min_batch_size)
            self.var_craft_max_batch.set(cp.max_batch_size)
            self.var_craft_interval.set(int(cp.interval_seconds))
            for r_key, r_var in self._craft_reserve_vars.items():
                r_var.set(int(getattr(cp, f"reserve_{r_key}", 0)))
            craft_city_opts = {c["id"]: c["title"] for c in cities}
            for cid, ccfg in cp.cities.items():
                craft_city_opts.setdefault(cid, ccfg.name or cid)
            if not self._selected_craft_city_id and craft_city_opts:
                self._selected_craft_city_id = next(iter(craft_city_opts))
            if craft_city_opts:
                self.cb_craft_city.set_options(craft_city_opts, selected_key=self._selected_craft_city_id)
                cur_ccfg = cp.cities.get(self._selected_craft_city_id)
                self.var_craft_city_enabled.set(bool(cur_ccfg.enabled) if cur_ccfg else False)
            else:
                self.cb_craft_city.set_options({"": "(Chưa có thành)"}, selected_key="")
                self.var_craft_city_enabled.set(False)

            tp = prof.thao_phat
            city_opts = {"": "Mặc định (Thành chính)", **{c["id"]: c["title"] for c in cities}}
            self.cb_tp_city.set_options(city_opts, selected_key=tp.city_id)
            self.cb_tp_camp.set_key(tp.camp_id)
            self.cb_tp_mode.set_key(tp.stage_mode)
            self.var_tp_stage.set(tp.stage_level)
            self.cb_tp_fmt.set_key(tp.formation)
            self.cb_tp_tac.set_key(tp.tactic)
            self.cb_tp_plan.set_key(tp.use_advisor_plan)
            self.var_tp_retreat.set("" if tp.retreat_below is None else str(tp.retreat_below))
            self.var_tp_max_runs.set(tp.max_runs)
            self.var_tp_min_morale.set(tp.min_morale)
            self.var_tp_train.set(tp.auto_train_morale)
            self.cb_tp_train_goal.set_key(str(tp.train_morale_goal))
            self.var_tp_interval.set(int(tp.interval_seconds))
            self.var_tp_auto_refill.set(tp.auto_refill)
            self.var_tp_allow_partial.set(tp.allow_partial_refill)
            self.var_tp_auto_balance.set(tp.auto_balance)
            self.var_tp_auto_recruit.set(tp.auto_recruit)
            self.var_tp_rsv_pop.set(tp.recruit_reserve_pop)
            self.var_tp_rsv_gold.set(tp.recruit_reserve_gold)
            self.cb_tp_refill_mode.set_key(tp.refill_mode)
            self.var_tp_shared_inf.set(int((tp.shared_targets or {}).get("infantry") or 0))
            self.var_tp_shared_cav.set(int((tp.shared_targets or {}).get("cavalry") or 0))
            self.var_tp_shared_arc.set(int((tp.shared_targets or {}).get("archery") or 0))
            self._selected_army_order = dedupe_army_ids(tp.army_ids)

            wf = prof.welfare
            self.var_wf_stipend.set(bool(wf.auto_stipend))
            self.var_wf_online.set(bool(wf.auto_online_gift))

            bt = prof.battle
            self.cb_bt_target_mode.set_key(bt.target_mode)
            self.var_bt_counter.set(bt.auto_counter_formation)
            self.cb_bt_fmt.set_key(bt.formation)
            self.cb_bt_tac.set_key(bt.tactic)
            self.cb_bt_plan.set_key(bt.use_advisor_plan)
            self.var_bt_retreat.set("" if bt.retreat_below is None else str(bt.retreat_below))
            self.var_bt_cap_auto.set(bool(bt.auto_capture_elite))
            self.var_bt_cap_coin.set(int(bt.capture_min_coin))
            self.var_bt_cap_hp.set(int(bt.capture_max_hp_pct))
            self.var_bt_cap_max.set(int(bt.capture_max_attempts))
            self.var_bt_interval.set(int(bt.interval_seconds))

            bm = prof.binh_man
            self._bm_data = {}
            self._bm_selected_base_id = ""
            self._update_bm_festival_label({})
            self.bm_scan_tree.delete(*self.bm_scan_tree.get_children())
            self.var_bm_auto_claim.set(bool(bm.auto_claim_emblems))
            self.var_bm_interval.set(int(bm.interval_seconds))
            self._render_bm_bases_tree()
            if bm.bases:
                first_bid = next(iter(bm.bases))
                self._load_bm_base_editor(first_bid)
            else:
                self.lbl_bm_cur.config(text="Chưa chọn căn cứ")
                self._render_bm_armies_tree("", [])

            gm = prof.goi_man
            self._gm_data = {}
            self._gm_selected_base_id = ""
            self.lbl_gm_tokens.config(text="")
            self.lbl_gm_map_counts.config(text="")
            self.gm_scan_tree.delete(*self.gm_scan_tree.get_children())
            self.var_gm_auto_claim.set(bool(gm.auto_claim_emblems))
            self.var_gm_caller_enabled.set(bool(gm.caller_enabled))
            self.var_gm_interval.set(int(gm.interval_seconds))
            self._render_gm_bases_tree()
            if gm.bases:
                self._load_gm_base_editor(next(iter(gm.bases)))
            else:
                self.lbl_gm_cur.config(text="Chưa chọn căn cứ")
                self._render_gm_armies_tree("", [])

            ap = prof.arena
            self.cb_ar_city.set_options(city_opts, selected_key=ap.city_id)
            self.var_ar_auto_reg.set(ap.auto_register)
            self.cb_ar_session.set_key(ap.session_filter)
            self.var_ar_interval.set(int(ap.interval_seconds))
            self.cb_ar_fmt.set_key(ap.formation)
            self.cb_ar_tactic.set_key(ap.tactic)
            self.cb_ar_def_plan.set_key(ap.default_plan)
            self.cb_ar_adv_plan.set_key(ap.use_advisor_plan)
            self.var_ar_counter.set(ap.auto_counter_formation)
            g_map = {g.kind: g for g in ap.groups}
            for kind, var in self._ar_count_vars.items():
                grp = g_map.get(kind)
                var.set(grp.count if grp else 0)
            for kind, cbs in self._ar_gear_cbs.items():
                grp = g_map.get(kind)
                gears = grp.gear if grp else [None, None, None]
                for i, cb in enumerate(cbs):
                    cb.set_key(gears[i] or "")
            self._sync_arena_officer_combos()
            self._update_arena_total_label()

            sp = prof.session
            self.var_sess_auto_renew.set(sp.auto_renew)
            self.var_sess_auto_resume.set(sp.auto_resume_tasks)

            self._render_bases_tree()
            self._render_bld_tree()
            self._render_res_tree()
            self._render_craft_views()
            self._render_overview_and_armies()
        finally:
            self._syncing_ui = False

    def _save_ui_to_profile(self) -> None:
        if not self.current_session:
            return
        prof = self.current_session.profile
        bp = prof.building
        bp.even_upgrade = self.var_bld_even.get()
        bp.use_queue = self.var_bld_queue.get()
        bp.auto_speedup = self.var_bld_speedup.get()
        bp.speedup_mode = self.cb_bld_speedup_mode.get_key() or "half"
        bp.auto_civic_aid = self.var_bld_civic.get()
        bp.civic_aid_id = self.cb_bld_civic_id.get_key() or "alms"
        bp.civic_aid_anger_threshold = max(1, min(100, int(self.var_bld_anger.get() or 20)))
        bp.interval_seconds = max(3.0, float(self.var_bld_interval.get() or 20))

        rp = prof.research
        rp.even_research = self.var_res_even.get()
        rp.use_queue = self.var_res_queue.get()
        rp.interval_seconds = max(3.0, float(self.var_res_interval.get() or 25))

        cp = prof.craft
        cp.even_craft = self.var_craft_even.get()
        cp.keep_monitoring = self.var_craft_keep_mon.get()
        try:
            cp.min_batch_size = max(1, int(self.var_craft_min_batch.get() or 10))
        except (tk.TclError, ValueError):
            pass
        try:
            cp.max_batch_size = max(0, int(self.var_craft_max_batch.get() or 0))
        except (tk.TclError, ValueError):
            pass
        if 0 < cp.max_batch_size < cp.min_batch_size:
            cp.max_batch_size = cp.min_batch_size
            self.var_craft_max_batch.set(cp.max_batch_size)
        try:
            cp.interval_seconds = max(3.0, min(3600.0, float(self.var_craft_interval.get() or 20)))
        except (tk.TclError, ValueError):
            pass
        for r_key, r_var in self._craft_reserve_vars.items():
            try:
                val = max(0, int(r_var.get() or 0))
            except (tk.TclError, ValueError):
                val = 0
            setattr(cp, f"reserve_{r_key}", val)
        if self._selected_craft_city_id:
            ccfg = cp.cities.get(self._selected_craft_city_id)
            if ccfg is not None:
                ccfg.enabled = bool(self.var_craft_city_enabled.get())

        tp = prof.thao_phat
        tp.city_id = self.cb_tp_city.get_key().strip()
        tp.camp_id = self.cb_tp_camp.get_key() or "grass-bandits"
        tp.stage_mode = self.cb_tp_mode.get_key() or "auto_next"
        tp.stage_level = max(1, min(500, int(self.var_tp_stage.get() or 1)))
        tp.formation = self.cb_tp_fmt.get_key() or "auto"
        tp.tactic = self.cb_tp_tac.get_key() or "auto"
        tp.use_advisor_plan = self.cb_tp_plan.get_key()
        raw_ret = self.var_tp_retreat.get().strip()
        tp.retreat_below = None if not raw_ret else _clamp_level(raw_ret, 0, lo=0, hi=90)
        tp.max_runs = max(0, int(self.var_tp_max_runs.get() or 0))
        tp.min_morale = max(20, min(100, int(self.var_tp_min_morale.get() or 20)))
        tp.auto_train_morale = self.var_tp_train.get()
        tp.train_morale_goal = int(self.cb_tp_train_goal.get_key() or 0)
        tp.interval_seconds = max(2.0, float(self.var_tp_interval.get() or 10))
        tp.auto_refill = bool(self.var_tp_auto_refill.get())
        tp.allow_partial_refill = bool(self.var_tp_allow_partial.get())
        tp.auto_balance = bool(self.var_tp_auto_balance.get())
        tp.auto_recruit = bool(self.var_tp_auto_recruit.get())
        try:
            tp.recruit_reserve_pop = max(0, int(self.var_tp_rsv_pop.get() or 0))
        except (tk.TclError, ValueError):
            pass
        try:
            tp.recruit_reserve_gold = max(0, int(self.var_tp_rsv_gold.get() or 0))
        except (tk.TclError, ValueError):
            pass
        tp.refill_mode = self.cb_tp_refill_mode.get_key() or "per_squad"
        def _safe_int_var(v: tk.IntVar) -> int:
            try:
                return max(0, int(v.get() or 0))
            except (tk.TclError, ValueError):
                return 0
        tp.shared_targets = {
            "infantry": _safe_int_var(self.var_tp_shared_inf),
            "cavalry": _safe_int_var(self.var_tp_shared_cav),
            "archery": _safe_int_var(self.var_tp_shared_arc),
        }
        tp.army_ids = filter_army_order_by_present(self._selected_army_order, self._current_tp_present_ids())

        wf = prof.welfare
        wf.auto_stipend = bool(self.var_wf_stipend.get())
        wf.auto_online_gift = bool(self.var_wf_online.get())

        bt = prof.battle
        bt.target_mode = self.cb_bt_target_mode.get_key() or "spread"
        bt.auto_counter_formation = self.var_bt_counter.get()
        bt.formation = self.cb_bt_fmt.get_key() or "auto"
        bt.tactic = self.cb_bt_tac.get_key() or "auto"
        bt.use_advisor_plan = self.cb_bt_plan.get_key()
        raw_bt_ret = self.var_bt_retreat.get().strip()
        bt.retreat_below = None if not raw_bt_ret else _clamp_level(raw_bt_ret, 0, lo=0, hi=90)
        bt.auto_capture_elite = bool(self.var_bt_cap_auto.get())
        bt.capture_min_coin = max(0, self._safe_int(self.var_bt_cap_coin, DEFAULT_CAPTURE_MIN_COIN))
        bt.capture_max_hp_pct = max(1, min(100, self._safe_int(self.var_bt_cap_hp, DEFAULT_CAPTURE_MAX_HP_PCT)))
        bt.capture_max_attempts = max(1, min(50, self._safe_int(self.var_bt_cap_max, DEFAULT_CAPTURE_MAX_ATTEMPTS)))
        bt.interval_seconds = max(2.0, min(120.0, float(self.var_bt_interval.get() or 3)))

        bm = prof.binh_man
        bm.auto_claim_emblems = bool(self.var_bm_auto_claim.get())
        bm.interval_seconds = max(2.0, min(600.0, float(self.var_bm_interval.get() or 10)))
        if self._apply_bm_editor_to_profile():
            self._update_bm_base_tree_row(self._bm_selected_base_id)

        gm = prof.goi_man
        gm.auto_claim_emblems = bool(self.var_gm_auto_claim.get())
        gm.caller_enabled = bool(self.var_gm_caller_enabled.get())
        gm.caller_account_key = self.cb_gm_caller.get_key().strip()
        gm.interval_seconds = max(2.0, min(600.0, float(self._safe_int(self.var_gm_interval, 10))))
        if self._apply_gm_editor_to_profile():
            self._update_gm_base_tree_row(self._gm_selected_base_id)

        ap = prof.arena
        ap.city_id = self.cb_ar_city.get_key().strip()
        ap.auto_register = self.var_ar_auto_reg.get()
        ap.session_filter = self.cb_ar_session.get_key() or "all"
        ap.interval_seconds = max(2.0, min(300.0, float(self.var_ar_interval.get() or 15)))
        ap.warrior_id = self.cb_ar_warrior.get_key().strip()
        if ap.warrior_id:
            lbl = self.cb_ar_warrior.var.get()
            ap.warrior_name = lbl.split(" (")[0] if lbl else ap.warrior_name
        else:
            ap.warrior_name = ""
        ap.scholar_id = self.cb_ar_scholar.get_key().strip()
        if ap.scholar_id:
            lbl = self.cb_ar_scholar.var.get()
            ap.scholar_name = lbl.split(" (")[0] if lbl else ap.scholar_name
        else:
            ap.scholar_name = ""
        ap.formation = self.cb_ar_fmt.get_key() or "truy"
        ap.tactic = self.cb_ar_tactic.get_key() or "assault"
        ap.default_plan = self.cb_ar_def_plan.get_key() or ""
        ap.use_advisor_plan = self.cb_ar_adv_plan.get_key()
        ap.auto_counter_formation = self.var_ar_counter.get()
        from .profile import ArenaGroupConfig

        new_groups = []
        for kind in ARENA_TROOP_KINDS:
            try:
                cnt = max(0, min(ARENA_MAX_TROOPS, int(self._ar_count_vars[kind].get() or 0)))
            except (tk.TclError, ValueError):
                cnt = 0
            if kind == "siege":
                new_groups.append(ArenaGroupConfig(kind="siege", count=cnt))
            else:
                gears = [cb.get_key() or None for cb in self._ar_gear_cbs[kind]]
                new_groups.append(ArenaGroupConfig(kind=kind, count=cnt, gear=gears))
        ap.groups = new_groups
        prof.session.auto_renew = self.var_sess_auto_renew.get()
        prof.session.auto_resume_tasks = self.var_sess_auto_resume.get()
        self.current_session.save_profile(prof)

    # -----------------------------------------------------------------------
    # RENDER TREES (CITIES, BUILDINGS, TECHNOLOGIES, ARMIES, OVERVIEW)
    # -----------------------------------------------------------------------
    def _render_bases_tree(self) -> None:
        if not self.current_session:
            return
        self.bld_bases_tree.delete(*self.bld_bases_tree.get_children(""))
        bp = self.current_session.profile.building
        nc_cid = self.current_session.profile.research.city_id
        for c in self._known_cities():
            cid = c["id"]
            cfg = bp.cities.get(cid)
            bld_sym = "☑" if (cfg and cfg.enabled) else "☐"
            nc_sym = "★" if cid == nc_cid else "☐"
            lbl = f"{c['title']} (Lv.{c['level']})" if c.get("level") else c["title"]
            self.bld_bases_tree.insert("", "end", iid=cid, text=lbl, values=(bld_sym, nc_sym))
        if self._selected_bld_city_id and self.bld_bases_tree.exists(self._selected_bld_city_id):
            self.bld_bases_tree.selection_set(self._selected_bld_city_id)

    def _current_bld_cfg(self) -> Optional[BuildingCityConfig]:
        if not self.current_session or not self._selected_bld_city_id:
            return None
        return self.current_session.profile.building.cities.get(self._selected_bld_city_id)

    def _render_bld_tree(self) -> None:
        expanded = {iid for iid in self.bld_tree.get_children("") if self.bld_tree.item(iid, "open")}
        sel = self.bld_tree.selection()
        self.bld_tree.delete(*self.bld_tree.get_children(""))

        cfg = self._current_bld_cfg()
        title = cfg.name if (cfg and cfg.name) else (self._selected_bld_city_id or "Chưa chọn thành")
        self.f_bld.configure(text=f"🏗️ Xây Dựng ({title})")
        if not cfg:
            return
        st = self._state_by_city.get(self._selected_bld_city_id) or self._current_state or {}
        levels = st.get("building_levels") or {}

        for btype, items in group_building_plans_by_type(cfg.plans):
            lbl = BUILDING_LABELS.get(btype, btype)
            if len(items) == 1:
                p = items[0]
                cur = levels.get(f"{p.type}:{p.copy}")
                cur_txt = "-" if cur is None else str(cur)
                tag = "completed" if (cur is not None and cur >= p.target_level) else "upgrade"
                self.bld_tree.insert(
                    "",
                    "end",
                    iid=f"plan:{p.type}:{p.copy}",
                    text=lbl,
                    values=(f"#{p.copy}", cur_txt, p.target_level, "☑" if p.enabled else "☐"),
                    tags=(tag,),
                )
            else:
                gid = f"group:{btype}"
                all_en = all(x.enabled for x in items)
                any_en = any(x.enabled for x in items)
                sym = "☑" if all_en else ("▣" if any_en else "☐")
                lv_vals = [levels.get(f"{x.type}:{x.copy}") for x in items if levels.get(f"{x.type}:{x.copy}") is not None]
                cur_txt = f"{min(lv_vals)}-{max(lv_vals)}" if lv_vals else "-"
                max_tgt = max(x.target_level for x in items)
                self.bld_tree.insert(
                    "",
                    "end",
                    iid=gid,
                    text=f"{lbl} ({len(items)} ô)",
                    values=("Nhóm", cur_txt, max_tgt, sym),
                    open=(gid in expanded),
                    tags=("group",),
                )
                for p in items:
                    cur = levels.get(f"{p.type}:{p.copy}")
                    cur_txt = "-" if cur is None else str(cur)
                    tag = "completed" if (cur is not None and cur >= p.target_level) else "upgrade"
                    self.bld_tree.insert(
                        gid,
                        "end",
                        iid=f"plan:{p.type}:{p.copy}",
                        text=f"↳ {lbl}",
                        values=(f"#{p.copy}", cur_txt, p.target_level, "☑" if p.enabled else "☐"),
                        tags=(tag,),
                    )
        if sel and self.bld_tree.exists(sel[0]):
            self.bld_tree.selection_set(sel[0])

    def _render_res_tree(self) -> None:
        if not self.current_session:
            return
        sel = self.res_tree.selection()
        self.res_tree.delete(*self.res_tree.get_children(""))
        st = self._current_state or {}
        levels = st.get("tech_levels") or {}
        active = st.get("research_active") or []
        if active:
            txt = ", ".join(f"{TECH_LABELS.get(r.get('subject', ''), r.get('subject', ''))} Lv.{r.get('level', '?')}" for r in active)
            self.lbl_res_active.config(text=f"Đang NC: {txt}")
        else:
            self.lbl_res_active.config(text="")

        for p in self.current_session.profile.research.plans:
            cur = levels.get(p.subject)
            cur_txt = "-" if cur is None else str(cur)
            tag = "completed" if (cur is not None and cur >= p.target_level) else "upgrade"
            self.res_tree.insert(
                "",
                "end",
                iid=p.subject,
                text=TECH_LABELS.get(p.subject, p.subject),
                values=(cur_txt, p.target_level, "☑" if p.enabled else "☐"),
                tags=(tag,),
            )
        if sel and self.res_tree.exists(sel[0]):
            self.res_tree.selection_set(sel[0])

    def _current_tp_state(self) -> Optional[dict[str, Any]]:
        st = self._current_state
        tp_city_id = self.current_session.profile.thao_phat.city_id if self.current_session else ""
        tp_st = self._state_by_city.get(tp_city_id) if tp_city_id else st
        return tp_st if tp_st is not None else st

    def _current_tp_present_ids(self) -> list[str]:
        tp_st = self._current_tp_state() or {}
        return [str(a.get("id") or "") for a in (tp_st.get("armies") or []) if isinstance(a, dict) and a.get("id")]

    def _render_overview_and_armies(self) -> None:
        prev_sel = self.army_tree.selection()
        self.army_tree.delete(*self.army_tree.get_children(""))
        self.ov_cities_tree.delete(*self.ov_cities_tree.get_children(""))
        self.ov_camps_tree.delete(*self.ov_camps_tree.get_children(""))
        self.ov_armies_tree.delete(*self.ov_armies_tree.get_children(""))
        st = self._current_state
        if not st:
            self.lbl_ov_res.config(text="Chưa có dữ liệu trạng thái.")
            return
        r = st.get("resources") or {}
        c = st.get("city") or {}
        self.lbl_ov_res.config(
            text=(
                f"Thành: {c.get('title')} (Lv.{c.get('level')})  |  Dân nộ: {c.get('anger')}  |  Dân rảnh: {c.get('available_pop', 0):,}\n"
                f"Lương: {r.get('grain', 0):,}  |  Gỗ: {r.get('wood', 0):,}  |  Đá: {r.get('stone', 0):,}  |  "
                f"KL: {r.get('iron', 0):,}  |  Vàng: {r.get('gold', 0):,}  |  Coin: {st.get('coin', 0):,}"
            )
        )
        for ci in st.get("cities") or []:
            self.ov_cities_tree.insert("", "end", text=ci.get("title"), values=(ci.get("level"), "Thành chính" if ci.get("main") else "Thành phụ"))
        for cp in st.get("campaigns") or []:
            self.ov_camps_tree.insert("", "end", text=cp.get("title"), values=(cp.get("cleared"), "Đã mở" if cp.get("unlocked") else "Chưa mở"))
        tp_st = self._current_tp_state() or st
        mil = tp_st.get("military") or {}
        tp_armies = tp_st.get("armies") or []
        tp_prof = self.current_session.profile.thao_phat if self.current_session else None
        targets = tp_prof.squad_targets if tp_prof else {}
        refill_mode = tp_prof.refill_mode if tp_prof else "per_squad"
        shared_targets = tp_prof.shared_targets if tp_prof else {}
        if mil:
            res_parts = [f"{r['name']}: {r['count']:,}" for r in (mil.get("recruits") or [])]
            self.lbl_tp_mil_info.config(
                text=f"Đội: {len(tp_armies)}/{mil.get('army_limit', '?')} | Dự bị: {' · '.join(res_parts) or 'trống'}"
            )
        else:
            self.lbl_tp_mil_info.config(text="")
        short_map = {"infantry": "Bộ", "archery": "Cung", "cavalry": "Kỵ", "siege": "Xa"}
        present_tp_ids = [str(a.get("id") or "") for a in tp_armies if isinstance(a, dict) and a.get("id")]
        active_tp_order = filter_army_order_by_present(self._selected_army_order, present_tp_ids)
        tp_order_pos = {aid: i for i, aid in enumerate(active_tp_order)}
        sel_tp_set = set(dedupe_army_ids(self._selected_army_order))
        for a in sort_armies_by_order(tp_armies, self._selected_army_order):
            aid = str(a.get("id") or "")
            status = _format_army_status_label(a)
            adv = a.get("advisorTitle")
            title_txt = f"{a.get('officerTitle') or aid}" + (f" / {adv}" if adv else "")
            cap = int(a.get("capacity") or 0)
            load = int(a.get("load") or a.get("units") or 0)
            unit_txt = f"{a.get('units', 0):,} ({load:,}/{cap:,})" if cap > 0 else f"{a.get('units', 0):,}"
            if refill_mode == "shared" and aid in sel_tp_set and sum(int(v or 0) for v in shared_targets.values()) > 0:
                sp = resolve_shared_squad_plan(a, shared_targets)
                eff = sp["effective_target"]
                tgt_txt = " · ".join(f"{short_map[k]} {eff[k]:,}" for k in ("infantry", "cavalry", "archery") if eff.get(k, 0) > 0) or "—"
                if sp["scaled_by_capacity"]:
                    tgt_txt += " (co)"
            else:
                tgt = targets.get(aid) or {}
                tgt_txt = " · ".join(f"{short_map[k]} {tgt[k]:,}" for k in TROOP_ORDER if int(tgt.get(k) or 0) > 0) or "—"
            gear_txt = str(a.get("gear_summary") or "—")
            slot_txt = f"#{tp_order_pos[aid] + 1}" if aid in tp_order_pos else "—"
            self.army_tree.insert(
                "",
                "end",
                iid=aid,
                text=title_txt,
                values=(slot_txt, "☑" if aid in sel_tp_set else "☐", unit_txt, tgt_txt, gear_txt, a.get("morale", 0), status),
            )
        if prev_sel and self.army_tree.exists(prev_sel[0]):
            self.army_tree.selection_set(prev_sel[0])
        for a in st.get("armies") or []:
            aid = str(a.get("id") or "")
            status = _format_army_status_label(a)
            self.ov_armies_tree.insert(
                "",
                "end",
                text=str(a.get("officerTitle") or aid),
                values=(f"{a.get('units', 0):,}", a.get("morale", 0), status),
            )

    # -----------------------------------------------------------------------
    # TREE CLICK & BATCH ACTIONS
    # -----------------------------------------------------------------------
    def _on_bld_bases_click(self, event) -> None:
        if not self.current_session:
            return
        cid = self.bld_bases_tree.identify_row(event.y)
        col = self.bld_bases_tree.identify_column(event.x)
        if not cid:
            return
        bp = self.current_session.profile.building
        if cid not in bp.cities:
            bp.cities[cid] = BuildingCityConfig(enabled=False, name=cid, plans=[])
        if col == "#1":
            bp.cities[cid].enabled = not bp.cities[cid].enabled
            self._render_bases_tree()
            self._schedule_auto_save()
            return
        if col == "#2":
            self.current_session.profile.research.city_id = cid
            self._render_bases_tree()
            self._schedule_auto_save()
            self._sync_techs_async()
            return
        self._selected_bld_city_id = cid
        if cid not in self._state_by_city:
            self._sync_buildings_async(cid)
        else:
            self._current_state = self._state_by_city[cid]
            self._render_bld_tree()

    def _on_bld_tree_click(self, event) -> None:
        cfg = self._current_bld_cfg()
        if not cfg:
            return
        iid = self.bld_tree.identify_row(event.y)
        col = self.bld_tree.identify_column(event.x)
        if not iid or col != "#4":
            return
        if iid.startswith("group:"):
            btype = iid[6:]
            items = [p for p in cfg.plans if p.type == btype]
            new_val = not all(p.enabled for p in items)
            for p in items:
                p.enabled = new_val
        elif iid.startswith("plan:"):
            _, btype, copy_str = iid.split(":")
            for p in cfg.plans:
                if p.type == btype and p.copy == int(copy_str):
                    p.enabled = not p.enabled
                    break
        self._render_bld_tree()
        self._schedule_auto_save()

    def _on_res_tree_click(self, event) -> None:
        if not self.current_session:
            return
        iid = self.res_tree.identify_row(event.y)
        col = self.res_tree.identify_column(event.x)
        if not iid or col != "#3":
            return
        for p in self.current_session.profile.research.plans:
            if p.subject == iid:
                p.enabled = not p.enabled
                break
        self._render_res_tree()
        self._schedule_auto_save()

    def _apply_tp_army_order_change(self, new_order: list[str], focus_id: str) -> None:
        self._selected_army_order = new_order
        self._render_overview_and_armies()
        if self.army_tree.exists(focus_id):
            self.army_tree.selection_set(focus_id)
        self._schedule_auto_save()

    def _on_army_tree_click(self, event) -> None:
        iid = self.army_tree.identify_row(event.y)
        col = self.army_tree.identify_column(event.x)
        if not iid or col != "#2":
            return
        active = filter_army_order_by_present(self._selected_army_order, self._current_tp_present_ids())
        checked = iid not in active
        self._apply_tp_army_order_change(toggle_army_id_order(active, iid, checked), iid)

    def _move_tp_selected_army(self, delta: int) -> None:
        sel = self.army_tree.selection()
        if not sel:
            return
        aid = str(sel[0])
        active = filter_army_order_by_present(self._selected_army_order, self._current_tp_present_ids())
        new_active = move_army_id_order(active, aid, delta)
        if new_active == active and new_active == self._selected_army_order:
            return
        self._apply_tp_army_order_change(new_active, aid)

    def _set_all_cities_enabled(self, enabled: bool) -> None:
        if not self.current_session:
            return
        for cfg in self.current_session.profile.building.cities.values():
            cfg.enabled = enabled
        self._render_bases_tree()
        self._schedule_auto_save()

    def _set_all_bld_checked(self, enabled: bool) -> None:
        cfg = self._current_bld_cfg()
        if not cfg:
            return
        for p in cfg.plans:
            p.enabled = enabled
        self._render_bld_tree()
        self._schedule_auto_save()

    def _apply_bld_target_selected(self) -> None:
        cfg = self._current_bld_cfg()
        sel = self.bld_tree.selection()
        if not cfg or not sel:
            return
        lv = _clamp_level(self.var_bld_target.get(), 10)
        self.var_bld_target.set(str(lv))
        iid = sel[0]
        if iid.startswith("group:"):
            btype = iid[6:]
            for p in cfg.plans:
                if p.type == btype:
                    p.target_level = lv
                    p.enabled = True
        elif iid.startswith("plan:"):
            _, btype, copy_str = iid.split(":")
            for p in cfg.plans:
                if p.type == btype and p.copy == int(copy_str):
                    p.target_level = lv
                    p.enabled = True
                    break
        self._render_bld_tree()
        self._schedule_auto_save()

    def _apply_bld_target_all(self) -> None:
        cfg = self._current_bld_cfg()
        if not cfg:
            return
        lv = _clamp_level(self.var_bld_target.get(), 10)
        self.var_bld_target.set(str(lv))
        for p in cfg.plans:
            p.target_level = lv
        self._render_bld_tree()
        self._schedule_auto_save()

    def _move_bld_selected(self, delta: int) -> None:
        cfg = self._current_bld_cfg()
        sel = self.bld_tree.selection()
        if not cfg or not sel:
            return
        iid = sel[0]
        groups = group_building_plans_by_type(cfg.plans)
        if iid.startswith("group:"):
            btype = iid[6:]
            idx = next((i for i, (t, _) in enumerate(groups) if t == btype), -1)
            tgt = idx + delta
            if 0 <= idx < len(groups) and 0 <= tgt < len(groups):
                groups[idx], groups[tgt] = groups[tgt], groups[idx]
                cfg.plans = [p for _, items in groups for p in items]
        elif iid.startswith("plan:"):
            _, btype, copy_str = iid.split(":")
            copy_num = int(copy_str)
            g_idx = next((i for i, (t, _) in enumerate(groups) if t == btype), -1)
            if g_idx >= 0:
                items = groups[g_idx][1]
                if len(items) == 1:
                    tgt = g_idx + delta
                    if 0 <= tgt < len(groups):
                        groups[g_idx], groups[tgt] = groups[tgt], groups[g_idx]
                        cfg.plans = [p for _, its in groups for p in its]
                else:
                    p_idx = next((i for i, p in enumerate(items) if p.copy == copy_num), -1)
                    tgt = p_idx + delta
                    if 0 <= p_idx < len(items) and 0 <= tgt < len(items):
                        items[p_idx], items[tgt] = items[tgt], items[p_idx]
                        cfg.plans = [p for _, its in groups for p in its]
        self._render_bld_tree()
        self._schedule_auto_save()

    def _set_all_res_checked(self, enabled: bool) -> None:
        if not self.current_session:
            return
        for p in self.current_session.profile.research.plans:
            p.enabled = enabled
        self._render_res_tree()
        self._schedule_auto_save()

    def _apply_res_target_selected(self) -> None:
        if not self.current_session:
            return
        sel = self.res_tree.selection()
        if not sel:
            return
        lv = _clamp_level(self.var_res_target.get(), 10)
        self.var_res_target.set(str(lv))
        for p in self.current_session.profile.research.plans:
            if p.subject == sel[0]:
                p.target_level = lv
                p.enabled = True
                break
        self._render_res_tree()
        self._schedule_auto_save()

    def _apply_res_target_all(self) -> None:
        if not self.current_session:
            return
        lv = _clamp_level(self.var_res_target.get(), 10)
        self.var_res_target.set(str(lv))
        for p in self.current_session.profile.research.plans:
            p.target_level = lv
        self._render_res_tree()
        self._schedule_auto_save()

    def _move_res_selected(self, delta: int) -> None:
        if not self.current_session:
            return
        sel = self.res_tree.selection()
        if not sel:
            return
        plans = self.current_session.profile.research.plans
        idx = next((i for i, p in enumerate(plans) if p.subject == sel[0]), -1)
        tgt = idx + delta
        if 0 <= idx < len(plans) and 0 <= tgt < len(plans):
            plans[idx], plans[tgt] = plans[tgt], plans[idx]
            self._render_res_tree()
            self._schedule_auto_save()

    # -----------------------------------------------------------------------
    # SYNC / AUTH / TASK TOGGLE
    # -----------------------------------------------------------------------
    def _on_refresh_all(self) -> None:
        self._sync_buildings_async(self._selected_bld_city_id)
        self._sync_techs_async()
        self._sync_craft_async(self._selected_craft_city_id)

    def _sync_buildings_async(self, city_id: str = "") -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        req_cid = None if str(city_id or "").strip().lower() in ("", "main") else city_id

        def _work() -> None:
            try:
                res = sess.sync_city_buildings(city_id=req_cid)

                def _ok() -> None:
                    if self.current_session is not sess:
                        return
                    self._selected_bld_city_id = res["city_id"]
                    self._current_state = res["state"]
                    self._state_by_city[res["city_id"]] = res["state"]
                    self._sync_profile_to_ui()

                self.after(0, _ok)
            except GatewayError as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Lỗi tải công trình", m))

        threading.Thread(target=_work, daemon=True).start()

    def _sync_techs_async(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return

        def _work() -> None:
            try:
                res = sess.sync_technologies()

                def _ok() -> None:
                    if self.current_session is not sess:
                        return
                    self._current_state = res["state"]
                    self._render_res_tree()
                    self._render_overview_and_armies()

                self.after(0, _ok)
            except GatewayError as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Lỗi tải khoa kỹ", m))

        threading.Thread(target=_work, daemon=True).start()

    def _get_tp_city_state(self) -> Optional[dict]:
        tp_cid = self.current_session.profile.thao_phat.city_id if self.current_session else ""
        if tp_cid and tp_cid in self._state_by_city:
            return self._state_by_city[tp_cid]
        return self._current_state

    def _on_tp_city_changed(self, _key: str = "") -> None:
        if self.current_session:
            # Chỉ cập nhật city_id; không ghi đè army_ids của thành cũ vào thành mới trước khi nạp xong
            self.current_session.profile.thao_phat.city_id = self.cb_tp_city.get_key().strip()
            self._schedule_auto_save()
        self._on_tp_refresh(save_ui=False)

    def _on_tp_refresh(self, *, save_ui: bool = True) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        if save_ui:
            self._save_ui_to_profile()
        cid = sess.profile.thao_phat.city_id or None

        def _work() -> None:
            try:
                summary = sess.summarize_state(city_id=cid)

                def _ok() -> None:
                    if self.current_session is not sess:
                        return
                    self._current_state = summary
                    rcid = str((summary.get("city") or {}).get("id") or "")
                    if rcid:
                        self._state_by_city[rcid] = summary
                    self._render_overview_and_armies()

                self.after(0, _ok)
            except GatewayError as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Lỗi tải quân đội", m))

        threading.Thread(target=_work, daemon=True).start()

    def _get_selected_tree_army(self) -> Optional[dict]:
        sel = self.army_tree.selection()
        if not sel:
            messagebox.showinfo("Chọn đội quân", "Hãy bấm chọn một dòng Đội quân trong bảng trước.")
            return None
        aid = sel[0]
        st = self._get_tp_city_state() or {}
        army = next((a for a in (st.get("armies") or []) if str(a.get("id") or "") == aid), None)
        if army is None:
            messagebox.showwarning("Không tìm thấy", "Không tìm thấy thông tin đội quân đã chọn.")
        return army

    def _apply_mil_action_result(self, sess: AccountSession, res: dict) -> None:
        if self.current_session is not sess:
            return
        st = res.get("state")
        if st:
            self._current_state = st
            rcid = str((st.get("city") or {}).get("id") or "")
            if rcid:
                self._state_by_city[rcid] = st
        if res.get("profile"):
            self._selected_army_order = dedupe_army_ids(sess.profile.thao_phat.army_ids)
        self._render_overview_and_armies()
        self._render_logs_now()

    def _on_edit_selected_army(self) -> None:
        army = self._get_selected_tree_army()
        if army:
            if army.get("edit_locked"):
                messagebox.showwarning("Bị khóa", "Đội quân đang luyện sĩ khí, giao chiến hoặc ở ngoài thành.")
                return
            self._open_save_army_dialog(army)

    def _on_equip_selected_army(self) -> None:
        army = self._get_selected_tree_army()
        if army:
            if army.get("equip_locked"):
                messagebox.showwarning("Bị khóa", "Không thể đổi Quân giới khi đội đang trọng thương, giao chiến hoặc ngoài thành.")
                return
            self._open_equip_army_dialog(army)

    def _on_transfer_selected_army(self) -> None:
        army = self._get_selected_tree_army()
        if army:
            if not army.get("transfer_eligible"):
                messagebox.showwarning("Không hợp lệ", "Chỉ có thể chuyển quân giữa các đội đang nhàn rỗi tại thành.")
                return
            self._open_transfer_dialog(army)

    def _on_release_selected_army(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        army = self._get_selected_tree_army()
        if not army:
            return
        if army.get("edit_locked"):
            messagebox.showwarning("Bị khóa", "Không thể giải đội khi đang luyện sĩ khí, giao chiến hoặc ngoài thành.")
            return
        if not messagebox.askyesno("Xác nhận giải đội", f"Giải thể đội quân của {army.get('officerTitle') or army['id']}?\nQuân sẽ trở về kho dự bị."):
            return
        cid = sess.profile.thao_phat.city_id or None

        def _work() -> None:
            try:
                res = sess.manual_release_army(city_id=cid, army_id=str(army["id"]))
                self.after(0, lambda: self._apply_mil_action_result(sess, res))
            except (ValueError, GatewayError) as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Lỗi giải đội", m))

        threading.Thread(target=_work, daemon=True).start()

    def _on_snapshot_tp_targets(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        self._save_ui_to_profile()
        if not sess.profile.thao_phat.army_ids:
            messagebox.showwarning("Chưa chọn đội", "Hãy tick chọn ít nhất 1 đội quân trước khi chụp định mức.")
            return

        def _work() -> None:
            try:
                res = sess.snapshot_thao_phat_targets()
                self.after(0, lambda: (self._apply_mil_action_result(sess, res), messagebox.showinfo("Định mức", f"Đã lưu Định mức Biên chế cho {len(res.get('updated') or {})} đội.")))
            except (ValueError, GatewayError) as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Lỗi chụp định mức", m))

        threading.Thread(target=_work, daemon=True).start()

    def _on_balance_tp_squads(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        self._save_ui_to_profile()
        if len(sess.profile.thao_phat.army_ids) < 2:
            messagebox.showwarning("Thiếu đội quân", "Cần tick chọn ít nhất 2 đội quân để San đều Quân.")
            return

        def _work() -> None:
            try:
                res = sess.manual_balance_squads()
                moved = len(res.get("transfers") or [])
                msg = f"Đã thực thi {moved} lệnh san đều quân." if moved else "Các đội đã cân bằng (xem nhật ký)."
                self.after(0, lambda: (self._apply_mil_action_result(sess, res), messagebox.showinfo("San đều Quân", msg)))
            except (ValueError, GatewayError) as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Lỗi san đều quân", m))

        threading.Thread(target=_work, daemon=True).start()

    def _on_tp_shared_changed(self, *_args) -> None:
        if self._syncing_ui:
            return
        if self.current_session:
            tp = self.current_session.profile.thao_phat
            tp.refill_mode = self.cb_tp_refill_mode.get_key() or "per_squad"
            def _safe_int(v: tk.IntVar) -> int:
                try:
                    return max(0, int(v.get() or 0))
                except (tk.TclError, ValueError):
                    return 0
            tp.shared_targets = {
                "infantry": _safe_int(self.var_tp_shared_inf),
                "cavalry": _safe_int(self.var_tp_shared_cav),
                "archery": _safe_int(self.var_tp_shared_arc),
            }
        self._schedule_auto_save()
        self._render_overview_and_armies()

    def _on_apply_shared_tp_targets(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        self._save_ui_to_profile()
        tp = sess.profile.thao_phat
        if not tp.army_ids:
            messagebox.showwarning("Chưa chọn đội", "Hãy tick chọn ít nhất 1 đội quân trước khi áp dụng biên chế chung.")
            return
        if sum(int(v or 0) for v in (tp.shared_targets or {}).values()) <= 0:
            messagebox.showwarning("Thiếu biên chế", "Hãy nhập ít nhất 1 binh chủng (Bộ / Kỵ / Cung) > 0.")
            return

        def _work() -> None:
            try:
                res = sess.manual_apply_shared_targets(
                    army_ids=list(tp.army_ids),
                    shared_targets=dict(tp.shared_targets),
                )
                moved = len(res.get("transfers") or [])
                cnt = len(res.get("refilled") or [])
                unmet = len(res.get("unmet_reasons") or [])
                prefix = f"Đã san đều {moved} lượt · " if moved else ""
                if cnt:
                    msg = f"{prefix}Đã áp dụng biên chế chung cho {cnt} đội" + (f" ({unmet} mục lưu ý — xem nhật ký)." if unmet else ".")
                elif unmet:
                    msg = f"{prefix}Chưa thể bù thêm ({unmet} mục lưu ý — xem nhật ký)."
                else:
                    msg = f"{prefix}Toàn bộ đội đã chọn đã đạt Biên chế chung."
                self.after(0, lambda: (self._apply_mil_action_result(sess, res), messagebox.showinfo("Biên chế chung", msg)))
            except (ValueError, GatewayError) as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Lỗi biên chế chung", m))

        threading.Thread(target=_work, daemon=True).start()

    def _open_save_army_dialog(self, existing: Optional[dict]) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        st = self._get_tp_city_state() or {}
        mil = st.get("military") or {}
        if not mil:
            messagebox.showinfo("Chưa tải quân", "Hãy bấm 'Tải quân' trước khi biên chế đội quân.")
            return
        cur_aid = str(existing["id"]) if existing else ""
        free_vo = [o for o in (mil.get("officers") or []) if o.get("kind") == "Võ" and not o.get("unavailable") and (not o.get("assigned_army_id") or o.get("assigned_army_id") == cur_aid)]
        free_van = [o for o in (mil.get("officers") or []) if o.get("kind") == "Văn" and not o.get("unavailable") and (not o.get("assigned_army_id") or o.get("assigned_army_id") == cur_aid)]
        if not free_vo:
            messagebox.showwarning("Hết Võ tướng", "Không còn Võ tướng rảnh để biên chế đội quân.")
            return

        dlg = tk.Toplevel(self)
        dlg.title("Sửa biên chế Đội quân" if existing else "Lập Đội quân mới")
        dlg.configure(bg=CARD)
        dlg.grab_set()
        vo_opts = {o["id"]: f"{o['title']} (Lv.{o['level']} · {o['capacity']:,} chỗ)" for o in free_vo}
        van_opts = {"": "— Không dùng —", **{o["id"]: f"{o['title']} (Lv.{o['level']})" for o in free_van}}
        cap_by_vo = {o["id"]: int(o.get("capacity") or 0) for o in free_vo}
        res_map = {r["id"]: int(r.get("count") or 0) for r in (mil.get("recruits") or [])}
        gear_stock = {str(g["id"]): int(g.get("count") or 0) for g in (mil.get("gear_pieces") or [])}
        cur_counts = (existing.get("counts") if existing else {}) or {}
        existing_groups = list(existing.get("groups") or []) if existing else []
        cnt_vars: dict[str, tk.IntVar] = {}
        lbl_cap = tk.Label(dlg, text="", bg=CARD, fg="#4ade80")
        lbl_cap.grid(row=2, column=0, columnspan=3, sticky="w", padx=8, pady=4)
        lbl_warn = tk.Label(dlg, text="", bg=CARD, fg="#f87171", font=("Segoe UI", 9))
        lbl_warn.grid(row=12, column=0, columnspan=3, sticky="w", padx=8, pady=2)
        btn_save_ref: list[ttk.Button] = []

        def _read_units() -> dict[str, int]:
            out: dict[str, int] = {}
            for f in TROOP_ORDER:
                try:
                    out[f] = max(0, int(cnt_vars[f].get() or 0))
                except (tk.TclError, ValueError):
                    out[f] = 0
            return out

        def _validate_form() -> str:
            units = _read_units()
            cap = cap_by_vo.get(cb_vo.get_key(), 0)
            load = sum(units[f] * TROOP_LOAD_WEIGHT[f] for f in TROOP_ORDER)
            for f in TROOP_ORDER:
                max_res = res_map.get(f, 0) + int(cur_counts.get(f) or 0)
                if units[f] > max_res:
                    return f"{TROOP_KINDS[f]} vượt quân dự bị + sẵn có (tối đa {max_res:,})."
                if existing_groups:
                    g_cap, _ = calc_gear_limited_troop_cap(existing_groups, gear_stock, f, units)
                    if g_cap is not None and units[f] > g_cap:
                        return f"{TROOP_KINDS[f]} vượt tồn kho Quân giới đang mặc (tối đa {g_cap:,})."
            if cap > 0 and load > cap:
                return f"Vượt sức chứa Võ tướng ({load:,} / {cap:,})."
            if sum(units.values()) <= 0:
                return "Đội quân phải có ít nhất 1 binh chủng > 0."
            return ""

        def _update_cap(*_) -> None:
            units = _read_units()
            cap = cap_by_vo.get(cb_vo.get_key(), 0)
            load = sum(units[f] * TROOP_LOAD_WEIGHT[f] for f in TROOP_ORDER)
            lbl_cap.config(text=f"Sức chứa Võ tướng: {load:,} / {cap:,} chỗ", fg="#f87171" if load > cap else "#4ade80")
            has_adv = bool(cb_van.get_key())
            cb_plan.widget.configure(state="readonly" if has_adv else "disabled")
            if not has_adv:
                cb_plan.set_key("")
            err = _validate_form()
            lbl_warn.config(text=err)
            if btn_save_ref:
                btn_save_ref[0].configure(state="disabled" if err else "normal")

        tk.Label(dlg, text="Võ tướng:", bg=CARD, fg=MUTED).grid(row=0, column=0, sticky="w", padx=8, pady=4)
        cb_vo = _LabeledCombobox(dlg, vo_opts, initial_key=(existing.get("officer") if existing else free_vo[0]["id"]), width=32, on_change=_update_cap)
        cb_vo.widget.grid(row=0, column=1, columnspan=2, padx=8, pady=4, sticky="we")

        tk.Label(dlg, text="Mưu sĩ:", bg=CARD, fg=MUTED).grid(row=1, column=0, sticky="w", padx=8, pady=4)
        cb_van = _LabeledCombobox(dlg, van_opts, initial_key=(existing.get("advisor") if existing else ""), width=32, on_change=_update_cap)
        cb_van.widget.grid(row=1, column=1, columnspan=2, padx=8, pady=4, sticky="we")

        for i, fam in enumerate(TROOP_ORDER):
            tk.Label(dlg, text=f"{TROOP_KINDS[fam]}" + (" (5 chỗ)" if fam == "siege" else "") + ":", bg=CARD, fg=MUTED).grid(row=3 + i, column=0, sticky="w", padx=8, pady=3)
            var = tk.IntVar(value=int(cur_counts.get(fam) or 0))
            var.trace_add("write", _update_cap)
            cnt_vars[fam] = var
            ttk.Spinbox(dlg, from_=0, to=999999, textvariable=var, width=12).grid(row=3 + i, column=1, padx=8, pady=3, sticky="w")
            tk.Label(dlg, text=f"Dự bị: {res_map.get(fam, 0):,} · Sẵn: {int(cur_counts.get(fam) or 0):,}", bg=CARD, fg=MUTED).grid(row=3 + i, column=2, sticky="w", padx=8)

        tk.Label(dlg, text="Trận hình:", bg=CARD, fg=MUTED).grid(row=7, column=0, sticky="w", padx=8, pady=3)
        cb_fmt = _LabeledCombobox(dlg, ARMY_FORMATIONS, initial_key=(existing.get("defaultFormation") if existing else "truy"), width=20)
        cb_fmt.widget.grid(row=7, column=1, padx=8, pady=3, sticky="w")

        tk.Label(dlg, text="Lệnh:", bg=CARD, fg=MUTED).grid(row=8, column=0, sticky="w", padx=8, pady=3)
        cb_tac = _LabeledCombobox(dlg, ARMY_TACTICS, initial_key=(existing.get("defaultTactic") if existing else "balanced"), width=20)
        cb_tac.widget.grid(row=8, column=1, padx=8, pady=3, sticky="w")

        tk.Label(dlg, text="Rút khi ≤ %:", bg=CARD, fg=MUTED).grid(row=9, column=0, sticky="w", padx=8, pady=3)
        cb_ret = _LabeledCombobox(dlg, {str(v): (f"{v}%" if v else "Tắt") for v in ARMY_RETREAT_OPTIONS}, initial_key=str(existing.get("retreatBelow") or 0 if existing else 0), width=12)
        cb_ret.widget.grid(row=9, column=1, padx=8, pady=3, sticky="w")

        tk.Label(dlg, text="Mưu kế mặc định:", bg=CARD, fg=MUTED).grid(row=10, column=0, sticky="w", padx=8, pady=3)
        cb_plan = _LabeledCombobox(dlg, ARMY_DEFAULT_PLAN_OPTIONS, initial_key=(existing.get("defaultPlan") if existing else ""), width=22)
        cb_plan.widget.grid(row=10, column=1, columnspan=2, padx=8, pady=3, sticky="w")

        var_upd = tk.BooleanVar(value=True)
        var_sel = tk.BooleanVar(value=(existing is None))
        ttk.Checkbutton(dlg, text="Cập nhật làm Định mức Biên chế", variable=var_upd).grid(row=11, column=0, columnspan=2, sticky="w", padx=8, pady=4)
        ttk.Checkbutton(dlg, text="Tick xuất kích Thảo phạt", variable=var_sel).grid(row=11, column=2, sticky="w", padx=8, pady=4)

        def _submit() -> None:
            err = _validate_form()
            if err:
                messagebox.showwarning("Biên chế chưa hợp lệ", err, parent=dlg)
                return
            units = _read_units()
            # Chụp toàn bộ giá trị widget trên main thread trước khi chạy thread nền
            cid = sess.profile.thao_phat.city_id or None
            officer_id = cb_vo.get_key()
            advisor_id = cb_van.get_key() or None
            fmt = cb_fmt.get_key() or "truy"
            tac = cb_tac.get_key() or "balanced"
            ret_below = int(cb_ret.get_key() or 0)
            def_plan = cb_plan.get_key() if advisor_id else ""
            upd_target = bool(var_upd.get())
            auto_sel = bool(var_sel.get())
            btn_save_ref[0].configure(state="disabled")

            def _work() -> None:
                try:
                    res = sess.manual_save_army(
                        city_id=cid,
                        army_id=cur_aid,
                        officer_id=officer_id,
                        advisor_id=advisor_id,
                        units_by_family=units,
                        default_formation=fmt,
                        default_tactic=tac,
                        retreat_below=ret_below,
                        default_plan=def_plan,
                        update_target=upd_target,
                        auto_select=auto_sel,
                    )
                    def _done() -> None:
                        if dlg.winfo_exists():
                            dlg.destroy()
                        self._apply_mil_action_result(sess, res)
                    self.after(0, _done)
                except (ValueError, GatewayError) as exc:
                    def _err(m=str(exc)) -> None:
                        parent = dlg if dlg.winfo_exists() else self
                        if dlg.winfo_exists():
                            btn_save_ref[0].configure(state="normal")
                        messagebox.showerror("Lỗi lưu đội quân", m, parent=parent)
                    self.after(0, _err)

            threading.Thread(target=_work, daemon=True).start()

        f_btn = tk.Frame(dlg, bg=CARD)
        f_btn.grid(row=13, column=0, columnspan=3, pady=8)
        btn_save = ttk.Button(f_btn, text="💾 Lưu", style="Primary.TButton", command=_submit)
        btn_save.pack(side="left", padx=6)
        btn_save_ref.append(btn_save)
        ttk.Button(f_btn, text="Hủy", style="Action.TButton", command=dlg.destroy).pack(side="left", padx=6)
        _update_cap()

    def _open_equip_army_dialog(self, army: dict) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        st = self._get_tp_city_state() or {}
        mil = st.get("military") or {}
        pieces = list(mil.get("gear_pieces") or [])
        base_stock = {str(p["id"]): int(p.get("count") or 0) for p in pieces}

        rows: list[dict] = []
        seen_k: set[str] = set()
        for g in army.get("groups") or []:
            k = str(g.get("kind") or "")
            if not k or k in seen_k:
                continue
            seen_k.add(k)
            same = [x for x in (army.get("groups") or []) if x.get("kind") == k]
            cnt = sum(int(x.get("count") or 0) for x in same)
            for x in same:
                for gid in x.get("gear") or []:
                    if gid:
                        base_stock[gid] = base_stock.get(gid, 0) + int(x.get("count") or 0)
            common = [
                (same[0].get("gear") or [None, None, None])[i]
                if all(((x.get("gear") or [None, None, None])[i]) == ((same[0].get("gear") or [None, None, None])[i]) for x in same)
                else None
                for i in range(3)
            ]
            rows.append({"kind": k, "unit": str(g.get("unit") or f"{k}_1"), "count": cnt, "gear": common})

        if not rows:
            messagebox.showinfo("Trống", "Đội quân chưa có binh chủng nào.")
            return

        dlg = tk.Toplevel(self)
        dlg.title(f"Quân giới: {army.get('officerTitle') or army['id']}")
        dlg.configure(bg=CARD)
        dlg.grab_set()
        cbs: dict[tuple[int, int], _LabeledCombobox] = {}
        lbl_eq_warn = tk.Label(dlg, text="", bg=CARD, fg="#f87171", font=("Segoe UI", 9))
        lbl_eq_warn.grid(row=len(rows), column=0, columnspan=4, sticky="w", padx=8, pady=2)
        btn_eq_save_ref: list[ttk.Button] = []

        def _refresh_opts(*_) -> None:
            invalid_missing = False
            for r_idx, r in enumerate(rows):
                slot_cnt = 1 if r["kind"] == "siege" else 3
                for si in range(slot_cnt):
                    cb = cbs.get((r_idx, si))
                    if cb is None:
                        continue
                    avail = dict(base_stock)
                    for oi, orow in enumerate(rows):
                        for osi, gid in enumerate(orow["gear"]):
                            if gid and not (oi == r_idx and osi == si):
                                avail[gid] = avail.get(gid, 0) - orow["count"]
                    cur_v = str(r["gear"][si] or "")
                    opts = {"": "Để trống"}
                    for p in pieces:
                        pid = str(p["id"])
                        type_ok = (p.get("type") == TROOP_MAIN_GEAR_TYPE[r["kind"]]) if si == 0 else (p.get("type") != "core")
                        if type_ok and avail.get(pid, 0) >= r["count"]:
                            opts[pid] = f"{p['label']} · {avail.get(pid, 0):,}"
                    if cur_v and cur_v not in opts:
                        invalid_missing = True
                        meta = next((p for p in pieces if str(p.get("id")) == cur_v), None)
                        opts[cur_v] = f"⚠ {(meta or {}).get('label') or cur_v} (thiếu kho)"
                    cb.set_options(opts, selected_key=cur_v if cur_v in opts else "")
            lbl_eq_warn.config(text="Có món Quân giới không đủ số lượng trong kho." if invalid_missing else "")
            if btn_eq_save_ref:
                btn_eq_save_ref[0].configure(state="disabled" if invalid_missing else "normal")

        for r_idx, r in enumerate(rows):
            tk.Label(dlg, text=f"{TROOP_KINDS.get(r['kind'], r['kind'])} ({r['count']:,})", bg=CARD, fg=FG).grid(row=r_idx, column=0, sticky="w", padx=8, pady=5)
            slot_cnt = 1 if r["kind"] == "siege" else 3
            for si in range(slot_cnt):
                def _on_pick(ri=r_idx, s=si) -> None:
                    picked_cb = cbs.get((ri, s))
                    if picked_cb is not None:
                        rows[ri]["gear"][s] = picked_cb.get_key() or None
                        _refresh_opts()
                cb = _LabeledCombobox(dlg, {"": "Để trống"}, initial_key="", width=26, on_change=_on_pick)
                cb.widget.grid(row=r_idx, column=1 + si, padx=4, pady=5)
                cbs[(r_idx, si)] = cb
        _refresh_opts()

        def _save() -> None:
            pairs = [
                (r["unit"], ([r["gear"][0], None, None] if r["kind"] == "siege" else list(r["gear"])))
                for r in rows
            ]
            cid = sess.profile.thao_phat.city_id or None
            aid = str(army["id"])
            btn_eq_save_ref[0].configure(state="disabled")

            def _work() -> None:
                try:
                    res = sess.manual_equip_army(city_id=cid, army_id=aid, unit_gears=pairs)
                    def _done() -> None:
                        if dlg.winfo_exists():
                            dlg.destroy()
                        self._apply_mil_action_result(sess, res)
                    self.after(0, _done)
                except (ValueError, GatewayError) as exc:
                    def _err(m=str(exc)) -> None:
                        parent = dlg if dlg.winfo_exists() else self
                        if dlg.winfo_exists():
                            btn_eq_save_ref[0].configure(state="normal")
                        messagebox.showerror("Lỗi trang bị", m, parent=parent)
                    self.after(0, _err)

            threading.Thread(target=_work, daemon=True).start()

        f_btn = tk.Frame(dlg, bg=CARD)
        f_btn.grid(row=len(rows) + 1, column=0, columnspan=4, pady=8)
        btn_eq_save = ttk.Button(f_btn, text="💾 Lưu Quân giới", style="Primary.TButton", command=_save)
        btn_eq_save.pack(side="left", padx=6)
        btn_eq_save_ref.append(btn_eq_save)
        ttk.Button(f_btn, text="Hủy", style="Action.TButton", command=dlg.destroy).pack(side="left", padx=6)

    def _open_recruit_dialog(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        st = self._get_tp_city_state() or {}
        mil = st.get("military") or {}
        units = [u for u in (mil.get("recruitable_units") or []) if u.get("unlocked")]
        if not units:
            messagebox.showinfo("Chưa sẵn sàng", "Chưa có đơn vị chiêu binh khả dụng (hãy bấm Tải quân).")
            return
        unit_by_id = {str(u["id"]): u for u in units}
        dlg = tk.Toplevel(self)
        dlg.title("Chiêu binh vào kho dự bị")
        dlg.configure(bg=CARD)
        dlg.grab_set()
        opts = {u["id"]: f"{u['label']} (tối đa {u['max_affordable']:,})" for u in units}
        tk.Label(dlg, text=f"Dân rảnh: {mil.get('available_pop', 0):,}  |  Vàng: {int(mil.get('gold', 0)):,}", bg=CARD, fg=MUTED).grid(row=0, column=0, columnspan=3, padx=8, pady=6, sticky="w")
        tk.Label(dlg, text="Đơn vị:", bg=CARD, fg=MUTED).grid(row=1, column=0, padx=8, pady=4, sticky="w")
        var_q = tk.IntVar(value=1)
        lbl_quote = tk.Label(dlg, text="", bg=CARD, fg=MUTED, font=("Segoe UI", 9))
        lbl_quote.grid(row=3, column=0, columnspan=3, padx=8, pady=2, sticky="w")
        btn_rc_ref: list[ttk.Button] = []

        def _update_quote(*_) -> None:
            u = unit_by_id.get(cb_u.get_key()) or {}
            max_aff = int(u.get("max_affordable") or 0)
            pop_c = max(1, int(u.get("population") or 1))
            gold_c = float((u.get("price") or {}).get("gold") or 0)
            try:
                qty = max(0, int(var_q.get() or 0))
            except (tk.TclError, ValueError):
                qty = 0
            if max_aff > 0:
                lbl_quote.config(
                    text=f"Dự kiến: {qty * pop_c:,} dân · {int(qty * gold_c):,} Vàng (tối đa {max_aff:,})",
                    fg="#f87171" if qty > max_aff else MUTED,
                )
            else:
                lbl_quote.config(text="Thiếu dân nhàn rỗi hoặc Vàng để chiêu binh.", fg="#f87171")
            if btn_rc_ref:
                btn_rc_ref[0].configure(state="disabled" if (qty <= 0 or qty > max_aff) else "normal")

        cb_u = _LabeledCombobox(dlg, opts, initial_key=units[0]["id"], width=30, on_change=_update_quote)
        cb_u.widget.grid(row=1, column=1, columnspan=2, padx=8, pady=4)
        tk.Label(dlg, text="Số lượng:", bg=CARD, fg=MUTED).grid(row=2, column=0, padx=8, pady=4, sticky="w")
        var_q.trace_add("write", _update_quote)
        ttk.Spinbox(dlg, from_=1, to=999999, textvariable=var_q, width=14).grid(row=2, column=1, padx=8, pady=4, sticky="w")
        ttk.Button(
            dlg,
            text="Tối đa",
            style="Action.TButton",
            command=lambda: var_q.set(max(1, int((unit_by_id.get(cb_u.get_key()) or {}).get("max_affordable") or 1))),
        ).grid(row=2, column=2, padx=6, pady=4)

        def _submit() -> None:
            u = unit_by_id.get(cb_u.get_key()) or {}
            max_aff = int(u.get("max_affordable") or 0)
            try:
                qty = int(var_q.get() or 0)
            except (tk.TclError, ValueError):
                qty = 0
            if qty <= 0 or qty > max_aff:
                messagebox.showwarning("Số lượng không hợp lệ", f"Nhập từ 1 đến {max_aff:,}.", parent=dlg)
                return
            cid = sess.profile.thao_phat.city_id or None
            unit_id = cb_u.get_key()
            b_copy = mil.get("barracks_copy")
            btn_rc_ref[0].configure(state="disabled")

            def _work() -> None:
                try:
                    res = sess.manual_recruit_troops(city_id=cid, unit_id=unit_id, quantity=qty, barracks_copy=b_copy)
                    def _done() -> None:
                        if dlg.winfo_exists():
                            dlg.destroy()
                        self._apply_mil_action_result(sess, res)
                    self.after(0, _done)
                except (ValueError, GatewayError) as exc:
                    def _err(m=str(exc)) -> None:
                        parent = dlg if dlg.winfo_exists() else self
                        if dlg.winfo_exists():
                            btn_rc_ref[0].configure(state="normal")
                        messagebox.showerror("Lỗi chiêu binh", m, parent=parent)
                    self.after(0, _err)

            threading.Thread(target=_work, daemon=True).start()

        f_btn = tk.Frame(dlg, bg=CARD)
        f_btn.grid(row=4, column=0, columnspan=3, pady=8)
        btn_rc = ttk.Button(f_btn, text="🪖 Chiêu binh", style="Primary.TButton", command=_submit)
        btn_rc.pack(side="left", padx=6)
        btn_rc_ref.append(btn_rc)
        ttk.Button(f_btn, text="Hủy", style="Action.TButton", command=dlg.destroy).pack(side="left", padx=6)
        _update_quote()

    def _open_transfer_dialog(self, from_army: dict) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        st = self._get_tp_city_state() or {}
        receivers = [a for a in (st.get("armies") or []) if a.get("id") != from_army.get("id") and a.get("transfer_eligible")]
        if not receivers:
            messagebox.showwarning("Thiếu đội nhận", "Cần ít nhất 1 đội quân khác đang nhàn rỗi tại thành.")
            return
        fams = [k for k in TROOP_ORDER if int((from_army.get("counts") or {}).get(k) or 0) > 0]
        if not fams:
            messagebox.showwarning("Không còn quân", "Đội chuyển không còn quân.")
            return
        dlg = tk.Toplevel(self)
        dlg.title(f"Chuyển quân từ {from_army.get('officerTitle') or from_army['id']}")
        dlg.configure(bg=CARD)
        dlg.grab_set()
        dst_opts = {str(a["id"]): f"{a.get('officerTitle') or a['id']} ({a.get('load', 0):,}/{a.get('capacity', 0):,})" for a in receivers}
        fam_opts = {k: f"{TROOP_KINDS[k]} ({from_army['counts'][k]:,})" for k in fams}
        var_q = tk.IntVar(value=1)
        var_rel = tk.BooleanVar(value=False)
        lbl_tr_info = tk.Label(dlg, text="", bg=CARD, fg=MUTED, font=("Segoe UI", 9))
        lbl_tr_info.grid(row=4, column=0, columnspan=3, padx=8, pady=2, sticky="w")
        btn_tr_ref: list[ttk.Button] = []

        def _eval() -> dict:
            dst = next((a for a in receivers if str(a["id"]) == cb_dst.get_key()), None)
            if dst is None:
                return {"max": 0, "error": "Thiếu đội nhận."}
            return evaluate_transfer(from_army, dst, cb_fam.get_key())

        def _update_tr(*_) -> None:
            ev = _eval()
            max_qty = int(ev.get("max") or 0)
            err = str(ev.get("error") or "")
            try:
                qty = max(0, int(var_q.get() or 0))
            except (tk.TclError, ValueError):
                qty = 0
            is_all = max_qty > 0 and qty == int(from_army.get("units") or 0)
            if is_all:
                chk_rel.grid()
            else:
                var_rel.set(False)
                chk_rel.grid_remove()
            if err:
                lbl_tr_info.config(text=err, fg="#f87171")
                bad = True
            elif qty <= 0 or qty > max_qty:
                lbl_tr_info.config(text=f"Tối đa chuyển được: {max_qty:,} quân.", fg="#f87171")
                bad = True
            elif is_all and not var_rel.get():
                lbl_tr_info.config(text="Cần xác nhận giải đội khi chuyển hết quân.", fg="#fbbf24")
                bad = True
            else:
                lbl_tr_info.config(text=f"Tối đa chuyển được: {max_qty:,} quân.", fg=MUTED)
                bad = False
            if btn_tr_ref:
                btn_tr_ref[0].configure(state="disabled" if bad else "normal")

        tk.Label(dlg, text="Đội nhận:", bg=CARD, fg=MUTED).grid(row=0, column=0, padx=8, pady=4, sticky="w")
        cb_dst = _LabeledCombobox(dlg, dst_opts, initial_key=str(receivers[0]["id"]), width=30, on_change=_update_tr)
        cb_dst.widget.grid(row=0, column=1, columnspan=2, padx=8, pady=4)
        tk.Label(dlg, text="Binh chủng:", bg=CARD, fg=MUTED).grid(row=1, column=0, padx=8, pady=4, sticky="w")
        cb_fam = _LabeledCombobox(dlg, fam_opts, initial_key=fams[0], width=24, on_change=_update_tr)
        cb_fam.widget.grid(row=1, column=1, columnspan=2, padx=8, pady=4, sticky="w")
        tk.Label(dlg, text="Số lượng:", bg=CARD, fg=MUTED).grid(row=2, column=0, padx=8, pady=4, sticky="w")
        var_q.trace_add("write", _update_tr)
        ttk.Spinbox(dlg, from_=1, to=999999, textvariable=var_q, width=14).grid(row=2, column=1, padx=8, pady=4, sticky="w")
        ttk.Button(
            dlg,
            text="Tối đa",
            style="Action.TButton",
            command=lambda: var_q.set(max(1, int(_eval().get("max") or 1))),
        ).grid(row=2, column=2, padx=6, pady=4)
        chk_rel = ttk.Checkbutton(dlg, text="Chuyển hết và giải biên chế đội chuyển", variable=var_rel, command=_update_tr)
        chk_rel.grid(row=3, column=0, columnspan=3, padx=8, pady=4, sticky="w")
        chk_rel.grid_remove()

        def _submit() -> None:
            ev = _eval()
            if ev.get("error"):
                messagebox.showwarning("Không hợp lệ", str(ev["error"]), parent=dlg)
                return
            try:
                qty = int(var_q.get() or 0)
            except (tk.TclError, ValueError):
                qty = 0
            if qty <= 0 or qty > int(ev.get("max") or 0):
                messagebox.showwarning("Số lượng không hợp lệ", f"Nhập từ 1 đến {int(ev.get('max') or 0):,}.", parent=dlg)
                return
            is_all = qty == int(from_army.get("units") or 0)
            rel_flag = bool(var_rel.get()) if is_all else False
            if is_all and not rel_flag:
                messagebox.showwarning("Cần xác nhận", "Cần tick xác nhận giải đội khi chuyển hết quân.", parent=dlg)
                return
            # Chụp toàn bộ giá trị widget trên main thread
            cid = sess.profile.thao_phat.city_id or None
            src_id = str(from_army["id"])
            dst_id = cb_dst.get_key()
            fam = cb_fam.get_key()
            btn_tr_ref[0].configure(state="disabled")

            def _work() -> None:
                try:
                    res = sess.manual_transfer_troops(
                        city_id=cid,
                        from_army_id=src_id,
                        to_army_id=dst_id,
                        family=fam,
                        quantity=qty,
                        release=rel_flag,
                    )
                    def _done() -> None:
                        if dlg.winfo_exists():
                            dlg.destroy()
                        self._apply_mil_action_result(sess, res)
                    self.after(0, _done)
                except (ValueError, GatewayError) as exc:
                    def _err(m=str(exc)) -> None:
                        parent = dlg if dlg.winfo_exists() else self
                        if dlg.winfo_exists():
                            btn_tr_ref[0].configure(state="normal")
                        messagebox.showerror("Lỗi chuyển quân", m, parent=parent)
                    self.after(0, _err)

            threading.Thread(target=_work, daemon=True).start()

        f_btn = tk.Frame(dlg, bg=CARD)
        f_btn.grid(row=5, column=0, columnspan=3, pady=8)
        btn_tr = ttk.Button(f_btn, text="⇄ Chuyển quân", style="Primary.TButton", command=_submit)
        btn_tr.pack(side="left", padx=6)
        btn_tr_ref.append(btn_tr)
        ttk.Button(f_btn, text="Hủy", style="Action.TButton", command=dlg.destroy).pack(side="left", padx=6)
        _update_tr()

    def _on_manual_train_morale(self) -> None:
        self._save_ui_to_profile()
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        if not sess.profile.thao_phat.army_ids:
            messagebox.showwarning("Chưa chọn đội quân", "Chưa chọn đội quân nào — hãy tick ít nhất 1 đội trong danh sách.")
            return
        self.btn_tp_train_now.configure(state="disabled")

        def _work() -> None:
            try:
                res = sess.manual_train_morale()

                def _ok() -> None:
                    self.btn_tp_train_now.configure(state="normal")
                    if self.current_session is not sess:
                        return
                    self._current_state = res["state"]
                    self._render_overview_and_armies()
                    self._render_logs_now()
                    started = res.get("started") or []
                    if started:
                        messagebox.showinfo("Luyện sĩ khí", f"Đã bắt đầu luyện sĩ khí cho {len(started)} đội.")
                    else:
                        messagebox.showinfo("Luyện sĩ khí", "Không có đội nào được gửi luyện (xem nhật ký Thảo Phạt).")

                self.after(0, _ok)
            except (ValueError, GatewayError) as exc:
                def _err(m=str(exc)) -> None:
                    self.btn_tp_train_now.configure(state="normal")
                    messagebox.showerror("Lỗi luyện sĩ khí", m)

                self.after(0, _err)

        threading.Thread(target=_work, daemon=True).start()

    def _render_craft_views(self) -> None:
        if not self.current_session:
            return
        prof = self.current_session.profile
        cp = prof.craft
        cid = self._selected_craft_city_id
        city_state = self._state_by_city.get(cid)
        if city_state is None and self._current_state and str((self._current_state.get("city") or {}).get("id") or "") == cid:
            city_state = self._current_state
        city_state = city_state or {}
        res_map = city_state.get("resources") or {}
        if res_map:
            self.lbl_craft_res.config(
                text=(
                    f"Lương {int(res_map.get('grain', 0)):,} | Gỗ {int(res_map.get('wood', 0)):,} | "
                    f"Đá {int(res_map.get('stone', 0)):,} | KL {int(res_map.get('iron', 0)):,} | "
                    f"Vàng {int(res_map.get('gold', 0)):,}"
                )
            )
        else:
            self.lbl_craft_res.config(text="")

        rem_by_cmd = {
            str(j.get("command") or ""): j.get("remaining_s")
            for j in (city_state.get("craft_jobs") or [])
            if j.get("command")
        }
        self._craft_ws_commands.clear()
        self.craft_ws_tree.delete(*self.craft_ws_tree.get_children(""))
        for w in city_state.get("workshops") or []:
            copy_num = int(w.get("copy") or 1)
            job = w.get("active_job")
            iid = f"ws:{w['type']}:{copy_num}"
            if w.get("blocked_reason"):
                st_txt = f"🔒 {w['blocked_reason']}"
            elif job:
                cmd = str(job.get("command") or "")
                if cmd:
                    self._craft_ws_commands[iid] = cmd
                rem_s = rem_by_cmd.get(cmd)
                rem_part = f" (còn {int(round(float(rem_s)))}s)" if rem_s is not None else ""
                st_txt = f"🔥 Đang chế {int(job.get('amount') or 0):,} × {job.get('label') or job.get('item')}{rem_part}"
            else:
                st_txt = "✅ Rảnh"
            copy_lbl = f"Lô #{copy_num}" if copy_num >= 101 else f"#{copy_num}"
            self.craft_ws_tree.insert(
                "",
                "end",
                iid=iid,
                text=str(w.get("label") or w["type"]),
                values=(
                    copy_lbl,
                    f"Lv.{int(w.get('level') or 0)}",
                    f"{int(w.get('max_batch') or 0):,}",
                    f"+{int(w.get('speed_bonus') or 0)}%",
                    st_txt,
                ),
            )

        self.craft_tree.delete(*self.craft_tree.get_children(""))
        if not cid:
            return
        ccfg = cp.cities.get(cid)
        if ccfg is None:
            known = {c["id"]: c["title"] for c in self._known_cities()}
            if cid not in known:
                return
            ccfg = CraftCityConfig(enabled=False, name=known[cid], plans=merge_city_craft_plans([]))
            cp.cities[cid] = ccfg
        ccfg.plans = merge_city_craft_plans(ccfg.plans)
        self.var_craft_city_enabled.set(bool(ccfg.enabled))

        gear_st_map = {str(g.get("id") or ""): g for g in (city_state.get("gear_status") or [])}
        for ws_type, items in group_craft_plans_by_workshop(ccfg.plans):
            grp_iid = f"craftgrp:{ws_type}"
            self.craft_tree.insert(
                "",
                "end",
                iid=grp_iid,
                text=f"🏭 {WORKSHOP_LABELS.get(ws_type, ws_type)}",
                open=True,
                tags=("group",),
            )
            for p in items:
                spec = GEAR_CATALOG.get(p.gear_id) or {}
                tier_lbl = "Lõi" if spec.get("type") == "core" else GEAR_TIER_ROMAN[max(0, int(spec.get("tier") or 1) - 1)]
                st = gear_st_map.get(p.gear_id)
                stock = int(st.get("stock") or 0) if st else 0
                crafting = int(st.get("crafting") or 0) if st else 0
                unlocked = bool(st.get("unlocked")) if st else False
                if st:
                    unlock_txt = (
                        "✅ Đã mở"
                        if unlocked
                        else f"🔒 Xưởng Lv.{st['required']}"
                        + (f" · KK Lv.{st['research_required']}" if st.get("research_required") else "")
                    )
                else:
                    unlock_txt = "—"
                tgt_txt = "0 (liên tục)" if p.target_count == 0 else f"{p.target_count:,}"
                tag = ()
                if p.target_count > 0 and (stock + crafting) >= p.target_count:
                    tag = ("done",)
                elif st and not unlocked:
                    tag = ("locked",)
                self.craft_tree.insert(
                    grp_iid,
                    "end",
                    iid=f"gear:{p.gear_id}",
                    text=f"{p.label} ({tier_lbl})",
                    values=(unlock_txt, f"{stock:,}", f"{crafting:,}", tgt_txt, "☑" if p.enabled else "☐"),
                    tags=tag,
                )

    def _on_craft_city_changed(self) -> None:
        if self._syncing_ui or not self.current_session:
            return
        self._save_ui_to_profile()
        cid = self.cb_craft_city.get_key().strip()
        if cid:
            self._selected_craft_city_id = cid
            self._render_craft_views()
            if self.current_session.logged_in and not self.current_session.session_expired:
                self._sync_craft_async(cid)

    def _on_craft_city_enabled_toggle(self) -> None:
        if self._syncing_ui or not self.current_session or not self._selected_craft_city_id:
            return
        ccfg = self.current_session.profile.craft.cities.get(self._selected_craft_city_id)
        if ccfg is not None:
            ccfg.enabled = bool(self.var_craft_city_enabled.get())
            self._schedule_auto_save()

    def _on_craft_tree_click(self, event) -> None:
        if not self.current_session or not self._selected_craft_city_id:
            return
        iid = self.craft_tree.identify_row(event.y)
        col = self.craft_tree.identify_column(event.x)
        if not iid or not iid.startswith("gear:"):
            return
        gid = iid[5:]
        ccfg = self.current_session.profile.craft.cities.get(self._selected_craft_city_id)
        if ccfg is None:
            return
        plan = next((p for p in ccfg.plans if p.gear_id == gid), None)
        if plan is None:
            return
        if col == "#5":
            plan.enabled = not plan.enabled
            self.current_session.save_profile()
            self._render_craft_views()
        else:
            self.var_craft_target.set(str(plan.target_count))

    def _apply_craft_target_selected(self) -> None:
        if not self.current_session or not self._selected_craft_city_id:
            return
        sel = self.craft_tree.selection()
        if not sel or not sel[0].startswith("gear:"):
            return
        gid = sel[0][5:]
        try:
            val = max(0, int(self.var_craft_target.get().strip() or "0"))
        except ValueError:
            messagebox.showwarning("Giá trị không hợp lệ", "Mục tiêu phải là số nguyên >= 0 (0 = chế liên tục).")
            return
        ccfg = self.current_session.profile.craft.cities.get(self._selected_craft_city_id)
        if ccfg is None:
            return
        plan = next((p for p in ccfg.plans if p.gear_id == gid), None)
        if plan is None:
            return
        plan.target_count = val
        self.current_session.save_profile()
        self._render_craft_views()

    def _move_craft_selected(self, delta: int) -> None:
        if not self.current_session or not self._selected_craft_city_id:
            return
        sel = self.craft_tree.selection()
        if not sel or not sel[0].startswith("gear:"):
            return
        gid = sel[0][5:]
        ws_key = (GEAR_CATALOG.get(gid) or {}).get("workshop", "")
        if ws_key not in WORKSHOP_CATALOG:
            return
        ccfg = self.current_session.profile.craft.cities.get(self._selected_craft_city_id)
        if ccfg is None:
            return
        idxs = [i for i, p in enumerate(ccfg.plans) if p.workshop == ws_key]
        pos = next((k for k, i in enumerate(idxs) if ccfg.plans[i].gear_id == gid), -1)
        tgt = pos + delta
        if pos < 0 or tgt < 0 or tgt >= len(idxs):
            return
        i_a, i_b = idxs[pos], idxs[tgt]
        ccfg.plans[i_a], ccfg.plans[i_b] = ccfg.plans[i_b], ccfg.plans[i_a]
        self.current_session.save_profile()
        self._render_craft_views()
        self.craft_tree.selection_set(f"gear:{gid}")

    def _sync_craft_async(self, city_id: str = "") -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return

        def _work() -> None:
            try:
                res = sess.sync_city_craft(city_id=city_id or None)

                def _ok() -> None:
                    if self.current_session is not sess:
                        return
                    self._selected_craft_city_id = res["city_id"]
                    self._current_state = res["state"]
                    self._state_by_city[res["city_id"]] = res["state"]
                    self._sync_profile_to_ui()

                self.after(0, _ok)
            except GatewayError as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Lỗi tải xưởng quân giới", m))

        threading.Thread(target=_work, daemon=True).start()

    def _on_craft_manual_selected(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        sel = self.craft_tree.selection()
        if not sel or not sel[0].startswith("gear:"):
            messagebox.showwarning("Chưa chọn quân giới", "Hãy chọn một loại quân giới trong bảng trước.")
            return
        gid = sel[0][5:]
        try:
            qty = int(self.var_craft_manual_qty.get().strip() or "0")
        except ValueError:
            messagebox.showwarning("Số lượng không hợp lệ", "Vui lòng nhập số lượng nguyên > 0.")
            return
        if qty <= 0:
            messagebox.showwarning("Số lượng không hợp lệ", "Số lượng chế tạo phải > 0.")
            return
        cid = self._selected_craft_city_id

        def _work() -> None:
            try:
                res = sess.manual_craft_gear(gid, qty, city_id=cid or None)

                def _ok() -> None:
                    if self.current_session is not sess:
                        return
                    self._current_state = res["state"]
                    if res["state"].get("city", {}).get("id"):
                        self._state_by_city[res["state"]["city"]["id"]] = res["state"]
                    self._render_craft_views()
                    self._render_logs_now()
                    messagebox.showinfo(
                        "Chế tạo quân giới",
                        f"Đã gửi lệnh chế {res['crafted']['quantity']:,} × {res['crafted']['label']}.",
                    )

                self.after(0, _ok)
            except (ValueError, GatewayError) as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Lỗi chế tạo", m))

        threading.Thread(target=_work, daemon=True).start()

    def _on_craft_cancel_selected(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        sel = self.craft_ws_tree.selection()
        if not sel:
            messagebox.showwarning("Chưa chọn xưởng", "Hãy chọn một xưởng đang chế tạo cần hủy.")
            return
        cmd = self._craft_ws_commands.get(sel[0], "")
        if not cmd:
            messagebox.showinfo("Không có mẻ chế", "Xưởng đã chọn hiện không có mẻ chế tạo nào để hủy.")
            return
        if not messagebox.askyesno(
            "Xác nhận hủy chế tạo",
            "Bạn chắc chắn muốn hủy mẻ chế tạo này?\nTài nguyên đã tiêu hao sẽ KHÔNG được hoàn trả.",
        ):
            return
        cid = self._selected_craft_city_id

        def _work() -> None:
            try:
                res = sess.manual_cancel_craft(cmd, city_id=cid or None)

                def _ok() -> None:
                    if self.current_session is not sess:
                        return
                    self._current_state = res["state"]
                    if res["state"].get("city", {}).get("id"):
                        self._state_by_city[res["state"]["city"]["id"]] = res["state"]
                    self._render_craft_views()
                    self._render_logs_now()

                self.after(0, _ok)
            except (ValueError, GatewayError) as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Lỗi hủy chế tạo", m))

        threading.Thread(target=_work, daemon=True).start()

    def _update_toggle_buttons(self) -> None:
        if not self.current_session:
            return
        tasks = self.current_session.engine.snapshot_statuses(
            ["building", "research", "craft", "thaophat", "binhman", "goiman", "battle", "arena"]
        )
        mapping = (
            ("building", self.btn_tgl_bld, "Xây dựng"),
            ("research", self.btn_tgl_res, "Nghiên cứu"),
            ("craft", self.btn_tgl_craft, "Quân giới"),
            ("thaophat", self.btn_tgl_tp, "Thảo phạt"),
            ("binhman", self.btn_tgl_bm, "Bình Man"),
            ("goiman", self.btn_tgl_gm, "Gọi Man"),
            ("battle", self.btn_tgl_battle, "Giám sát"),
            ("arena", self.btn_tgl_arena, "Lôi đài"),
        )
        for tid, btn, lbl in mapping:
            running = bool(tasks.get(tid, {}).get("running"))
            btn.configure(
                text=f"⏹️ Dừng {lbl}" if running else f"▶️ Bắt đầu {lbl}",
                style="Danger.TButton" if running else "Success.TButton",
            )
        if self.current_session.session_expired:
            self.lbl_ws_status.config(text="🟠 Hết hạn phiên", fg="#f59e0b")
            if self.dashboard_view.winfo_ismapped() and not self.btn_relogin.winfo_ismapped():
                self.btn_relogin.pack(side="right", padx=4, pady=6)
        elif self.current_session.logged_in:
            summ = self.current_session.to_summary()
            exp_txt = f" · Hết hạn {summ['session_expires_label']}" if summ.get("session_expires_label") else ""
            uid = summ.get("user_id") or self.current_session.entry.username
            self.lbl_ws_status.config(text=f"🟢 Online: {uid}{exp_txt}", fg="#4ade80")
            self.btn_relogin.pack_forget()

    def _on_relogin_click(self) -> None:
        if not self.current_session:
            return
        self._show_login_view()

    def _on_renew_session(self) -> None:
        sess = self.current_session
        if not sess:
            return
        self.btn_renew_session.configure(state="disabled")

        def _work() -> None:
            try:
                sess.renew_session(force_reenter=True, reason="thủ công")

                def _ok() -> None:
                    self.btn_renew_session.configure(state="normal")
                    if self.current_session is not sess:
                        return
                    self._update_toggle_buttons()
                    self._refresh_sidebar()
                    self._render_logs_now()
                    messagebox.showinfo("Gia hạn phiên", "Đã gia hạn phiên thành công!")

                try:
                    self.after(0, _ok)
                except tk.TclError:
                    pass
            except (LoginError, GatewayError) as exc:
                def _err(m=str(exc)) -> None:
                    self.btn_renew_session.configure(state="normal")
                    if self.current_session is not sess:
                        return
                    self._update_toggle_buttons()
                    self._refresh_sidebar()
                    messagebox.showerror("Không gia hạn được phiên", m)

                try:
                    self.after(0, _err)
                except tk.TclError:
                    pass

        threading.Thread(target=_work, daemon=True).start()

    def _toggle_task(self, task_id: str) -> None:
        if not self.current_session:
            return
        running = bool(self.current_session.engine.snapshot_statuses([task_id]).get(task_id, {}).get("running"))
        try:
            if running:
                self.current_session.stop_task(task_id)
            else:
                self._save_ui_to_profile()
                self.current_session.start_task(task_id)
            self._update_toggle_buttons()
            self._refresh_sidebar()
        except (ValueError, GatewayError) as exc:
            lbl = TASK_LABELS.get(task_id, task_id)
            messagebox.showerror(f"Không thao tác được {lbl}", str(exc))

    def _set_browser_ui_state(self, running: bool, status_text: str = "") -> None:
        self._browser_running = running
        self.btn_browser_login.config(state="disabled" if running else "normal")
        self.btn_browser_cancel.config(state="normal" if running else "disabled")
        if status_text:
            self.lbl_login_status.config(text=status_text)

    def _on_browser_login(self) -> None:
        if self._browser_running:
            return
        username = self.var_user.get().strip()
        server_id = (self.var_server.get().strip() or "S1").upper()
        proxy = self.var_proxy.get().strip()
        cancel_ev = threading.Event()
        self._browser_cancel = cancel_ev
        self._set_browser_ui_state(True, "Đang mở trình duyệt...")

        def _status(msg: str) -> None:
            try:
                self.after(0, lambda m=msg: self.lbl_login_status.config(text=m))
            except tk.TclError:
                pass

        def _work() -> None:
            is_ephemeral = not username
            pdir = (
                browser_profile_dir(username, server_id, base=self.manager.base_dir)
                if username
                else ephemeral_browser_profile_dir(server_id, base=self.manager.base_dir)
            )
            try:
                res = login_via_browser(
                    server_id=server_id,
                    expected_username=username,
                    profile_dir=pdir,
                    proxy=proxy,
                    cancel_event=cancel_ev,
                    on_status=_status,
                )
                resolved_user = res.session_info.login or username or res.session_info.user_id
                sess = self.manager.upsert_account(resolved_user, server_id, proxy=proxy)
                sess.login(cookie=res.cookie_header)

                def _ok() -> None:
                    self._browser_cancel = None
                    self._adding_new = False
                    self.current_session = sess
                    self._set_browser_ui_state(False, "")
                    self._refresh_sidebar()
                    self._show_dashboard_view()
                    self._on_refresh_all()

                self.after(0, _ok)
            except BrowserLoginCancelledError as exc:
                self.after(0, lambda m=str(exc): self._finish_browser_error(m, show_dialog=False))
            except (TurnstileRequiredError, LoginError, ValueError, OSError) as exc:
                self.after(0, lambda m=str(exc): self._finish_browser_error(m, show_dialog=True))
            except Exception as exc:
                self.after(0, lambda m=f"Lỗi không mong đợi: {exc}": self._finish_browser_error(m, show_dialog=True))
            finally:
                if is_ephemeral:
                    shutil.rmtree(pdir, ignore_errors=True)

        threading.Thread(target=_work, name="dthienha-gui-browser-login", daemon=True).start()

    def _finish_browser_error(self, message: str, *, show_dialog: bool) -> None:
        self._browser_cancel = None
        self._set_browser_ui_state(False, message)
        if show_dialog:
            messagebox.showerror("Đăng nhập trình duyệt thất bại", message)

    def _on_browser_cancel(self) -> None:
        if self._browser_cancel is not None:
            self._browser_cancel.set()
            self.lbl_login_status.config(text="Đang hủy đăng nhập trình duyệt...")

    def _on_save_account_only(self) -> None:
        user = self.var_user.get().strip()
        if not user:
            messagebox.showwarning("Thiếu thông tin", "Vui lòng nhập tên tài khoản.")
            return
        sess = self.manager.upsert_account(user, self.var_server.get().strip() or "S1", proxy=self.var_proxy.get().strip())
        self._adding_new = False
        self.current_session = sess
        self._refresh_sidebar()
        self.lbl_login_status.config(text=f"Đã lưu tài khoản {sess.key}.")

    def _on_delete_account(self) -> None:
        if not self.current_session:
            return
        if not messagebox.askyesno("Xác nhận", f"Xóa tài khoản '{self.current_session.key}'?"):
            return
        self.manager.remove_account(self.current_session.key)
        self.current_session = None
        self._adding_new = True
        self._refresh_sidebar()
        self._show_login_view()

    def _on_login(self) -> None:
        try:
            sess = self.manager.upsert_account(
                self.var_user.get().strip(),
                self.var_server.get().strip() or "S1",
                proxy=self.var_proxy.get().strip(),
            )
            sess.login(cookie=self.var_cookie.get(), connect_url=self.var_connect.get())
            self._adding_new = False
            self.current_session = sess
            self._refresh_sidebar()
            self._show_dashboard_view()
            self._on_refresh_all()
        except (TurnstileRequiredError, LoginError, ValueError) as exc:
            messagebox.showerror("Đăng nhập thất bại", str(exc))

    def _on_logout(self) -> None:
        if self.current_session:
            self.current_session.logout()
            self._current_state = None
            self._state_by_city.clear()
            self.var_cookie.set("")
            self._refresh_sidebar()
            self._show_login_view()

    def _clear_logs(self, channel: Optional[str]) -> None:
        if not self.current_session:
            return
        self.current_session.clear_logs(channel=channel)
        self._render_logs_now()

    def _write_log_widget(self, widget: scrolledtext.ScrolledText, text: str) -> None:
        widget.config(state="normal")
        widget.delete("1.0", tk.END)
        widget.insert(tk.END, text)
        widget.see(tk.END)
        widget.config(state="disabled")

    def _render_logs_now(self) -> None:
        if not self.current_session:
            return
        ch = self.cb_log_channel.get_key() or None
        logs = self.current_session.get_logs(channel=ch, limit=150)
        text = "\n".join(f"[{l['ts']}] [{LOG_CHANNEL_LABELS.get(l['channel'], l['channel'])}] {l['message']}" for l in logs)
        self._write_log_widget(self.txt_logs, text)

        tp_logs = self.current_session.get_logs(channel="thaophat", limit=150)
        tp_text = "\n".join(f"[{l['ts']}] {l['message']}" for l in tp_logs)
        self._write_log_widget(self.txt_tp_logs, tp_text)

        bm_logs = self.current_session.get_logs(channel="binhman", limit=150)
        bm_text = "\n".join(f"[{l['ts']}] {l['message']}" for l in bm_logs)
        self._write_log_widget(self.txt_bm_logs, bm_text)

        gm_logs = self.current_session.get_logs(channel="goiman", limit=150)
        gm_text = "\n".join(f"[{l['ts']}] {l['message']}" for l in gm_logs)
        self._write_log_widget(self.txt_gm_logs, gm_text)

        bt_logs = self.current_session.get_logs(channel="battle", limit=150)
        bt_text = "\n".join(f"[{l['ts']}] {l['message']}" for l in bt_logs)
        self._write_log_widget(self.txt_bt_logs, bt_text)

        ar_logs = self.current_session.get_logs(channel="arena", limit=150)
        ar_text = "\n".join(f"[{l['ts']}] {l['message']}" for l in ar_logs)
        self._write_log_widget(self.txt_arena_logs, ar_text)

    def _update_arena_total_label(self) -> None:
        total = 0
        for v in self._ar_count_vars.values():
            try:
                total += max(0, int(v.get() or 0))
            except (tk.TclError, ValueError):
                pass
        bad = total <= 0 or total > ARENA_MAX_TROOPS
        color = "#f87171" if bad else "#4ade80"
        self.lbl_ar_total.config(text=f"Tổng quân: {total:,} / {ARENA_MAX_TROOPS:,}", fg=color)

    def _on_arena_fill_kind(self, kind: str) -> None:
        others = 0
        for k, v in self._ar_count_vars.items():
            if k == kind:
                continue
            try:
                others += max(0, int(v.get() or 0))
            except (tk.TclError, ValueError):
                pass
        self._ar_count_vars[kind].set(max(0, ARENA_MAX_TROOPS - others))
        self._update_arena_total_label()
        self._schedule_auto_save()

    def _on_arena_clear_troops(self) -> None:
        for v in self._ar_count_vars.values():
            v.set(0)
        self._update_arena_total_label()
        self._schedule_auto_save()

    def _sync_arena_officer_combos(self) -> None:
        if not self.current_session:
            return
        ap = self.current_session.profile.arena
        ad = self._arena_data or {}

        def _opts(items: list[dict], saved_id: str, saved_name: str, placeholder: str) -> dict[str, str]:
            out: dict[str, str] = {"": placeholder}
            for o in items:
                oid = str(o.get("id") or "")
                out[oid] = f"{o.get('title')} (Lv.{o.get('level')}, HP {o.get('hp')})"
            if saved_id and saved_id not in out:
                out[saved_id] = f"{saved_name or saved_id} (đang bận / đã chọn)"
            return out

        self.cb_ar_warrior.set_options(_opts(ad.get("warriors") or [], ap.warrior_id, ap.warrior_name, "-- Chọn Võ tướng --"), selected_key=ap.warrior_id)
        self.cb_ar_scholar.set_options(_opts(ad.get("scholars") or [], ap.scholar_id, ap.scholar_name, "-- Chọn Quan văn --"), selected_key=ap.scholar_id)

    def _render_arena_snapshot(self, data: dict) -> None:
        self._arena_data = data
        reg_txt = "Đã đăng ký" if data.get("registered") else "Chưa đăng ký"
        if data.get("registered") and data.get("mine"):
            synced = "Đã đồng bộ" if data["mine"].get("lineup_synced") else "Chưa khớp hồ sơ"
            reg_txt = f"Đã đăng ký ({synced})"
        self.lbl_ar_status.config(
            text=f"{data.get('phase_label', '')} | Khai đấu: {data.get('start_label') or '—'} | {data.get('count', 0)}/{data.get('max_players', 32)} | {reg_txt}"
        )
        lv = data.get("live")
        if lv:
            po = lv.get("planned_order")
            extra = (
                f" | vs {po['foe_title']} (địch: {po['foe_formation_label']}) → {po['formation_label']} ({po['matchup_label']}) · {po['action_label']}"
                if po
                else ""
            )
            self.lbl_ar_live.config(text=f"🔴 {lv.get('status_label')} · Vòng {lv.get('wave')} · Hiệp {lv.get('turn')}/{lv.get('max_rounds')}{extra}")
        else:
            self.lbl_ar_live.config(text="")
        self._sync_arena_officer_combos()

    def _on_arena_city_change(self) -> None:
        self._schedule_auto_save()
        self._refresh_arena_async()

    def _refresh_arena_async(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        cid = self.cb_ar_city.get_key().strip() or None

        def _work() -> None:
            try:
                data = sess.inspect_arena(city_id=cid)

                def _ok() -> None:
                    if self.current_session is not sess:
                        return
                    self._render_arena_snapshot(data)

                self.after(0, _ok)
            except GatewayError:
                pass

        threading.Thread(target=_work, daemon=True).start()

    def _on_arena_join(self) -> None:
        self._save_ui_to_profile()
        sess = self.current_session
        if not sess or not sess.logged_in:
            return

        def _work() -> None:
            try:
                res = sess.manual_arena_join()
                self.after(0, lambda: (self._render_arena_snapshot(res["arena"]), self._render_logs_now(), messagebox.showinfo("Lôi Đài", "Đã đăng ký Lôi Đài thành công!")))
            except (ValueError, GatewayError) as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Không đăng ký được", m))

        threading.Thread(target=_work, daemon=True).start()

    def _on_arena_save(self) -> None:
        self._save_ui_to_profile()
        sess = self.current_session
        if not sess or not sess.logged_in:
            return

        def _work() -> None:
            try:
                res = sess.manual_arena_save_lineup()
                self.after(0, lambda: (self._render_arena_snapshot(res["arena"]), self._render_logs_now(), messagebox.showinfo("Lôi Đài", "Đã lưu biên chế Lôi Đài!")))
            except (ValueError, GatewayError) as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Không lưu được biên chế", m))

        threading.Thread(target=_work, daemon=True).start()

    def _on_arena_withdraw(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        if not messagebox.askyesno("Xác nhận", "Rút đăng ký giải Lôi Đài hiện tại?"):
            return

        def _work() -> None:
            try:
                res = sess.manual_arena_withdraw()
                self.after(0, lambda: (self._render_arena_snapshot(res["arena"]), self._render_logs_now(), messagebox.showinfo("Lôi Đài", "Đã rút đăng ký Lôi Đài.")))
            except (ValueError, GatewayError) as exc:
                self.after(0, lambda m=str(exc): messagebox.showerror("Không rút đăng ký được", m))

        threading.Thread(target=_work, daemon=True).start()

    def _on_bt_run_selected(self) -> None:
        self._selected_battle_run_id = self.cb_bt_run.get_key()
        self._refresh_battle_async()

    def _refresh_battle_async(self) -> None:
        sess = self.current_session
        if not sess or not sess.logged_in:
            return
        wanted = self._selected_battle_run_id or None

        def _work() -> None:
            try:
                data = sess.inspect_battles(run_id=wanted)

                def _ok() -> None:
                    if self.current_session is not sess:
                        return
                    self._render_battle_snapshot(data)

                self.after(0, _ok)
            except GatewayError:
                pass

        threading.Thread(target=_work, daemon=True).start()

    def _render_battle_snapshot(self, data: dict) -> None:
        self.bt_allies_tree.delete(*self.bt_allies_tree.get_children(""))
        self.bt_foes_tree.delete(*self.bt_foes_tree.get_children(""))
        runs = data.get("runs") or []
        if not runs:
            self.cb_bt_run.set_options({"": "Chưa có trận"}, selected_key="")
            self._selected_battle_run_id = ""
            self.lbl_bt_status.config(text="Chưa có trận")
            return
        opts = {
            str(r["run_id"]): f"{r['camp_title']} · Ải {r['level']} ({r['phase_label']})"
            for r in runs
        }
        sel_data = data.get("selected") or {}
        active_id = str(sel_data.get("run_id") or runs[0]["run_id"])
        self._selected_battle_run_id = active_id
        self.cb_bt_run.set_options(opts, selected_key=active_id)
        rem = sel_data.get("remaining_seconds")
        rem_txt = f" · Còn {rem}s" if rem is not None else ""
        self.lbl_bt_status.config(text=f"Hiệp {sel_data.get('round') or '-'} · {sel_data.get('phase_label', '')}{rem_txt}")

        for a in sel_data.get("allies") or []:
            self.bt_allies_tree.insert(
                "",
                "end",
                text=str(a.get("title") or a.get("id")),
                values=(
                    f"{a.get('troops', 0):,}",
                    a.get("morale", 0),
                    a.get("planned_formation_label", "—"),
                    a.get("tactic_label", "—"),
                    a.get("target_title", "—"),
                    a.get("matchup_label", "—"),
                ),
            )
        for f in sel_data.get("foes") or []:
            self.bt_foes_tree.insert(
                "",
                "end",
                text=str(f.get("title") or f.get("id")),
                values=(
                    f"{f.get('troops', 0):,}",
                    f.get("morale", 0),
                    f.get("formation_label", "—"),
                    "Còn sống" if f.get("status") == "ready" else str(f.get("status") or "—"),
                ),
            )

    def _on_bt_manual_formation(self) -> None:
        if not self.current_session or not self._selected_battle_run_id:
            messagebox.showwarning("Chưa có trận", "Chưa có trận đấu nào được chọn.")
            return
        fmt = self.cb_bt_manual_fmt.get_key()
        try:
            self.current_session.manual_change_formation(self._selected_battle_run_id, fmt)
            self._refresh_battle_async()
        except (ValueError, GatewayError) as exc:
            messagebox.showerror("Không đổi trận được", str(exc))

    def _on_bt_retreat(self) -> None:
        if not self.current_session or not self._selected_battle_run_id:
            messagebox.showwarning("Chưa có trận", "Chưa có trận đấu nào được chọn.")
            return
        if not messagebox.askyesno("Xác nhận", "Gửi lệnh rút quân cho trận đang xem?"):
            return
        try:
            self.current_session.manual_retreat_battle(self._selected_battle_run_id)
            self._refresh_battle_async()
        except GatewayError as exc:
            messagebox.showerror("Không rút quân được", str(exc))

    def _poll_ui(self) -> None:
        accounts = self.manager.list_accounts()
        sig = tuple((a["key"], bool(a["logged_in"]), bool(a.get("session_expired"))) for a in accounts)
        if sig != self._last_sidebar_sig:
            self._last_sidebar_sig = sig
            self._refresh_sidebar()
        if self.current_session and self.current_session.logged_in:
            in_dashboard = bool(self.dashboard_view.winfo_ismapped())
            if in_dashboard:
                self._update_toggle_buttons()
                self._render_logs_now()
                if not self.current_session.session_expired:
                    try:
                        cur_tab = self.notebook.tab(self.notebook.select(), "text")
                        if "Chiến Trường" in cur_tab:
                            self._refresh_battle_async()
                        elif "Lôi Đài" in cur_tab:
                            self._refresh_arena_async()
                    except tk.TclError:
                        pass
        self.after(3000, self._poll_ui)

    def _on_close(self) -> None:
        if self._browser_cancel is not None:
            self._browser_cancel.set()
        self.manager.stop_all()
        self.destroy()


def main() -> int:
    app = DThienHaApp()
    app.mainloop()
    return 0
