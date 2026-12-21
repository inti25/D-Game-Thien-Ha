"""Giao diện Desktop (Tkinter) cho Auto D-Game: Thiên Hạ."""

import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
from typing import Optional

from .auth import LoginError, TurnstileRequiredError
from .catalog import BUILDING_LABELS, CAMPAIGN_CATALOG, FORMATIONS, TACTICS, TECH_LABELS
from .gateway import GatewayError
from .profile import BuildingCityConfig, BuildingPlan, TechPlan
from .runtime import AccountSession, WorkspaceManager


class DThienHaApp(tk.Tk):
    def __init__(self, manager: Optional[WorkspaceManager] = None):
        super().__init__()
        self.title("Auto D-Game: Thiên Hạ")
        self.geometry("920x660")
        self.manager = manager or WorkspaceManager()
        self.current_session: Optional[AccountSession] = None

        self._build_ui()
        self._load_existing_account()
        self.after(1500, self._poll_logs)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        top = ttk.LabelFrame(self, text="Tài khoản & Phiên đăng nhập", padding=8)
        top.pack(fill="x", padx=10, pady=8)

        ttk.Label(top, text="Tài khoản:").grid(row=0, column=0, sticky="w")
        self.var_user = tk.StringVar(value="quilia")
        ttk.Entry(top, textvariable=self.var_user, width=18).grid(row=0, column=1, padx=4)

        ttk.Label(top, text="Server:").grid(row=0, column=2, sticky="w")
        self.var_server = tk.StringVar(value="S1")
        ttk.Entry(top, textvariable=self.var_server, width=8).grid(row=0, column=3, padx=4)

        ttk.Label(top, text="Proxy:").grid(row=0, column=4, sticky="w")
        self.var_proxy = tk.StringVar()
        ttk.Entry(top, textvariable=self.var_proxy, width=24).grid(row=0, column=5, padx=4)

        ttk.Label(top, text="Cookie:").grid(row=1, column=0, sticky="w", pady=4)
        self.var_cookie = tk.StringVar()
        ttk.Entry(top, textvariable=self.var_cookie, width=60).grid(row=1, column=1, columnspan=5, sticky="ew", padx=4, pady=4)

        ttk.Label(top, text="Connect URL:").grid(row=2, column=0, sticky="w")
        self.var_connect = tk.StringVar()
        ttk.Entry(top, textvariable=self.var_connect, width=60).grid(row=2, column=1, columnspan=5, sticky="ew", padx=4)

        btns = ttk.Frame(top)
        btns.grid(row=3, column=0, columnspan=6, sticky="w", pady=6)
        ttk.Button(btns, text="Đăng nhập", command=self._on_login).pack(side="left", padx=4)
        ttk.Button(btns, text="Tải trạng thái", command=self._on_refresh_state).pack(side="left", padx=4)
        ttk.Button(btns, text="Đăng xuất", command=self._on_logout).pack(side="left", padx=4)
        self.lbl_status = ttk.Label(btns, text="Chưa đăng nhập")
        self.lbl_status.pack(side="left", padx=12)

        top.columnconfigure(5, weight=1)

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=4)

        self._build_tab_building(nb)
        self._build_tab_research(nb)
        self._build_tab_thaophat(nb)
        self._build_tab_logs(nb)

    def _build_tab_building(self, nb: ttk.Notebook) -> None:
        frame = ttk.Frame(nb, padding=10)
        nb.add(frame, text="Xây dựng")

        self.var_bld_city = tk.StringVar()
        self.var_bld_even = tk.BooleanVar(value=False)
        self.var_bld_queue = tk.BooleanVar(value=True)
        self.var_bld_type = tk.StringVar(value=next(iter(BUILDING_LABELS.keys())))
        self.var_bld_target = tk.IntVar(value=10)

        row1 = ttk.Frame(frame)
        row1.pack(fill="x", pady=4)
        ttk.Label(row1, text="ID thành:").pack(side="left")
        ttk.Entry(row1, textvariable=self.var_bld_city, width=18).pack(side="left", padx=6)
        ttk.Checkbutton(row1, text="Nâng đồng đều", variable=self.var_bld_even).pack(side="left", padx=8)
        ttk.Checkbutton(row1, text="Dùng hàng đợi", variable=self.var_bld_queue).pack(side="left", padx=8)

        row2 = ttk.Frame(frame)
        row2.pack(fill="x", pady=4)
        ttk.Combobox(row2, textvariable=self.var_bld_type, values=list(BUILDING_LABELS.keys()), width=20, state="readonly").pack(side="left", padx=4)
        ttk.Label(row2, text="Cấp đích:").pack(side="left")
        ttk.Spinbox(row2, from_=1, to=35, textvariable=self.var_bld_target, width=6).pack(side="left", padx=4)
        ttk.Button(row2, text="Thêm", command=self._add_bld_plan).pack(side="left", padx=4)
        ttk.Button(row2, text="Xóa chọn", command=self._del_bld_plan).pack(side="left", padx=4)

        self.lst_bld = tk.Listbox(frame, height=8)
        self.lst_bld.pack(fill="both", expand=True, pady=6)

        ctrl = ttk.Frame(frame)
        ctrl.pack(fill="x")
        ttk.Button(ctrl, text="Bắt đầu Xây dựng", command=lambda: self._start_task("building")).pack(side="left", padx=4)
        ttk.Button(ctrl, text="Dừng Xây dựng", command=lambda: self._stop_task("building")).pack(side="left", padx=4)

    def _build_tab_research(self, nb: ttk.Notebook) -> None:
        frame = ttk.Frame(nb, padding=10)
        nb.add(frame, text="Nghiên cứu")

        self.var_res_city = tk.StringVar()
        self.var_res_even = tk.BooleanVar(value=False)
        self.var_res_queue = tk.BooleanVar(value=True)
        self.var_res_subj = tk.StringVar(value=next(iter(TECH_LABELS.keys())))
        self.var_res_target = tk.IntVar(value=10)

        row1 = ttk.Frame(frame)
        row1.pack(fill="x", pady=4)
        ttk.Label(row1, text="ID thành:").pack(side="left")
        ttk.Entry(row1, textvariable=self.var_res_city, width=18).pack(side="left", padx=6)
        ttk.Checkbutton(row1, text="Nghiên cứu đồng đều", variable=self.var_res_even).pack(side="left", padx=8)
        ttk.Checkbutton(row1, text="Dùng hàng đợi", variable=self.var_res_queue).pack(side="left", padx=8)

        row2 = ttk.Frame(frame)
        row2.pack(fill="x", pady=4)
        ttk.Combobox(row2, textvariable=self.var_res_subj, values=list(TECH_LABELS.keys()), width=24, state="readonly").pack(side="left", padx=4)
        ttk.Label(row2, text="Cấp đích:").pack(side="left")
        ttk.Spinbox(row2, from_=1, to=35, textvariable=self.var_res_target, width=6).pack(side="left", padx=4)
        ttk.Button(row2, text="Thêm", command=self._add_res_plan).pack(side="left", padx=4)
        ttk.Button(row2, text="Xóa chọn", command=self._del_res_plan).pack(side="left", padx=4)

        self.lst_res = tk.Listbox(frame, height=8)
        self.lst_res.pack(fill="both", expand=True, pady=6)

        ctrl = ttk.Frame(frame)
        ctrl.pack(fill="x")
        ttk.Button(ctrl, text="Bắt đầu Nghiên cứu", command=lambda: self._start_task("research")).pack(side="left", padx=4)
        ttk.Button(ctrl, text="Dừng Nghiên cứu", command=lambda: self._stop_task("research")).pack(side="left", padx=4)

    def _build_tab_thaophat(self, nb: ttk.Notebook) -> None:
        frame = ttk.Frame(nb, padding=10)
        nb.add(frame, text="Thảo phạt")

        self.var_tp_camp = tk.StringVar(value="grass-bandits")
        self.var_tp_mode = tk.StringVar(value="auto_next")
        self.var_tp_stage = tk.IntVar(value=1)
        self.var_tp_fmt = tk.StringVar(value="auto")
        self.var_tp_tac = tk.StringVar(value="auto")
        self.var_tp_train = tk.BooleanVar(value=False)

        grid = ttk.Frame(frame)
        grid.pack(fill="x", pady=6)
        ttk.Label(grid, text="Chiến dịch:").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Combobox(grid, textvariable=self.var_tp_camp, values=list(CAMPAIGN_CATALOG.keys()), state="readonly").grid(row=0, column=1, padx=6)
        ttk.Label(grid, text="Chế độ ải:").grid(row=0, column=2, sticky="w")
        ttk.Combobox(grid, textvariable=self.var_tp_mode, values=["auto_next", "repeat_cleared", "fixed"], state="readonly").grid(row=0, column=3, padx=6)
        ttk.Label(grid, text="Số ải:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Spinbox(grid, from_=1, to=500, textvariable=self.var_tp_stage, width=8).grid(row=1, column=1, sticky="w", padx=6)
        ttk.Label(grid, text="Trận hình:").grid(row=1, column=2, sticky="w")
        ttk.Combobox(grid, textvariable=self.var_tp_fmt, values=list(FORMATIONS.keys()), state="readonly").grid(row=1, column=3, padx=6)
        ttk.Label(grid, text="Lệnh:").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Combobox(grid, textvariable=self.var_tp_tac, values=list(TACTICS.keys()), state="readonly").grid(row=2, column=1, padx=6)
        ttk.Checkbutton(grid, text="Tự luyện sĩ khí", variable=self.var_tp_train).grid(row=2, column=2, columnspan=2, sticky="w")

        ctrl = ttk.Frame(frame)
        ctrl.pack(fill="x", pady=10)
        ttk.Button(ctrl, text="Bắt đầu Thảo phạt", command=lambda: self._start_task("thaophat")).pack(side="left", padx=4)
        ttk.Button(ctrl, text="Dừng Thảo phạt", command=lambda: self._stop_task("thaophat")).pack(side="left", padx=4)

    def _build_tab_logs(self, nb: ttk.Notebook) -> None:
        frame = ttk.Frame(nb, padding=8)
        nb.add(frame, text="Nhật ký")
        self.txt_logs = scrolledtext.ScrolledText(frame, state="disabled", height=18)
        self.txt_logs.pack(fill="both", expand=True)

    def _load_existing_account(self) -> None:
        if self.manager.registry.last_account:
            sess = self.manager.get_session(self.manager.registry.last_account)
            if sess:
                self.current_session = sess
                self.var_user.set(sess.entry.username)
                self.var_server.set(sess.entry.server_id)
                self.var_proxy.set(sess.entry.proxy)
                self._sync_profile_to_ui()

    def _sync_profile_to_ui(self) -> None:
        if not self.current_session:
            return
        prof = self.current_session.profile
        self.lst_bld.delete(0, tk.END)
        cid = next(iter(prof.building.cities.keys()), "")
        self.var_bld_city.set(cid)
        self.var_bld_even.set(prof.building.even_upgrade)
        self.var_bld_queue.set(prof.building.use_queue)
        if cid:
            for p in prof.building.cities[cid].plans:
                self.lst_bld.insert(tk.END, f"{p.type}:1 -> Lv.{p.target_level}")

        self.lst_res.delete(0, tk.END)
        self.var_res_city.set(prof.research.city_id)
        self.var_res_even.set(prof.research.even_research)
        self.var_res_queue.set(prof.research.use_queue)
        for p in prof.research.plans:
            self.lst_res.insert(tk.END, f"{p.subject} -> Lv.{p.target_level}")

        self.var_tp_camp.set(prof.thao_phat.camp_id)
        self.var_tp_mode.set(prof.thao_phat.stage_mode)
        self.var_tp_stage.set(prof.thao_phat.stage_level)
        self.var_tp_fmt.set(prof.thao_phat.formation)
        self.var_tp_tac.set(prof.thao_phat.tactic)
        self.var_tp_train.set(prof.thao_phat.auto_train_morale)

    def _save_ui_to_profile(self) -> None:
        if not self.current_session:
            return
        prof = self.current_session.profile
        cid = self.var_bld_city.get().strip() or "main"
        b_plans = []
        for idx in range(self.lst_bld.size()):
            line = self.lst_bld.get(idx)
            left, right = line.split(" -> Lv.")
            btype = left.split(":")[0].strip()
            b_plans.append(BuildingPlan(type=btype, copy=1, target_level=int(right.strip())))
        prof.building.even_upgrade = self.var_bld_even.get()
        prof.building.use_queue = self.var_bld_queue.get()
        prof.building.cities = {cid: BuildingCityConfig(enabled=True, plans=b_plans)}

        r_plans = []
        for idx in range(self.lst_res.size()):
            line = self.lst_res.get(idx)
            subj, right = line.split(" -> Lv.")
            r_plans.append(TechPlan(subject=subj.strip(), target_level=int(right.strip())))
        prof.research.city_id = self.var_res_city.get().strip()
        prof.research.even_research = self.var_res_even.get()
        prof.research.use_queue = self.var_res_queue.get()
        prof.research.plans = r_plans

        prof.thao_phat.camp_id = self.var_tp_camp.get()
        prof.thao_phat.stage_mode = self.var_tp_mode.get()
        prof.thao_phat.stage_level = int(self.var_tp_stage.get())
        prof.thao_phat.formation = self.var_tp_fmt.get()
        prof.thao_phat.tactic = self.var_tp_tac.get()
        prof.thao_phat.auto_train_morale = self.var_tp_train.get()
        self.current_session.save_profile(prof)

    def _add_bld_plan(self) -> None:
        self.lst_bld.insert(tk.END, f"{self.var_bld_type.get()}:1 -> Lv.{self.var_bld_target.get()}")

    def _del_bld_plan(self) -> None:
        for idx in reversed(self.lst_bld.curselection()):
            self.lst_bld.delete(idx)

    def _add_res_plan(self) -> None:
        self.lst_res.insert(tk.END, f"{self.var_res_subj.get()} -> Lv.{self.var_res_target.get()}")

    def _del_res_plan(self) -> None:
        for idx in reversed(self.lst_res.curselection()):
            self.lst_res.delete(idx)

    def _on_login(self) -> None:
        try:
            sess = self.manager.upsert_account(
                self.var_user.get().strip(),
                self.var_server.get().strip() or "S1",
                proxy=self.var_proxy.get().strip(),
            )
            info = sess.login(cookie=self.var_cookie.get(), connect_url=self.var_connect.get())
            self.current_session = sess
            self.lbl_status.config(text=f"Online: {info.login or info.user_id}")
            self._sync_profile_to_ui()
            self._on_refresh_state()
        except (TurnstileRequiredError, LoginError, ValueError) as exc:
            messagebox.showerror("Đăng nhập thất bại", str(exc))

    def _on_logout(self) -> None:
        if self.current_session:
            self.current_session.logout()
            self.lbl_status.config(text="Chưa đăng nhập")

    def _on_refresh_state(self) -> None:
        if not self.current_session:
            return
        try:
            summary = self.current_session.summarize_state()
            if not self.var_bld_city.get().strip():
                self.var_bld_city.set(summary["city"]["id"])
            if not self.var_res_city.get().strip():
                self.var_res_city.set(summary["city"]["id"])
        except GatewayError as exc:
            messagebox.showerror("Lỗi API", str(exc))

    def _start_task(self, task_id: str) -> None:
        if not self.current_session:
            messagebox.showwarning("Chưa đăng nhập", "Vui lòng đăng nhập trước.")
            return
        try:
            self._save_ui_to_profile()
            self.current_session.start_task(task_id)
        except (ValueError, GatewayError) as exc:
            messagebox.showerror("Không khởi chạy được", str(exc))

    def _stop_task(self, task_id: str) -> None:
        if self.current_session:
            self.current_session.stop_task(task_id)

    def _poll_logs(self) -> None:
        if self.current_session:
            logs = self.current_session.get_logs(limit=120)
            text = "\n".join(f"[{l['ts']}] [{l['channel']}] {l['message']}" for l in logs)
            self.txt_logs.config(state="normal")
            self.txt_logs.delete("1.0", tk.END)
            self.txt_logs.insert(tk.END, text)
            self.txt_logs.see(tk.END)
            self.txt_logs.config(state="disabled")
        self.after(2000, self._poll_logs)

    def _on_close(self) -> None:
        self.manager.stop_all()
        self.destroy()


def main() -> int:
    app = DThienHaApp()
    app.mainloop()
    return 0
