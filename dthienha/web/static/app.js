const $ = (id) => document.getElementById(id);

const state = {
  catalogs: {
    buildings: {},
    technologies: {},
    workshops: {},
    gears: {},
    gear_order: [],
    campaigns: {},
    stage_modes: {},
    formations: {},
    tactics: {},
    advisor_plans: {},
    speedup_modes: {},
    civic_aids: {},
    train_morale_goals: {},
    target_modes: {},
    battle_phases: {},
    arena_max_troops: 10000,
    arena_max_players: 32,
    arena_max_rounds: 10,
    arena_troop_kinds: {},
    arena_main_gear_type: {},
    arena_gears: {},
    arena_formations: {},
    arena_tactics: {},
    arena_default_plans: {},
    arena_advisor_plans: {},
    arena_sessions: {},
    arena_phases: {},
    arena_live_statuses: {},
    tasks: {},
    log_channels: {},
  },
  accounts: [],
  currentKey: "",
  addingNew: false,
  selectSeq: 0,
  profile: null,
  currentState: null,
  stateByCity: {},
  selectedBldCityId: "",
  selectedCraftCityId: "",
  craftSyncSeq: 0,
  craftSyncLoadingCityId: "",
  expandedBldGroups: new Set(),
  selectedBldKey: "", // "group:<type>" | "plan:<type>:<copy>"
  selectedBattleRunId: "",
  battleData: { runs: [], selected: null },
  arenaData: null,
  activeTab: "internal",
  logChannel: "",
  saveTimer: null,
  browserJobId: "",
  browserJobTargetKey: "",
  browserPollTimer: null,
  lastLogSig: "",
  ws: null,
  wsConnected: false,
  wsHasConnectedOnce: false,
  wsReconnectTimer: null,
  wsPingTimer: null,
  pendingSelfProfileUpdates: 0,
  pendingSelfProfileExpiresAt: 0,
  profileRevision: 0,
  profileSaveInFlight: false,
  profileSaveQueued: false,
  profileSaveQueuedSilent: true,
  profileSavePromise: null,
  pollTimer: null,
  auth: {
    auth_enabled: true,
    authenticated: false,
    username: "admin",
    password_from_env: false,
  },
};

function stopPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
  if (state.browserPollTimer) {
    clearInterval(state.browserPollTimer);
    state.browserPollTimer = null;
  }
  if (state.saveTimer) {
    clearTimeout(state.saveTimer);
    state.saveTimer = null;
  }
}

function disconnectWebSocket() {
  if (state.wsReconnectTimer) {
    clearTimeout(state.wsReconnectTimer);
    state.wsReconnectTimer = null;
  }
  if (state.wsPingTimer) {
    clearInterval(state.wsPingTimer);
    state.wsPingTimer = null;
  }
  const ws = state.ws;
  state.ws = null;
  state.wsConnected = false;
  if (ws) {
    try {
      ws.onclose = null;
      ws.onerror = null;
      ws.close();
    } catch {}
  }
  setWsPill(false);
}

function closePasswordModal() {
  $("admin-password-modal")?.classList.add("hidden");
  if ($("pwd-modal-error")) $("pwd-modal-error").textContent = "";
}

function openPasswordModal() {
  if ($("pwd-username")) $("pwd-username").value = state.auth.username || "admin";
  if ($("pwd-current")) $("pwd-current").value = "";
  if ($("pwd-new")) $("pwd-new").value = "";
  if ($("pwd-confirm")) $("pwd-confirm").value = "";
  if ($("pwd-modal-error")) $("pwd-modal-error").textContent = "";
  $("pwd-env-warning")?.classList.toggle("hidden", !state.auth.password_from_env);
  $("admin-password-modal")?.classList.remove("hidden");
  $("pwd-current")?.focus();
}

function showAdminLoginView(errMsg = "") {
  state.auth.authenticated = false;
  disconnectWebSocket();
  stopPolling();
  closePasswordModal();
  $("app-shell")?.classList.add("hidden");
  $("admin-login-view")?.classList.remove("hidden");
  if ($("admin-user")) $("admin-user").value = state.auth.username || "admin";
  if ($("admin-pass")) $("admin-pass").value = "";
  if ($("admin-login-error")) $("admin-login-error").textContent = errMsg || "";
  $("admin-pass")?.focus();
}

function showAppShell() {
  $("admin-login-view")?.classList.add("hidden");
  $("app-shell")?.classList.remove("hidden");
  $("sidebar-footer")?.classList.toggle("hidden", !state.auth.auth_enabled);
}

function markSelfProfileEcho() {
  state.pendingSelfProfileUpdates += 1;
  state.pendingSelfProfileExpiresAt = Date.now() + 5000;
}

function unmarkSelfProfileEcho() {
  state.pendingSelfProfileUpdates = Math.max(0, state.pendingSelfProfileUpdates - 1);
  if (state.pendingSelfProfileUpdates === 0) {
    state.pendingSelfProfileExpiresAt = 0;
  }
}

function isEditingInTabContent() {
  const root = $("tab-content");
  const active = document.activeElement;
  if (!root || !active || !root.contains(active)) return false;
  const tag = (active.tagName || "").toUpperCase();
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
}

function setWsPill(connected) {
  const el = $("ws-realtime-pill");
  if (!el) return;
  if (connected) {
    el.textContent = "WS: Realtime";
    el.className = "pill ok";
  } else {
    el.textContent = "WS: Mất kết nối";
    el.className = "pill warn";
  }
}

function esc(raw) {
  return String(raw ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function encKey(k) {
  return encodeURIComponent(k);
}

function fmtNum(n) {
  return Number(n || 0).toLocaleString("vi-VN");
}

function formatArmyStatus(a) {
  if (!a) return "Bận";
  if (a.wounded) {
    if (a.healing && a.healing_until) {
      const dt = new Date(Number(a.healing_until));
      if (!Number.isNaN(dt.getTime())) {
        const pad = (v) => String(v).padStart(2, "0");
        return `Đang chữa đến ${pad(dt.getDate())}/${pad(dt.getMonth() + 1)} ${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
      }
    }
    return "Trọng thương";
  }
  if (a.missingCore) return "Thiếu Lõi xa";
  if (a.ready) return "Sẵn sàng";
  return a.status || "Bận";
}

function showToast(msg, kind = "info") {
  const stack = $("toast-stack");
  if (!stack) return;
  const el = document.createElement("div");
  el.className = `toast ${kind === "error" ? "error" : kind === "success" ? "success" : ""}`;
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

async function api(url, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  const res = await fetch(url, { ...opts, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data?.detail;
    const msg = typeof detail === "string" ? detail : detail?.message || `HTTP ${res.status}`;
    if (res.status === 401 && !String(url).startsWith("/api/auth/login")) {
      showAdminLoginView(msg);
    }
    throw new Error(msg);
  }
  return data;
}

function taskLabel(taskId) {
  return state.catalogs.tasks?.[taskId] || taskId;
}

function buildingLabel(btype) {
  return state.catalogs.buildings?.[btype] || btype;
}

function techLabel(subj) {
  return state.catalogs.technologies?.[subj] || subj;
}

function optsHtml(mapping, selected) {
  const sel = String(selected ?? "");
  return Object.entries(mapping || {})
    .map(([k, v]) => `<option value="${esc(k)}" ${String(k) === sel ? "selected" : ""}>${esc(v)}</option>`)
    .join("");
}

function currentAccount() {
  return state.accounts.find((a) => a.key === state.currentKey) || null;
}

function runningTaskLabels(acc) {
  if (!acc?.tasks) return "";
  const active = ["building", "research", "craft", "thaophat", "battle", "arena"]
    .filter((tid) => acc.tasks[tid]?.running)
    .map((tid) => taskLabel(tid));
  return active.length ? `Đang chạy: ${active.join(", ")}` : "";
}

function ensureAll21TechPlans(plans) {
  const out = [];
  const seen = new Set();
  for (const p of plans || []) {
    if (!p?.subject || !state.catalogs.technologies[p.subject] || seen.has(p.subject)) continue;
    seen.add(p.subject);
    out.push({
      subject: p.subject,
      target_level: Math.max(1, Math.min(35, Number(p.target_level || 10))),
      enabled: !!p.enabled,
    });
  }
  for (const subj of Object.keys(state.catalogs.technologies || {})) {
    if (seen.has(subj)) continue;
    seen.add(subj);
    out.push({ subject: subj, target_level: 10, enabled: false });
  }
  return out;
}

function ensureAll16CraftPlans(plans) {
  const gears = state.catalogs.gears || {};
  const order = (state.catalogs.gear_order && state.catalogs.gear_order.length)
    ? state.catalogs.gear_order
    : Object.keys(gears);
  const out = [];
  const seen = new Set();
  for (const p of plans || []) {
    const gid = p?.gear_id || p?.id || "";
    if (!gid || !gears[gid] || seen.has(gid)) continue;
    seen.add(gid);
    out.push({
      gear_id: gid,
      target_count: Math.max(0, Math.floor(Number(p.target_count || 0))),
      enabled: !!p.enabled,
    });
  }
  for (const gid of order) {
    if (!gears[gid] || seen.has(gid)) continue;
    seen.add(gid);
    out.push({ gear_id: gid, target_count: 0, enabled: false });
  }
  return out;
}

function ensureCraftProfile(profile) {
  if (!profile) return;
  if (!profile.craft || typeof profile.craft !== "object") {
    profile.craft = {
      even_craft: false,
      keep_monitoring: false,
      min_batch_size: 10,
      max_batch_size: 0,
      reserve_grain: 0,
      reserve_wood: 0,
      reserve_stone: 0,
      reserve_iron: 0,
      reserve_gold: 0,
      interval_seconds: 20,
      cities: {},
    };
  }
  if (!profile.craft.cities || typeof profile.craft.cities !== "object") {
    profile.craft.cities = {};
  }
}

function renderSidebar() {
  const box = $("account-list");
  if (!box) return;
  if (!state.accounts.length) {
    box.innerHTML = `<div class="hint" style="padding:10px;text-align:center;">Chưa có tài khoản nào. Bấm "Thêm tài khoản" để bắt đầu.</div>`;
    return;
  }
  box.innerHTML = state.accounts
    .map((a) => {
      const active = !state.addingNew && a.key === state.currentKey;
      const tasksTxt = runningTaskLabels(a);
      return `<div class="account-card ${active ? "active" : ""}" data-key="${esc(a.key)}">
        <div class="account-card-top">
          <span>${esc(a.username)}</span>
          <span class="pill">${esc(a.server_id)}</span>
        </div>
        <div class="account-card-badge ${a.session_expired ? "" : a.logged_in ? "ok" : ""}" style="${a.session_expired ? "color:#f59e0b;" : ""}">
          ${a.session_expired ? "🟠 Hết hạn phiên" : a.logged_in ? "🟢 Online" : "⚪ Chưa đăng nhập"}
        </div>
        ${tasksTxt ? `<div class="account-card-tasks">${esc(tasksTxt)}</div>` : ""}
      </div>`;
    })
    .join("");
  box.querySelectorAll(".account-card").forEach((el) => {
    el.onclick = () => {
      $("sidebar")?.classList.remove("open");
      selectAccount(el.dataset.key);
    };
  });
}

function renderTopbar() {
  const acc = currentAccount();
  const titleEl = $("ws-title");
  const pillEl = $("ws-status-pill");
  const reloginBtn = $("btn-relogin");
  const renewBtn = $("btn-renew-session");
  const inLoginView = !$("game-login-view")?.classList.contains("hidden");
  if (state.addingNew || !acc) {
    titleEl.textContent = "Thêm tài khoản mới";
    pillEl.textContent = "⚪ Chờ đăng nhập";
    pillEl.className = "pill";
    pillEl.style.color = "";
    if (reloginBtn) reloginBtn.classList.add("hidden");
    if (renewBtn) renewBtn.classList.add("hidden");
    return;
  }
  titleEl.textContent = acc.key;
  if (acc.session_expired) {
    pillEl.textContent = "🟠 Hết hạn phiên";
    pillEl.className = "pill";
    pillEl.style.color = "#f59e0b";
    if (reloginBtn) reloginBtn.classList.toggle("hidden", inLoginView);
    if (renewBtn) renewBtn.classList.toggle("hidden", inLoginView);
  } else if (acc.logged_in) {
    const expTxt = acc.session_expires_label ? ` · Hết hạn ${acc.session_expires_label}` : "";
    pillEl.textContent = `🟢 Online: ${acc.user_id || acc.username}${expTxt}`;
    pillEl.className = "pill ok";
    pillEl.style.color = "";
    if (reloginBtn) reloginBtn.classList.add("hidden");
    if (renewBtn) renewBtn.classList.toggle("hidden", inLoginView);
  } else {
    pillEl.textContent = "⚪ Chưa đăng nhập";
    pillEl.className = "pill";
    pillEl.style.color = "";
    if (reloginBtn) reloginBtn.classList.add("hidden");
    if (renewBtn) renewBtn.classList.add("hidden");
  }
}

function showLoginView(acc = null) {
  $("game-login-view").classList.remove("hidden");
  $("dashboard-view").classList.add("hidden");
  $("profile-header-bar").classList.add("hidden");
  $("btn-refresh").classList.add("hidden");
  $("btn-renew-session").classList.add("hidden");
  $("btn-relogin").classList.add("hidden");
  $("btn-account-logout").classList.add("hidden");
  $("btn-delete-account").classList.toggle("hidden", !acc);
  $("game-login-title").textContent = acc ? `🔑 Đăng Nhập: ${acc.key}` : "➕ Thêm & Đăng Nhập Tài Khoản";
  $("gl-user").value = acc ? acc.username : "";
  $("gl-server").value = acc ? acc.server_id : "S1";
  $("gl-proxy").value = acc ? acc.proxy || "" : "";
  if ($("gl-cookie")) $("gl-cookie").value = "";
  if ($("gl-connect")) $("gl-connect").value = "";
  const viewKey = acc ? acc.key : "";
  const runningHere = !!state.browserJobId && state.browserJobTargetKey === viewKey;
  setBrowserLoginUI(
    runningHere,
    runningHere ? ($("browser-login-status")?.textContent || "Đang mở trình duyệt...") : ""
  );
  renderTopbar();
}

function syncSessionHeaderControls() {
  const sp = state.profile?.session || {};
  if ($("hdr-auto-renew")) $("hdr-auto-renew").checked = sp.auto_renew !== false;
  if ($("hdr-auto-resume")) $("hdr-auto-resume").checked = sp.auto_resume_tasks !== false;
}

function showDashboardView() {
  const acc = currentAccount();
  $("game-login-view").classList.add("hidden");
  $("dashboard-view").classList.remove("hidden");
  $("profile-header-bar").classList.remove("hidden");
  $("btn-refresh").classList.remove("hidden");
  $("btn-renew-session").classList.remove("hidden");
  $("btn-account-logout").classList.remove("hidden");
  $("hdr-profile-name").textContent = acc?.profile_filename || "-";
  $("hdr-profile-export").href = `/api/accounts/${encKey(state.currentKey)}/profile/export`;
  syncSessionHeaderControls();
  renderTopbar();
  renderActiveTab();
}

function setManSaveStatus(status) {
  ["bm-save-status", "gm-save-status"].forEach((id) => {
    const el = $(id);
    if (!el) return;
    if (status === "saving") {
      el.textContent = "⏳ Đang tự động lưu...";
      el.style.color = "#fbbf24";
    } else if (status === "saved") {
      el.textContent = "✅ Đã tự động lưu";
      el.style.color = "#34d399";
    } else if (status === "error") {
      el.textContent = "⚠️ Lỗi lưu";
      el.style.color = "#f87171";
    } else {
      el.textContent = "Tự động lưu khi thay đổi";
      el.style.color = "";
    }
  });
}

function scheduleProfileSave() {
  if (!state.currentKey || !state.profile) return;
  state.profileRevision += 1;
  setManSaveStatus("saving");
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(() => {
    state.saveTimer = null;
    saveProfileNow({ silent: true }).catch((err) => {
      showToast(`Lỗi lưu cấu hình: ${err.message}`, "error");
    });
  }, 300);
}

async function saveProfileNow({ silent = false, targetKey = null, profileSnapshot = null } = {}) {
  // Foreign or explicit snapshot path (used when flushing a previous account on switch)
  if (profileSnapshot !== null || (targetKey && targetKey !== state.currentKey)) {
    const key = targetKey || state.currentKey;
    const isCurrent = key === state.currentKey;
    if (isCurrent) {
      clearTimeout(state.saveTimer);
      state.saveTimer = null;
      setManSaveStatus("saving");
    }
    const payload = profileSnapshot || (isCurrent ? state.profile : null);
    if (!key || !payload) return;
    if (isCurrent) markSelfProfileEcho();
    try {
      const res = await api(`/api/accounts/${encKey(key)}/profile`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      if (isCurrent && state.currentKey === key) {
        if (state.pendingSelfProfileUpdates > 0) {
          state.pendingSelfProfileExpiresAt = Date.now() + 5000;
        }
        if (!state.saveTimer && !state.profileSaveInFlight && !state.profileSaveQueued) {
          state.profile = res.profile;
          state.profile.research.plans = ensureAll21TechPlans(state.profile.research.plans);
          state.profileRevision += 1;
        }
        setManSaveStatus("saved");
      }
      if (!silent) showToast("Đã lưu cấu hình.", "success");
    } catch (err) {
      if (isCurrent) {
        unmarkSelfProfileEcho();
        setManSaveStatus("error");
      }
      throw err;
    }
    return;
  }

  // Active-account serialized drain path
  clearTimeout(state.saveTimer);
  state.saveTimer = null;
  if (!state.currentKey || !state.profile) return;
  if (state.profileSaveInFlight) {
    state.profileSaveQueued = true;
    state.profileSaveQueuedSilent = state.profileSaveQueuedSilent && silent;
    return state.profileSavePromise;
  }

  state.profileSaveInFlight = true;
  setManSaveStatus("saving");
  state.profileSavePromise = (async () => {
    let firstPass = true;
    try {
      while (true) {
        const runSilent = firstPass ? silent : state.profileSaveQueuedSilent;
        firstPass = false;
        state.profileSaveQueued = false;
        state.profileSaveQueuedSilent = true;

        const key = state.currentKey;
        const payload = state.profile;
        const sentRevision = state.profileRevision;
        if (!key || !payload) break;

        const bodyText = JSON.stringify(payload);
        markSelfProfileEcho();
        try {
          const res = await api(`/api/accounts/${encKey(key)}/profile`, {
            method: "PUT",
            body: bodyText,
          });
          if (state.pendingSelfProfileUpdates > 0) {
            state.pendingSelfProfileExpiresAt = Date.now() + 5000;
          }
          if (
            state.currentKey === key &&
            !state.addingNew &&
            state.profileRevision === sentRevision &&
            !state.saveTimer &&
            !state.profileSaveQueued
          ) {
            state.profile = res.profile;
            state.profile.research.plans = ensureAll21TechPlans(state.profile.research.plans);
          }
          if (!state.saveTimer && !state.profileSaveQueued) {
            setManSaveStatus("saved");
          }
          if (!runSilent) showToast("Đã lưu cấu hình.", "success");
        } catch (err) {
          unmarkSelfProfileEcho();
          setManSaveStatus("error");
          throw err;
        }

        if (!(state.profileSaveQueued && state.currentKey === key && state.profile)) {
          break;
        }
      }
    } finally {
      state.profileSaveInFlight = false;
      state.profileSavePromise = null;
    }
  })();
  return state.profileSavePromise;
}

function updateRunningButtonsOnly() {
  const acc = currentAccount();
  const tasks = acc?.tasks || {};
  const setToggle = (id, running, label) => {
    const el = $(id);
    if (!el) return;
    el.textContent = running ? `⏹️ Dừng ${label}` : `▶️ Bắt đầu ${label}`;
    el.className = running ? "btn-danger btn-sm" : "btn-success btn-sm";
  };
  setToggle("btn-tgl-bld", !!tasks.building?.running, "Xây dựng");
  setToggle("btn-tgl-res", !!tasks.research?.running, "Nghiên cứu");
  setToggle("btn-tgl-craft", !!tasks.craft?.running, "Quân giới");
  setToggle("btn-tgl-tp", !!tasks.thaophat?.running, "Thảo phạt");
  setToggle("btn-tgl-bm", !!tasks.binhman?.running, "Bình Man");
  setToggle("btn-tgl-gm", !!tasks.goiman?.running, "Gọi Man");
  setToggle("btn-tgl-battle", !!tasks.battle?.running, "Giám sát");
  setToggle("btn-tgl-arena", !!tasks.arena?.running, "Lôi đài");
  renderTopbar();
  renderSidebar();
}

async function toggleTask(taskId) {
  const acc = currentAccount();
  if (!acc) return;
  const running = !!acc.tasks?.[taskId]?.running;
  try {
    if (!running) await saveProfileNow({ silent: true });
    const action = running ? "stop" : "start";
    const res = await api(`/api/accounts/${encKey(state.currentKey)}/tasks/${action}`, {
      method: "POST",
      body: JSON.stringify({ task_id: taskId }),
    });
    const idx = state.accounts.findIndex((a) => a.key === res.account.key);
    if (idx >= 0) state.accounts[idx] = res.account;
    updateRunningButtonsOnly();
    showToast(`${running ? "Đã dừng" : "Đã bắt đầu"} ${taskLabel(taskId)}.`, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function loadCatalogs() {
  state.catalogs = await api("/api/catalogs");
}

async function loadAccounts({ keepSelection = true } = {}) {
  const { accounts } = await api("/api/accounts");
  state.accounts = accounts;
  if (!accounts.length) {
    state.currentKey = "";
    state.addingNew = true;
    renderSidebar();
    showLoginView(null);
    return;
  }
  if (!keepSelection || !state.currentKey || !accounts.some((a) => a.key === state.currentKey)) {
    state.currentKey = accounts[0].key;
  }
  renderSidebar();
  const acc = currentAccount();
  if (state.addingNew) {
    showLoginView(null);
  } else if (acc && acc.logged_in) {
    const { profile } = await api(`/api/accounts/${encKey(state.currentKey)}/profile`);
    state.profile = profile;
    state.profile.research.plans = ensureAll21TechPlans(state.profile.research.plans);
    ensureCraftProfile(state.profile);
    state.profileRevision += 1;
    if (!state.selectedBldCityId || state.selectedBldCityId === "main") {
      state.selectedBldCityId = Object.keys(state.profile.building.cities || {}).find((k) => k !== "main") || "";
    }
    if (!state.selectedCraftCityId) {
      state.selectedCraftCityId = Object.keys(state.profile.craft.cities || {})[0] || state.selectedBldCityId || "";
    }
    showDashboardView();
  } else {
    showLoginView(acc);
  }
}

async function selectAccount(key) {
  if ((state.saveTimer || state.profileSaveQueued) && state.currentKey && state.profile) {
    const prevKey = state.currentKey;
    const prevProfile = state.profile;
    await saveProfileNow({ silent: true, targetKey: prevKey, profileSnapshot: prevProfile }).catch(() => {});
  }
  state.selectSeq += 1;
  const reqSeq = state.selectSeq;
  state.addingNew = false;
  state.currentKey = key;
  state.profile = null;
  state.profileRevision += 1;
  state.profileSaveQueued = false;
  state.profileSaveQueuedSilent = true;
  state.currentState = null;
  state.stateByCity = {};
  state.selectedBldCityId = "";
  state.selectedCraftCityId = "";
  state.craftSyncSeq += 1;
  state.craftSyncLoadingCityId = "";
  state.binhManData = null;
  state.binhManScanSites = [];
  state.selectedBinhManBaseId = "";
  state.goiManData = null;
  state.goiManScanResult = null;
  state.selectedGoiManBaseId = "";
  state.expandedBldGroups.clear();
  state.selectedBldKey = "";
  renderSidebar();

  const acc = currentAccount();
  if (!acc || !acc.logged_in) {
    showLoginView(acc);
    return;
  }
  try {
    const { profile } = await api(`/api/accounts/${encKey(key)}/profile`);
    if (state.selectSeq !== reqSeq || state.currentKey !== key || state.addingNew) return;
    state.profile = profile;
    state.profile.research.plans = ensureAll21TechPlans(state.profile.research.plans);
    ensureCraftProfile(state.profile);
    state.profileRevision += 1;
    state.selectedBldCityId = Object.keys(state.profile.building.cities || {}).find((k) => k !== "main") || "";
    state.selectedCraftCityId = Object.keys(state.profile.craft.cities || {})[0] || state.selectedBldCityId || "";
    if (!acc.session_expired) {
      await syncBuildings(state.selectedBldCityId, { silent: true, skipRender: true, reqKey: key, reqSeq });
      if (state.selectSeq !== reqSeq || state.currentKey !== key || state.addingNew) return;
      await syncTechnologies({ silent: true, skipRender: true, reqKey: key, reqSeq });
      if (state.selectSeq !== reqSeq || state.currentKey !== key || state.addingNew) return;
      if (state.activeTab === "craft") {
        await syncCraft(state.selectedCraftCityId, { silent: true, skipRender: true, reqKey: key, reqSeq });
        if (state.selectSeq !== reqSeq || state.currentKey !== key || state.addingNew) return;
      }
    }
    showDashboardView();
  } catch (err) {
    if (state.selectSeq !== reqSeq || state.currentKey !== key || state.addingNew) return;
    showToast(err.message, "error");
    showDashboardView();
  }
}

async function syncBuildings(cityId = "", { silent = false, skipRender = false, reqKey = null, reqSeq = null } = {}) {
  const targetKey = reqKey || state.currentKey;
  const expectedSeq = reqSeq ?? state.selectSeq;
  if (!targetKey) return;
  if (!skipRender && (!reqKey || reqKey === state.currentKey) && (state.saveTimer || state.profileSaveInFlight)) {
    await saveProfileNow({ silent: true }).catch(() => {});
  }
  markSelfProfileEcho();
  try {
    const res = await api(`/api/accounts/${encKey(targetKey)}/sync/buildings`, {
      method: "POST",
      body: JSON.stringify({ city_id: cityId || "" }),
    });
    if (state.currentKey !== targetKey || state.selectSeq !== expectedSeq || state.addingNew) {
      unmarkSelfProfileEcho();
      return;
    }
    state.profile = res.profile;
    state.profile.research.plans = ensureAll21TechPlans(state.profile.research.plans);
    ensureCraftProfile(state.profile);
    state.profileRevision += 1;
    state.selectedBldCityId = res.city_id;
    state.currentState = res.state;
    state.stateByCity[res.city_id] = res.state;
    if (!silent) showToast(`Đã tải công trình cho ${res.state.city.title}.`, "success");
    if (!skipRender) renderActiveTab();
  } catch (err) {
    unmarkSelfProfileEcho();
    if (!silent && state.currentKey === targetKey && state.selectSeq === expectedSeq) {
      showToast(`Lỗi tải công trình: ${err.message}`, "error");
    }
  }
}

async function syncTechnologies({ silent = false, skipRender = false, reqKey = null, reqSeq = null } = {}) {
  const targetKey = reqKey || state.currentKey;
  const expectedSeq = reqSeq ?? state.selectSeq;
  if (!targetKey) return;
  if (!skipRender && (!reqKey || reqKey === state.currentKey) && (state.saveTimer || state.profileSaveInFlight)) {
    await saveProfileNow({ silent: true }).catch(() => {});
  }
  markSelfProfileEcho();
  try {
    const res = await api(`/api/accounts/${encKey(targetKey)}/sync/technologies`, {
      method: "POST",
      body: JSON.stringify({ city_id: state.profile?.research?.city_id || "" }),
    });
    if (state.currentKey !== targetKey || state.selectSeq !== expectedSeq || state.addingNew) {
      unmarkSelfProfileEcho();
      return;
    }
    state.profile = res.profile;
    state.profile.research.plans = ensureAll21TechPlans(state.profile.research.plans);
    ensureCraftProfile(state.profile);
    state.profileRevision += 1;
    state.currentState = res.state;
    if (res.state?.city?.id) state.stateByCity[res.state.city.id] = res.state;
    if (!silent) showToast("Đã tải dữ liệu 21 khoa kỹ.", "success");
    if (!skipRender) renderActiveTab();
  } catch (err) {
    unmarkSelfProfileEcho();
    if (!silent && state.currentKey === targetKey && state.selectSeq === expectedSeq) {
      showToast(`Lỗi tải khoa kỹ: ${err.message}`, "error");
    }
  }
}

async function syncCraft(cityId = "", { silent = false, skipRender = false, reqKey = null, reqSeq = null } = {}) {
  const targetKey = reqKey || state.currentKey;
  const expectedSeq = reqSeq ?? state.selectSeq;
  if (!targetKey) return;
  state.craftSyncSeq += 1;
  const craftReqSeq = state.craftSyncSeq;
  const requestedCityId = String(cityId || state.selectedCraftCityId || "");
  state.craftSyncLoadingCityId = requestedCityId;
  let echoMarked = false;
  try {
    if (!skipRender && (!reqKey || reqKey === state.currentKey) && (state.saveTimer || state.profileSaveInFlight)) {
      await saveProfileNow({ silent: true }).catch(() => {});
    }
    if (
      state.currentKey !== targetKey ||
      state.selectSeq !== expectedSeq ||
      state.addingNew ||
      state.craftSyncSeq !== craftReqSeq
    ) {
      return;
    }
    const baseRevision = state.profileRevision;
    markSelfProfileEcho();
    echoMarked = true;
    const res = await api(`/api/accounts/${encKey(targetKey)}/sync/craft`, {
      method: "POST",
      body: JSON.stringify({ city_id: cityId || "" }),
    });
    if (
      state.currentKey !== targetKey ||
      state.selectSeq !== expectedSeq ||
      state.addingNew ||
      state.craftSyncSeq !== craftReqSeq
    ) {
      unmarkSelfProfileEcho();
      echoMarked = false;
      return;
    }
    const hasLocalEdits =
      state.profileRevision !== baseRevision ||
      !!state.saveTimer ||
      state.profileSaveInFlight ||
      state.profileSaveQueued;
    if (!hasLocalEdits) {
      state.profile = res.profile;
      state.profile.research.plans = ensureAll21TechPlans(state.profile.research.plans);
      ensureCraftProfile(state.profile);
      state.profileRevision += 1;
    } else if (state.profile && res.profile?.craft?.cities) {
      ensureCraftProfile(state.profile);
      for (const [cid, srvCfg] of Object.entries(res.profile.craft.cities)) {
        const existing = state.profile.craft.cities[cid];
        if (!existing) {
          state.profile.craft.cities[cid] = {
            enabled: false,
            name: srvCfg.name || cid,
            plans: ensureAll16CraftPlans(srvCfg.plans),
          };
        } else if (!existing.name && srvCfg.name) {
          existing.name = srvCfg.name;
        }
      }
    }
    state.selectedCraftCityId = res.city_id;
    state.currentState = res.state;
    state.stateByCity[res.city_id] = res.state;
    if (!silent) showToast(`Đã tải xưởng & kho quân giới cho ${res.state.city.title}.`, "success");
    if (!skipRender) {
      if (state.craftSyncSeq === craftReqSeq) state.craftSyncLoadingCityId = "";
      renderActiveTab();
    }
  } catch (err) {
    if (echoMarked) {
      unmarkSelfProfileEcho();
      echoMarked = false;
    }
    if (!silent && state.currentKey === targetKey && state.selectSeq === expectedSeq && state.craftSyncSeq === craftReqSeq) {
      showToast(`Lỗi tải xưởng quân giới: ${err.message}`, "error");
    }
  } finally {
    if (state.craftSyncSeq === craftReqSeq) {
      state.craftSyncLoadingCityId = "";
    }
  }
}

function getKnownCities() {
  const liveCities = state.currentState?.cities || [];
  if (liveCities.length > 0) {
    return liveCities.map((c) => ({
      id: String(c.id),
      title: c.title || c.id,
      level: c.level || 1,
      main: !!c.main,
    }));
  }
  const list = [];
  for (const [cid, cfg] of Object.entries(state.profile?.building?.cities || {})) {
    if (cid === "main") continue;
    list.push({ id: String(cid), title: cfg.name || cid, level: 0, main: false });
  }
  return list;
}

function groupPlansByType(plans) {
  const order = [];
  const buckets = {};
  for (const p of plans || []) {
    if (!buckets[p.type]) {
      order.push(p.type);
      buckets[p.type] = [];
    }
    buckets[p.type].push(p);
  }
  return order.map((type) => [type, buckets[type]]);
}

function moveGroupInPlans(plans, btype, delta) {
  const groups = groupPlansByType(plans);
  const idx = groups.findIndex(([t]) => t === btype);
  const target = idx + delta;
  if (idx < 0 || target < 0 || target >= groups.length) return plans;
  const [moved] = groups.splice(idx, 1);
  groups.splice(target, 0, moved);
  return groups.flatMap(([, items]) => items);
}

function movePlanWithinGroup(plans, btype, copy, delta) {
  const groups = groupPlansByType(plans);
  const g = groups.find(([t]) => t === btype);
  if (!g) return plans;
  const items = g[1];
  const idx = items.findIndex((p) => Number(p.copy) === Number(copy));
  const target = idx + delta;
  if (idx < 0 || target < 0 || target >= items.length) return plans;
  const [moved] = items.splice(idx, 1);
  items.splice(target, 0, moved);
  return groups.flatMap(([, list]) => list);
}

// ---------------------------------------------------------------------------
// TAB 1: NỘI CHÍNH & NGHIÊN CỨU
// ---------------------------------------------------------------------------
function renderInternalTab(root) {
  const prof = state.profile;
  if (!prof) return;
  const prevCityScroll = root.querySelector("#city-table-wrap")?.scrollTop;
  const prevBldScroll = root.querySelector("#bld-table-wrap")?.scrollTop;
  const prevResScroll = root.querySelector("#res-table-wrap")?.scrollTop;
  const bp = prof.building;
  const rp = prof.research;
  rp.plans = ensureAll21TechPlans(rp.plans);
  const cities = getKnownCities();
  if (!state.selectedBldCityId && cities.length) {
    state.selectedBldCityId = cities[0].id;
  }
  const curCid = state.selectedBldCityId;
  const curCityObj = cities.find((c) => c.id === curCid);
  if (curCid && !bp.cities[curCid]) {
    bp.cities[curCid] = { enabled: false, name: curCityObj?.title || curCid, plans: [] };
  }
  const curCfg = curCid ? bp.cities[curCid] : { enabled: false, plans: [] };
  const plans = curCfg.plans || [];
  const bldLevels = state.stateByCity[curCid]?.building_levels || state.currentState?.building_levels || {};
  const techLevels = state.currentState?.tech_levels || {};

  const getBp = () => state.profile?.building;
  const getRp = () => state.profile?.research;
  const getCurCfg = () => {
    const b = getBp();
    if (!b || !curCid) return null;
    b.cities = b.cities || {};
    if (!b.cities[curCid]) {
      b.cities[curCid] = { enabled: false, name: curCityObj?.title || curCid, plans: [] };
    }
    return b.cities[curCid];
  };

  const groups = groupPlansByType(plans);
  let bldRowsHtml = "";
  for (const [btype, items] of groups) {
    const lbl = buildingLabel(btype);
    if (items.length === 1) {
      const p = items[0];
      const lv = bldLevels[`${p.type}:${p.copy}`];
      const curLv = lv !== undefined ? lv : "-";
      const done = lv !== undefined && lv >= Number(p.target_level || 1);
      const rowKey = `plan:${p.type}:${p.copy}`;
      bldRowsHtml += `<tr class="row-clickable bld-row ${done ? "row-done" : ""} ${state.selectedBldKey === rowKey ? "selected" : ""}" data-row-key="${esc(rowKey)}">
        <td class="center"><input type="checkbox" class="bld-chk" data-type="${esc(p.type)}" data-copy="${p.copy}" ${p.enabled ? "checked" : ""}></td>
        <td>${esc(lbl)}</td>
        <td class="center">#${p.copy}</td>
        <td class="center">${curLv}</td>
        <td class="center"><input type="number" class="num-sm bld-tgt" data-type="${esc(p.type)}" data-copy="${p.copy}" min="1" max="35" value="${p.target_level}"></td>
      </tr>`;
    } else {
      const allEn = items.every((x) => x.enabled);
      const lvNums = items.map((x) => bldLevels[`${x.type}:${x.copy}`]).filter((x) => x !== undefined);
      const lvTxt = lvNums.length ? `${Math.min(...lvNums)}-${Math.max(...lvNums)}` : "-";
      const maxTgt = Math.max(...items.map((x) => Number(x.target_level || 1)));
      const grpKey = `group:${btype}`;
      const isOpen = state.expandedBldGroups.has(btype);
      bldRowsHtml += `<tr class="row-clickable group-row ${state.selectedBldKey === grpKey ? "selected" : ""}" data-row-key="${esc(grpKey)}">
        <td class="center"><input type="checkbox" class="bld-grp-chk" data-type="${esc(btype)}" ${allEn ? "checked" : ""}></td>
        <td><button type="button" class="btn-sm bld-grp-exp" data-type="${esc(btype)}">${isOpen ? "▾" : "▸"}</button> <strong>${esc(lbl)} (${items.length} ô)</strong></td>
        <td class="center">Nhóm</td>
        <td class="center">${lvTxt}</td>
        <td class="center"><input type="number" class="num-sm bld-grp-tgt" data-type="${esc(btype)}" min="1" max="35" value="${maxTgt}"></td>
      </tr>`;
      if (isOpen) {
        for (const p of items) {
          const lv = bldLevels[`${p.type}:${p.copy}`];
          const curLv = lv !== undefined ? lv : "-";
          const done = lv !== undefined && lv >= Number(p.target_level || 1);
          const rowKey = `plan:${p.type}:${p.copy}`;
          bldRowsHtml += `<tr class="row-clickable bld-row ${done ? "row-done" : ""} ${state.selectedBldKey === rowKey ? "selected" : ""}" data-row-key="${esc(rowKey)}">
            <td class="center"><input type="checkbox" class="bld-chk" data-type="${esc(p.type)}" data-copy="${p.copy}" ${p.enabled ? "checked" : ""}></td>
            <td style="padding-left:28px;">↳ ${esc(lbl)}</td>
            <td class="center">#${p.copy}</td>
            <td class="center">${curLv}</td>
            <td class="center"><input type="number" class="num-sm bld-tgt" data-type="${esc(p.type)}" data-copy="${p.copy}" min="1" max="35" value="${p.target_level}"></td>
          </tr>`;
        }
      }
    }
  }

  const activeResearch = state.currentState?.research_active || [];
  const activeResTxt = activeResearch.length
    ? activeResearch
        .map((r) => `${techLabel(r.subject)} Lv.${r.level ?? "?"}${r.queued ? " (chờ)" : ""}`)
        .join(", ")
    : "";

  const techRowsHtml = rp.plans
    .map((t, idx) => {
      const lv = techLevels[t.subject];
      const curLv = lv !== undefined ? lv : "-";
      const done = lv !== undefined && lv >= Number(t.target_level || 1);
      return `<tr class="${done ? "row-done" : ""}">
        <td class="center"><input type="checkbox" class="res-chk" data-idx="${idx}" ${t.enabled ? "checked" : ""}></td>
        <td>${esc(techLabel(t.subject))}</td>
        <td class="center">${curLv}</td>
        <td class="center"><input type="number" class="num-sm res-tgt" data-idx="${idx}" min="1" max="35" value="${t.target_level}"></td>
        <td class="center">
          <button type="button" class="btn-sm res-up" data-idx="${idx}">⬆️</button>
          <button type="button" class="btn-sm res-down" data-idx="${idx}">⬇️</button>
        </td>
      </tr>`;
    })
    .join("");

  root.innerHTML = `
    <div class="grid-internal">
      <div>
        <div class="card">
          <div class="card-title">⚙️ Điều khiển Nội Chính</div>
          <div class="ctrl-stack">
            <button id="btn-tgl-bld" type="button" class="btn-success btn-sm">▶️ Bắt đầu Xây dựng</button>
            <button id="btn-tgl-res" type="button" class="btn-success btn-sm">▶️ Bắt đầu Nghiên cứu</button>
          </div>
          <div class="form-row" style="margin-top:8px;margin-bottom:0;">
            <button id="btn-cities-all" type="button" class="btn-sm" style="flex:1;">☑ Chọn hết thành</button>
            <button id="btn-cities-none" type="button" class="btn-sm" style="flex:1;">☐ Bỏ hết</button>
          </div>
          <div style="margin-top:10px;padding-top:8px;border-top:1px solid var(--border);">
            <div class="hint" style="margin:0 0 6px;font-weight:600;color:var(--fg);">🎁 Phúc lợi</div>
            <div class="form-row" style="margin:0;gap:12px;">
              <label><input id="wf-stipend" type="checkbox" ${(prof.welfare?.auto_stipend !== false) ? "checked" : ""}> Bổng lộc</label>
              <label><input id="wf-online" type="checkbox" ${(prof.welfare?.auto_online_gift !== false) ? "checked" : ""}> Quà Online</label>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-title">🏰 Danh sách Thành trì</div>
          <div id="city-table-wrap" class="table-wrap" style="max-height:380px;">
            <table>
              <thead><tr><th>Thành</th><th class="center">Xây</th><th class="center">NC</th></tr></thead>
              <tbody>
                ${
                  cities.length
                    ? cities
                        .map((c) => {
                          const cCfg = bp.cities[c.id] || {};
                          const isNc = (rp.city_id || "") === c.id;
                          return `<tr class="row-clickable city-row ${c.id === curCid ? "selected" : ""}" data-cid="${esc(c.id)}">
                            <td>${esc(c.title)}${c.level ? ` <span class="hint">(Lv.${c.level})</span>` : ""}</td>
                            <td class="center"><input type="checkbox" class="city-bld-chk" data-cid="${esc(c.id)}" ${cCfg.enabled ? "checked" : ""}></td>
                            <td class="center"><input type="radio" name="nc-city" class="city-nc-rad" data-cid="${esc(c.id)}" ${isNc ? "checked" : ""}></td>
                          </tr>`;
                        })
                        .join("")
                    : `<tr><td colspan="3" class="hint" style="text-align:center;">Bấm "Tải công trình" để nạp danh sách thành.</td></tr>`
                }
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div>
        <div class="card">
          <div class="card-title">
            <span>🏗️ Xây Dựng (${esc(curCityObj?.title || curCid || "Chưa chọn thành")})</span>
            <button id="btn-sync-bld" type="button" class="btn-primary btn-sm">🔄 Tải công trình</button>
          </div>
          <div class="form-row">
            <label><input id="bld-even" type="checkbox" ${bp.even_upgrade ? "checked" : ""}> Nâng đồng đều</label>
            <label><input id="bld-queue" type="checkbox" ${bp.use_queue ? "checked" : ""}> Dùng hàng đợi</label>
            <label><input id="bld-speedup" type="checkbox" ${bp.auto_speedup ? "checked" : ""}> Tự tăng tốc</label>
            <select id="bld-speedup-mode">${optsHtml(state.catalogs.speedup_modes, bp.speedup_mode || "half")}</select>
            <label><input id="bld-civic" type="checkbox" ${bp.auto_civic_aid ? "checked" : ""}> Tự an dân</label>
            <select id="bld-civic-id">${optsHtml(state.catalogs.civic_aids, bp.civic_aid_id || "alms")}</select>
            <label>Ngưỡng dân nộ <input id="bld-anger" class="num-sm" type="number" min="1" max="100" value="${bp.civic_aid_anger_threshold ?? 20}"></label>
            <label>Chu kỳ <input id="bld-interval" class="num-sm" type="number" min="3" value="${bp.interval_seconds ?? 20}">s</label>
          </div>
          <div class="form-row">
            <button id="btn-bld-all" type="button" class="btn-sm">☑ Chọn tất cả</button>
            <button id="btn-bld-none" type="button" class="btn-sm">☐ Bỏ chọn</button>
            <label>Cấp MT <input id="bld-batch-lvl" class="num-sm" type="number" min="1" max="35" value="10"></label>
            <button id="btn-bld-set-all" type="button" class="btn-sm">🌟 Đặt tất cả</button>
            <button id="btn-bld-up" type="button" class="btn-sm" title="Ưu tiên cao hơn">↑</button>
            <button id="btn-bld-down" type="button" class="btn-sm" title="Ưu tiên thấp hơn">↓</button>
          </div>
          <div id="bld-table-wrap" class="table-wrap" style="max-height:300px;">
            <table>
              <thead><tr><th class="center">Chạy</th><th>Công trình</th><th class="center">Ô (#)</th><th class="center">Cấp HT</th><th class="center">Cấp MT</th></tr></thead>
              <tbody>${bldRowsHtml || `<tr><td colspan="5" class="hint" style="text-align:center;">Bấm "Tải công trình" để nạp danh sách công trình thực tế của thành.</td></tr>`}</tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <div class="card-title">
            <span>🔬 Nghiên Cứu Khoa Kỹ (21 Khoa Kỹ)${activeResTxt ? ` <small style="color:var(--info);font-weight:400;">• Đang NC: ${esc(activeResTxt)}</small>` : ""}</span>
            <button id="btn-sync-res" type="button" class="btn-primary btn-sm">🔄 Tải khoa kỹ</button>
          </div>
          <div class="form-row">
            <label><input id="res-even" type="checkbox" ${rp.even_research ? "checked" : ""}> Nghiên cứu đồng đều</label>
            <label><input id="res-queue" type="checkbox" ${rp.use_queue ? "checked" : ""}> Dùng hàng đợi (tối đa 3)</label>
            <label>Chu kỳ <input id="res-interval" class="num-sm" type="number" min="3" value="${rp.interval_seconds ?? 25}">s</label>
            <button id="btn-res-all" type="button" class="btn-sm">☑ Tất cả</button>
            <button id="btn-res-none" type="button" class="btn-sm">☐ Bỏ</button>
            <label>Cấp MT <input id="res-batch-lvl" class="num-sm" type="number" min="1" max="35" value="10"></label>
            <button id="btn-res-set-all" type="button" class="btn-sm">🌟 Đặt tất cả</button>
          </div>
          <div id="res-table-wrap" class="table-wrap" style="max-height:310px;">
            <table>
              <thead><tr><th class="center">Chạy</th><th>Khoa kỹ</th><th class="center">Cấp HT</th><th class="center">Cấp MT</th><th class="center">Ưu tiên</th></tr></thead>
              <tbody>${techRowsHtml}</tbody>
            </table>
          </div>
        </div>
      </div>
    </div>`;

  // Restore table scroll positions after re-render
  if (prevCityScroll !== undefined && $("city-table-wrap")) $("city-table-wrap").scrollTop = prevCityScroll;
  if (prevBldScroll !== undefined && $("bld-table-wrap")) $("bld-table-wrap").scrollTop = prevBldScroll;
  if (prevResScroll !== undefined && $("res-table-wrap")) $("res-table-wrap").scrollTop = prevResScroll;

  // Bind controls
  $("btn-tgl-bld").onclick = () => toggleTask("building");
  $("btn-tgl-res").onclick = () => toggleTask("research");
  $("btn-sync-bld").onclick = () => syncBuildings(curCid);
  $("btn-sync-res").onclick = () => syncTechnologies();
  const ensureWelfare = () => {
    state.profile.welfare = state.profile.welfare || { auto_stipend: true, auto_online_gift: true, interval_seconds: 15 };
    return state.profile.welfare;
  };
  if ($("wf-stipend")) {
    $("wf-stipend").onchange = (e) => {
      ensureWelfare().auto_stipend = e.target.checked;
      scheduleProfileSave();
    };
  }
  if ($("wf-online")) {
    $("wf-online").onchange = (e) => {
      ensureWelfare().auto_online_gift = e.target.checked;
      scheduleProfileSave();
    };
  }

  $("btn-cities-all").onclick = () => {
    const liveBp = getBp();
    if (!liveBp) return;
    liveBp.cities = liveBp.cities || {};
    for (const c of cities) {
      liveBp.cities[c.id] = liveBp.cities[c.id] || { enabled: false, name: c.title, plans: [] };
      liveBp.cities[c.id].enabled = true;
    }
    scheduleProfileSave();
    renderInternalTab(root);
  };
  $("btn-cities-none").onclick = () => {
    const liveBp = getBp();
    if (!liveBp) return;
    for (const cfg of Object.values(liveBp.cities || {})) cfg.enabled = false;
    scheduleProfileSave();
    renderInternalTab(root);
  };

  root.querySelectorAll(".city-row").forEach((row) => {
    row.onclick = async (e) => {
      if (e.target.matches("input")) return;
      const cid = row.dataset.cid;
      state.selectedBldCityId = cid;
      state.selectedBldKey = "";
      if (!state.stateByCity[cid]) {
        await syncBuildings(cid, { silent: true });
      } else {
        state.currentState = state.stateByCity[cid];
        renderInternalTab(root);
      }
    };
  });
  root.querySelectorAll(".city-bld-chk").forEach((chk) => {
    chk.onchange = () => {
      const liveBp = getBp();
      if (!liveBp) return;
      const cid = chk.dataset.cid;
      liveBp.cities = liveBp.cities || {};
      liveBp.cities[cid] = liveBp.cities[cid] || { enabled: false, name: cid, plans: [] };
      liveBp.cities[cid].enabled = chk.checked;
      scheduleProfileSave();
    };
  });
  root.querySelectorAll(".city-nc-rad").forEach((rad) => {
    rad.onchange = () => {
      if (rad.checked) {
        const liveRp = getRp();
        if (!liveRp) return;
        liveRp.city_id = rad.dataset.cid;
        scheduleProfileSave();
        syncTechnologies({ silent: true });
      }
    };
  });

  // Building options
  const syncBldOpts = () => {
    const liveBp = getBp();
    if (!liveBp) return;
    liveBp.even_upgrade = $("bld-even").checked;
    liveBp.use_queue = $("bld-queue").checked;
    liveBp.auto_speedup = $("bld-speedup").checked;
    liveBp.speedup_mode = $("bld-speedup-mode").value;
    liveBp.auto_civic_aid = $("bld-civic").checked;
    liveBp.civic_aid_id = $("bld-civic-id").value;
    liveBp.civic_aid_anger_threshold = Math.max(1, Math.min(100, Number($("bld-anger").value || 20)));
    liveBp.interval_seconds = Math.max(3, Number($("bld-interval").value || 20));
    scheduleProfileSave();
  };
  ["bld-even", "bld-queue", "bld-speedup", "bld-speedup-mode", "bld-civic", "bld-civic-id", "bld-anger", "bld-interval"].forEach(
    (id) => ($(id).onchange = syncBldOpts),
  );

  // Building batch actions
  $("btn-bld-all").onclick = () => {
    const cfg = getCurCfg();
    if (!cfg) return;
    cfg.plans.forEach((p) => (p.enabled = true));
    scheduleProfileSave();
    renderInternalTab(root);
  };
  $("btn-bld-none").onclick = () => {
    const cfg = getCurCfg();
    if (!cfg) return;
    cfg.plans.forEach((p) => (p.enabled = false));
    scheduleProfileSave();
    renderInternalTab(root);
  };
  $("btn-bld-set-all").onclick = () => {
    const cfg = getCurCfg();
    if (!cfg) return;
    const lv = Math.max(1, Math.min(35, Number($("bld-batch-lvl").value || 10)));
    cfg.plans.forEach((p) => (p.target_level = lv));
    scheduleProfileSave();
    renderInternalTab(root);
  };
  const moveSelectedBld = (delta) => {
    if (!state.selectedBldKey) return showToast("Hãy chọn một dòng công trình hoặc nhóm để đổi thứ tự.");
    const cfg = getCurCfg();
    if (!cfg) return;
    let nextPlans = cfg.plans;
    if (state.selectedBldKey.startsWith("group:")) {
      const btype = state.selectedBldKey.slice(6);
      nextPlans = moveGroupInPlans(cfg.plans, btype, delta);
    } else if (state.selectedBldKey.startsWith("plan:")) {
      const [, btype, copyStr] = state.selectedBldKey.split(":");
      const grp = cfg.plans.filter((p) => p.type === btype);
      if (grp.length === 1) {
        nextPlans = moveGroupInPlans(cfg.plans, btype, delta);
      } else {
        nextPlans = movePlanWithinGroup(cfg.plans, btype, Number(copyStr), delta);
      }
    }
    if (nextPlans === cfg.plans) return;
    cfg.plans = nextPlans;
    scheduleProfileSave();
    renderInternalTab(root);
    root.querySelector(".bld-row.selected, .group-row.selected")?.scrollIntoView({ block: "nearest" });
  };
  $("btn-bld-up").onclick = () => moveSelectedBld(-1);
  $("btn-bld-down").onclick = () => moveSelectedBld(1);

  // Building rows interactions
  root.querySelectorAll(".bld-row, .group-row").forEach((row) => {
    row.onclick = (e) => {
      if (e.target.matches("input, button")) return;
      state.selectedBldKey = row.dataset.rowKey;
      root.querySelectorAll(".bld-row.selected, .group-row.selected").forEach((x) => x.classList.remove("selected"));
      row.classList.add("selected");
    };
  });
  root.querySelectorAll(".bld-grp-exp").forEach((btn) => {
    btn.onclick = () => {
      const t = btn.dataset.type;
      if (state.expandedBldGroups.has(t)) state.expandedBldGroups.delete(t);
      else state.expandedBldGroups.add(t);
      renderInternalTab(root);
    };
  });
  root.querySelectorAll(".bld-grp-chk").forEach((chk) => {
    chk.onchange = () => {
      const cfg = getCurCfg();
      if (!cfg) return;
      const t = chk.dataset.type;
      cfg.plans.filter((p) => p.type === t).forEach((p) => (p.enabled = chk.checked));
      scheduleProfileSave();
      renderInternalTab(root);
    };
  });
  root.querySelectorAll(".bld-grp-tgt").forEach((inp) => {
    inp.onchange = () => {
      const cfg = getCurCfg();
      if (!cfg) return;
      const lv = Math.max(1, Math.min(35, Number(inp.value || 1)));
      inp.value = String(lv);
      const t = inp.dataset.type;
      cfg.plans.filter((p) => p.type === t).forEach((p) => (p.target_level = lv));
      scheduleProfileSave();
      if (state.expandedBldGroups.has(t)) renderInternalTab(root);
    };
  });
  root.querySelectorAll(".bld-chk").forEach((chk) => {
    chk.onchange = () => {
      const cfg = getCurCfg();
      if (!cfg) return;
      const p = cfg.plans.find((x) => x.type === chk.dataset.type && Number(x.copy) === Number(chk.dataset.copy));
      if (p) p.enabled = chk.checked;
      scheduleProfileSave();
    };
  });
  root.querySelectorAll(".bld-tgt").forEach((inp) => {
    inp.onchange = () => {
      const cfg = getCurCfg();
      if (!cfg) return;
      const lv = Math.max(1, Math.min(35, Number(inp.value || 1)));
      inp.value = String(lv);
      const p = cfg.plans.find((x) => x.type === inp.dataset.type && Number(x.copy) === Number(inp.dataset.copy));
      if (p) p.target_level = lv;
      scheduleProfileSave();
      const row = inp.closest("tr");
      const curLv = bldLevels[`${inp.dataset.type}:${inp.dataset.copy}`];
      if (row && curLv !== undefined) row.classList.toggle("row-done", curLv >= lv);
    };
  });

  // Research controls
  const syncResOpts = () => {
    const liveRp = getRp();
    if (!liveRp) return;
    liveRp.even_research = $("res-even").checked;
    liveRp.use_queue = $("res-queue").checked;
    liveRp.interval_seconds = Math.max(3, Number($("res-interval").value || 25));
    scheduleProfileSave();
  };
  ["res-even", "res-queue", "res-interval"].forEach((id) => ($(id).onchange = syncResOpts));
  $("btn-res-all").onclick = () => {
    const liveRp = getRp();
    if (!liveRp) return;
    liveRp.plans.forEach((p) => (p.enabled = true));
    scheduleProfileSave();
    renderInternalTab(root);
  };
  $("btn-res-none").onclick = () => {
    const liveRp = getRp();
    if (!liveRp) return;
    liveRp.plans.forEach((p) => (p.enabled = false));
    scheduleProfileSave();
    renderInternalTab(root);
  };
  $("btn-res-set-all").onclick = () => {
    const liveRp = getRp();
    if (!liveRp) return;
    const lv = Math.max(1, Math.min(35, Number($("res-batch-lvl").value || 10)));
    liveRp.plans.forEach((p) => (p.target_level = lv));
    scheduleProfileSave();
    renderInternalTab(root);
  };
  root.querySelectorAll(".res-chk").forEach((chk) => {
    chk.onchange = () => {
      const liveRp = getRp();
      if (!liveRp) return;
      liveRp.plans[Number(chk.dataset.idx)].enabled = chk.checked;
      scheduleProfileSave();
    };
  });
  root.querySelectorAll(".res-tgt").forEach((inp) => {
    inp.onchange = () => {
      const liveRp = getRp();
      if (!liveRp) return;
      const idx = Number(inp.dataset.idx);
      const lv = Math.max(1, Math.min(35, Number(inp.value || 1)));
      inp.value = String(lv);
      liveRp.plans[idx].target_level = lv;
      scheduleProfileSave();
      const row = inp.closest("tr");
      const curLv = techLevels[liveRp.plans[idx].subject];
      if (row && curLv !== undefined) row.classList.toggle("row-done", curLv >= lv);
    };
  });
  root.querySelectorAll(".res-up").forEach((btn) => {
    btn.onclick = () => {
      const liveRp = getRp();
      if (!liveRp) return;
      const idx = Number(btn.dataset.idx);
      if (idx <= 0) return;
      const [item] = liveRp.plans.splice(idx, 1);
      liveRp.plans.splice(idx - 1, 0, item);
      scheduleProfileSave();
      renderInternalTab(root);
    };
  });
  root.querySelectorAll(".res-down").forEach((btn) => {
    btn.onclick = () => {
      const liveRp = getRp();
      if (!liveRp) return;
      const idx = Number(btn.dataset.idx);
      if (idx >= liveRp.plans.length - 1) return;
      const [item] = liveRp.plans.splice(idx, 1);
      liveRp.plans.splice(idx + 1, 0, item);
      scheduleProfileSave();
      renderInternalTab(root);
    };
  });

  updateRunningButtonsOnly();
}

// ---------------------------------------------------------------------------
// TAB 2: QUÂN GIỚI (CHẾ TẠO ĐA THÀNH)
// ---------------------------------------------------------------------------
const TIER_ROMAN = ["I", "II", "III", "IV", "V"];

function formatDurationShort(sec) {
  const s = Math.max(0, Math.round(Number(sec || 0)));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}g ${m}p ${rem}s`;
  if (m > 0) return `${m}p ${rem}s`;
  return `${rem}s`;
}

function getCraftCityList() {
  const map = new Map();
  for (const c of getKnownCities()) {
    map.set(String(c.id), c);
  }
  for (const [cid, cfg] of Object.entries(state.profile?.craft?.cities || {})) {
    if (!map.has(cid)) {
      map.set(cid, { id: cid, title: cfg.name || cid, level: 0, main: false });
    }
  }
  return Array.from(map.values());
}

function renderCraftTab(root) {
  const prevCraftCityScroll = root.querySelector("#craft-city-list")?.scrollTop;
  ensureCraftProfile(state.profile);
  const cp = state.profile.craft;
  const cities = getCraftCityList();
  const ensureCraftCityEntry = (targetCp, cid) => {
    if (!cid) return null;
    if (!targetCp.cities[cid]) {
      const meta = cities.find((c) => c.id === cid);
      targetCp.cities[cid] = {
        enabled: false,
        name: meta?.title || cid,
        plans: ensureAll16CraftPlans([]),
      };
    }
    return targetCp.cities[cid];
  };
  if (!state.selectedCraftCityId && cities.length) {
    state.selectedCraftCityId = cities[0].id;
  }
  const activeCityId = state.selectedCraftCityId || (cities[0]?.id || "");
  const activeCityMeta = cities.find((c) => c.id === activeCityId) || null;
  const cityCfg = ensureCraftCityEntry(cp, activeCityId);
  if (cityCfg) {
    cityCfg.plans = ensureAll16CraftPlans(cityCfg.plans);
  }
  const enabledCount = cities.filter((c) => !!cp.cities[c.id]?.enabled).length;
  const isSyncingActive = !!activeCityId && state.craftSyncLoadingCityId === activeCityId;

  let cityState = (activeCityId && state.stateByCity[activeCityId]) || null;
  if (!cityState && state.currentState && String(state.currentState.city?.id || "") === activeCityId) {
    cityState = state.currentState;
  }
  const workshops = cityState?.workshops || [];
  const craftJobs = cityState?.craft_jobs || [];
  const gearStatusMap = Object.fromEntries((cityState?.gear_status || []).map((g) => [g.id, g]));
  const resources = cityState?.resources || {};
  const workshopLabels = state.catalogs.workshops || {
    armory: "Xưởng Khôi Giáp",
    weapons: "Xưởng Vũ Khí",
    stables: "Xưởng Mã xa",
  };
  const gearsMeta = state.catalogs.gears || {};
  const idleByWorkshop = {};
  for (const w of workshops) {
    if (w.idle) idleByWorkshop[w.type] = (idleByWorkshop[w.type] || 0) + 1;
  }

  const cityChipsHtml = cities.length
    ? cities
        .map((c) => {
          const isEnabled = !!cp.cities[c.id]?.enabled;
          return `<div class="craft-city-chip ${c.id === activeCityId ? "selected" : ""} ${isEnabled ? "enabled" : ""}" data-cid="${esc(c.id)}">
            <label class="craft-city-toggle" title="Bật/tắt chế tạo ở ${esc(c.title)}">
              <input type="checkbox" class="craft-city-chk" data-cid="${esc(c.id)}" ${isEnabled ? "checked" : ""}>
            </label>
            <button type="button" class="craft-city-pick" data-cid="${esc(c.id)}" title="Xem xưởng &amp; quy hoạch của ${esc(c.title)}">
              <span class="craft-city-name">${esc(c.title)}</span>
              ${c.level ? `<span class="hint">Lv.${c.level}</span>` : ""}
            </button>
          </div>`;
        })
        .join("")
    : `<span class="hint">Chưa có thành trì — bấm "Tải xưởng &amp; kho".</span>`;

  const activeJobsHtml = craftJobs.length
    ? craftJobs
        .map((j) => {
          const remTxt = j.remaining_s != null ? formatDurationShort(j.remaining_s) : "—";
          const copyNum = Number(j.copy || 1);
          const copyLbl = copyNum >= 101 ? `Lô phụ #${copyNum}` : `#${copyNum}`;
          return `<tr>
            <td>${esc(j.workshop_label || j.workshop)} (${copyLbl})</td>
            <td><strong>${esc(j.label || j.item)}</strong></td>
            <td>${Number(j.amount || 0).toLocaleString("vi-VN")}</td>
            <td>${esc(remTxt)}</td>
            <td><button class="btn-danger btn-sm btn-craft-cancel" type="button" data-cmd="${esc(j.command || "")}">✖ Hủy</button></td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="5" class="hint" style="text-align:center;">Hiện chưa có mẻ nào đang chế tạo.</td></tr>`;

  const workshopsHtml = workshops.length
    ? workshops
        .map((w) => {
          let stHtml = `<span class="craft-badge-ok">Rảnh</span>`;
          if (w.blocked_reason) stHtml = `<span class="craft-badge-lock">${esc(w.blocked_reason)}</span>`;
          else if (w.active_job) stHtml = `<span style="color:#38bdf8;">Đang chế: ${Number(w.active_job.amount || 0).toLocaleString("vi-VN")} × ${esc(w.active_job.label || w.active_job.item)}</span>`;
          const kindLbl = w.copy >= 101 ? `Lô phụ #${w.copy}` : `#${w.copy}`;
          return `<tr>
            <td><strong>${esc(w.label || w.type)}</strong> (${kindLbl})</td>
            <td>Lv.${Number(w.level || 0)}</td>
            <td>${Number(w.max_batch || 0).toLocaleString("vi-VN")}</td>
            <td>+${Number(w.speed_bonus || 0)}%</td>
            <td>${stHtml}</td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="5" class="hint" style="text-align:center;">Chưa có dữ liệu xưởng — bấm "Tải xưởng &amp; kho".</td></tr>`;

  // Nhóm 16 kế hoạch theo 3 loại xưởng
  const groupKeys = ["armory", "weapons", "stables"];
  const groupedPlans = Object.fromEntries(groupKeys.map((k) => [k, []]));
  for (const p of cityCfg?.plans || []) {
    const ws = gearsMeta[p.gear_id]?.workshop || "";
    if (groupedPlans[ws]) groupedPlans[ws].push(p);
  }

  let planRowsHtml = "";
  for (const wsKey of groupKeys) {
    const wsTitle = workshopLabels[wsKey] || wsKey;
    const wsIdleCnt = idleByWorkshop[wsKey] || 0;
    const list = groupedPlans[wsKey] || [];
    planRowsHtml += `<tr class="group-row">
      <td colspan="7"><strong>${esc(wsTitle)}</strong> <span class="hint">· Xưởng rảnh: ${wsIdleCnt}</span></td>
    </tr>`;
    list.forEach((plan, idxInGroup) => {
      const meta = gearsMeta[plan.gear_id] || {};
      const st = gearStatusMap[plan.gear_id] || null;
      const tierStr = meta.type === "core" ? "Lõi" : (TIER_ROMAN[(meta.tier || 1) - 1] || String(meta.tier || 1));
      const stock = st ? Number(st.stock || 0) : 0;
      const crafting = st ? Number(st.crafting || 0) : 0;
      const unlocked = st ? !!st.unlocked : false;
      const reqText = st
        ? (unlocked
            ? `<span class="craft-badge-ok">Đã mở</span>`
            : `<span class="craft-badge-lock">Xưởng Lv.${st.required}${st.research_required ? ` · KK Lv.${st.research_required}` : ""}</span>`)
        : `<span class="hint">—</span>`;
      const targetNum = Number(plan.target_count || 0);
      const isDone = targetNum > 0 && stock + crafting >= targetNum;
      const defaultQty = st && st.max_affordable > 0 ? Math.min(st.max_affordable, Math.max(1, cp.min_batch_size || 10)) : 1;
      const canManual = st ? !!st.can_craft_now : false;
      planRowsHtml += `<tr class="${isDone ? "row-done" : ""}" data-gear="${esc(plan.gear_id)}">
        <td style="text-align:center;"><input type="checkbox" class="craft-chk" data-gear="${esc(plan.gear_id)}" ${plan.enabled ? "checked" : ""}></td>
        <td><strong>${esc(meta.label || plan.gear_id)}</strong> <span class="hint">(${esc(tierStr)})</span></td>
        <td>${reqText}</td>
        <td>${stock.toLocaleString("vi-VN")}</td>
        <td>${crafting.toLocaleString("vi-VN")}</td>
        <td>
          <input type="number" class="craft-target" data-gear="${esc(plan.gear_id)}" min="0" step="10" value="${targetNum}" style="width:92px;" title="0 = chế liên tục">
        </td>
        <td>
          <button class="btn-sm craft-up" type="button" data-ws="${esc(wsKey)}" data-gear="${esc(plan.gear_id)}" ${idxInGroup === 0 ? "disabled" : ""}>▲</button>
          <button class="btn-sm craft-down" type="button" data-ws="${esc(wsKey)}" data-gear="${esc(plan.gear_id)}" ${idxInGroup >= list.length - 1 ? "disabled" : ""}>▼</button>
          <span class="craft-manual-wrap">
            <input type="number" class="craft-manual-qty" data-gear="${esc(plan.gear_id)}" min="1" value="${defaultQty}" style="width:68px;">
            <button class="btn-primary btn-sm btn-craft-now" type="button" data-gear="${esc(plan.gear_id)}" ${canManual ? "" : "disabled"}>⚒️ Chế</button>
          </span>
        </td>
      </tr>`;
    });
  }

  root.innerHTML = `
    <div class="card">
      <div class="card-title">
        <span>⚒️ Điều khiển Tự động Chế tạo Quân giới</span>
        <button id="btn-tgl-craft" class="btn-success btn-sm" type="button">▶️ Bắt đầu Quân giới</button>
      </div>
      <div class="form-row">
        <label>Chu kỳ (s): <input id="craft-interval" type="number" min="3" max="3600" value="${Number(cp.interval_seconds || 20)}" style="width:72px;"></label>
        <label><input id="craft-even" type="checkbox" ${cp.even_craft ? "checked" : ""}> Chế đều (ưu tiên tồn thấp)</label>
        <label><input id="craft-keep-mon" type="checkbox" ${cp.keep_monitoring ? "checked" : ""}> Duy trì tồn kho (tự bù khi tụt)</label>
        <label>Mẻ tối thiểu: <input id="craft-min-batch" type="number" min="1" max="100000" value="${Number(cp.min_batch_size || 10)}" style="width:76px;"></label>
        <label>Mẻ tối đa (0=max): <input id="craft-max-batch" type="number" min="0" max="1000000" value="${Number(cp.max_batch_size || 0)}" style="width:86px;"></label>
      </div>
      <div class="hint" style="margin-bottom:4px;">🛡️ Dự trữ Tài nguyên tối thiểu (tác vụ tự động không được tiêu dưới mức này):</div>
      <div class="craft-reserve-grid">
        <label>Lương thực <input id="craft-rsv-grain" type="number" min="0" value="${Number(cp.reserve_grain || 0)}"></label>
        <label>Gỗ <input id="craft-rsv-wood" type="number" min="0" value="${Number(cp.reserve_wood || 0)}"></label>
        <label>Đá <input id="craft-rsv-stone" type="number" min="0" value="${Number(cp.reserve_stone || 0)}"></label>
        <label>Kim loại <input id="craft-rsv-iron" type="number" min="0" value="${Number(cp.reserve_iron || 0)}"></label>
        <label>Vàng <input id="craft-rsv-gold" type="number" min="0" value="${Number(cp.reserve_gold || 0)}"></label>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>
          🏰 Thành trì &amp; Đồng bộ Xưởng
          <span id="craft-enabled-summary" class="pill ${enabledCount > 0 ? "ok" : ""}">Đã bật ${enabledCount}/${cities.length} thành</span>
        </span>
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <button id="btn-craft-cities-all" class="btn-sm" type="button">☑ Chọn hết</button>
          <button id="btn-craft-cities-none" class="btn-sm" type="button">☐ Bỏ hết</button>
          <button id="btn-craft-sync" class="btn-primary btn-sm" type="button">${isSyncingActive ? "⏳ Đang tải..." : "🔄 Tải xưởng &amp; kho"}</button>
        </div>
      </div>
      <div id="craft-city-list" class="craft-city-grid">${cityChipsHtml}</div>
      <div class="form-row" style="margin-bottom:0;">
        <span>Đang xem: <strong>${esc(activeCityMeta?.title || activeCityId || "Chưa chọn thành")}</strong></span>
        ${cityCfg ? `<label><input id="craft-city-enabled" type="checkbox" ${cityCfg.enabled ? "checked" : ""}> Bật chế tạo ở thành này</label>` : ""}
        <span class="hint" style="margin:0;">
          Tài nguyên: Lương ${Number(resources.grain || 0).toLocaleString("vi-VN")} ·
          Gỗ ${Number(resources.wood || 0).toLocaleString("vi-VN")} ·
          Đá ${Number(resources.stone || 0).toLocaleString("vi-VN")} ·
          KL ${Number(resources.iron || 0).toLocaleString("vi-VN")} ·
          Vàng ${Number(resources.gold || 0).toLocaleString("vi-VN")}
        </span>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-title"><span>🔥 Mẻ đang chế tạo</span><span class="hint">Hủy không hoàn tài nguyên</span></div>
        <div class="table-wrap" style="max-height:220px;">
          <table>
            <thead><tr><th>Xưởng</th><th>Quân giới</th><th>SL</th><th>Còn lại</th><th>Thao tác</th></tr></thead>
            <tbody>${activeJobsHtml}</tbody>
          </table>
        </div>
      </div>
      <div class="card">
        <div class="card-title"><span>🏭 Danh sách Xưởng trong thành</span><span class="hint">${workshops.length} xưởng</span></div>
        <div class="table-wrap" style="max-height:220px;">
          <table>
            <thead><tr><th>Xưởng</th><th>Cấp</th><th>Max/mẻ</th><th>Tốc độ</th><th>Trạng thái</th></tr></thead>
            <tbody>${workshopsHtml}</tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>📋 Quy hoạch Quân giới (16 loại)</span>
        <span class="hint">Mục tiêu <code>0</code> = chế liên tục · <code>&gt; 0</code> = mục tiêu tồn kho</span>
      </div>
      <div class="table-wrap" style="max-height:520px;">
        <table>
          <thead>
            <tr>
              <th style="width:42px;text-align:center;">Bật</th>
              <th>Quân giới</th>
              <th>Mở khóa</th>
              <th>Tồn kho</th>
              <th>Đang chế</th>
              <th>Mục tiêu</th>
              <th>Ưu tiên &amp; Chế ngay</th>
            </tr>
          </thead>
          <tbody>${planRowsHtml}</tbody>
        </table>
      </div>
    </div>
  `;

  // Khôi phục vị trí cuộn danh sách thành sau khi render lại
  if (prevCraftCityScroll !== undefined && $("craft-city-list")) {
    $("craft-city-list").scrollTop = prevCraftCityScroll;
  }

  // Gắn sự kiện điều khiển
  $("btn-tgl-craft").onclick = () => toggleTask("craft");
  $("btn-craft-sync").onclick = () => syncCraft(state.selectedCraftCityId || activeCityId);
  const getCp = () => {
    ensureCraftProfile(state.profile);
    return state.profile.craft;
  };
  const getCityCfg = () => {
    const liveCp = getCp();
    const cid = state.selectedCraftCityId || activeCityId;
    return cid ? liveCp.cities[cid] : null;
  };
  const syncCraftCityToggleUi = () => {
    const liveCp = getCp();
    const liveActiveId = state.selectedCraftCityId || activeCityId;
    let cnt = 0;
    for (const c of cities) {
      if (liveCp.cities[c.id]?.enabled) cnt += 1;
    }
    const summaryEl = $("craft-enabled-summary");
    if (summaryEl) {
      summaryEl.textContent = `Đã bật ${cnt}/${cities.length} thành`;
      summaryEl.className = `pill ${cnt > 0 ? "ok" : ""}`;
    }
    root.querySelectorAll(".craft-city-chip").forEach((chip) => {
      const cid = chip.dataset.cid;
      const isEn = !!liveCp.cities[cid]?.enabled;
      chip.classList.toggle("enabled", isEn);
      const chk = chip.querySelector(".craft-city-chk");
      if (chk) chk.checked = isEn;
    });
    const activeChk = $("craft-city-enabled");
    if (activeChk && liveActiveId) {
      activeChk.checked = !!liveCp.cities[liveActiveId]?.enabled;
    }
  };
  const setCityCraftEnabled = (cid, enabled) => {
    if (!cid) return;
    const liveCp = getCp();
    const cfg = ensureCraftCityEntry(liveCp, cid);
    if (!cfg) return;
    cfg.enabled = !!enabled;
    syncCraftCityToggleUi();
    scheduleProfileSave();
  };
  if ($("craft-city-enabled")) {
    $("craft-city-enabled").onchange = (e) => {
      setCityCraftEnabled(state.selectedCraftCityId || activeCityId, e.target.checked);
    };
  }
  root.querySelectorAll(".craft-city-toggle").forEach((lbl) => {
    lbl.onclick = (e) => e.stopPropagation();
  });
  root.querySelectorAll(".craft-city-chk").forEach((chk) => {
    chk.onchange = () => {
      setCityCraftEnabled(chk.dataset.cid, chk.checked);
    };
  });
  if ($("btn-craft-cities-all")) {
    $("btn-craft-cities-all").onclick = () => {
      const liveCp = getCp();
      for (const c of cities) {
        const cfg = ensureCraftCityEntry(liveCp, c.id);
        if (cfg) cfg.enabled = true;
      }
      for (const cfg of Object.values(liveCp.cities)) {
        cfg.enabled = true;
      }
      syncCraftCityToggleUi();
      scheduleProfileSave();
    };
  }
  if ($("btn-craft-cities-none")) {
    $("btn-craft-cities-none").onclick = () => {
      const liveCp = getCp();
      for (const c of cities) {
        const cfg = ensureCraftCityEntry(liveCp, c.id);
        if (cfg) cfg.enabled = false;
      }
      for (const cfg of Object.values(liveCp.cities)) {
        cfg.enabled = false;
      }
      syncCraftCityToggleUi();
      scheduleProfileSave();
    };
  }
  root.querySelectorAll(".craft-city-pick").forEach((btn) => {
    btn.onclick = () => {
      const cid = btn.dataset.cid;
      if (!cid) return;
      state.selectedCraftCityId = cid;
      ensureCraftCityEntry(getCp(), cid);
      if (state.stateByCity[cid]?.workshops) {
        state.craftSyncSeq += 1;
        state.craftSyncLoadingCityId = "";
        state.currentState = state.stateByCity[cid];
        renderCraftTab(root);
      } else {
        state.craftSyncLoadingCityId = cid;
        renderCraftTab(root);
        syncCraft(cid, { silent: true });
      }
    };
  });
  const bindNum = (id, key, minV, maxV = null) => {
    const el = $(id);
    if (!el) return;
    el.onchange = () => {
      const raw = Number(el.value);
      let v = Number.isFinite(raw) ? Math.floor(raw) : minV;
      if (v < minV) v = minV;
      if (maxV !== null && v > maxV) v = maxV;
      const liveCp = getCp();
      liveCp[key] = v;
      if (key === "min_batch_size" && liveCp.max_batch_size > 0 && liveCp.max_batch_size < v) {
        liveCp.max_batch_size = v;
        if ($("craft-max-batch")) $("craft-max-batch").value = String(v);
      } else if (key === "max_batch_size" && v > 0 && v < liveCp.min_batch_size) {
        v = liveCp.min_batch_size;
        liveCp.max_batch_size = v;
      }
      el.value = String(v);
      scheduleProfileSave();
    };
  };
  bindNum("craft-interval", "interval_seconds", 3, 3600);
  bindNum("craft-min-batch", "min_batch_size", 1, 100000);
  bindNum("craft-max-batch", "max_batch_size", 0, 1000000);
  bindNum("craft-rsv-grain", "reserve_grain", 0);
  bindNum("craft-rsv-wood", "reserve_wood", 0);
  bindNum("craft-rsv-stone", "reserve_stone", 0);
  bindNum("craft-rsv-iron", "reserve_iron", 0);
  bindNum("craft-rsv-gold", "reserve_gold", 0);
  $("craft-even").onchange = (e) => { getCp().even_craft = e.target.checked; scheduleProfileSave(); };
  $("craft-keep-mon").onchange = (e) => { getCp().keep_monitoring = e.target.checked; scheduleProfileSave(); };

  root.querySelectorAll(".craft-chk").forEach((chk) => {
    chk.onchange = () => {
      const cfg = getCityCfg();
      if (!cfg) return;
      const p = cfg.plans.find((it) => it.gear_id === chk.dataset.gear);
      if (p) p.enabled = chk.checked;
      scheduleProfileSave();
    };
  });
  root.querySelectorAll(".craft-target").forEach((inp) => {
    inp.onchange = () => {
      const cfg = getCityCfg();
      if (!cfg) return;
      const val = Math.max(0, Math.floor(Number(inp.value || 0)));
      inp.value = String(val);
      const p = cfg.plans.find((it) => it.gear_id === inp.dataset.gear);
      if (p) p.target_count = val;
      scheduleProfileSave();
      const row = inp.closest("tr");
      const st = gearStatusMap[inp.dataset.gear];
      if (row && st) {
        row.classList.toggle("row-done", val > 0 && (st.stock + st.crafting) >= val);
      }
    };
  });
  const moveCraftPlan = (wsKey, gearId, delta) => {
    const cfg = getCityCfg();
    if (!cfg) return;
    const sameWsIdxs = [];
    cfg.plans.forEach((p, idx) => {
      if ((gearsMeta[p.gear_id]?.workshop || "") === wsKey) sameWsIdxs.push(idx);
    });
    const pos = sameWsIdxs.findIndex((i) => cfg.plans[i].gear_id === gearId);
    const tgtPos = pos + delta;
    if (pos < 0 || tgtPos < 0 || tgtPos >= sameWsIdxs.length) return;
    const iA = sameWsIdxs[pos];
    const iB = sameWsIdxs[tgtPos];
    const tmp = cfg.plans[iA];
    cfg.plans[iA] = cfg.plans[iB];
    cfg.plans[iB] = tmp;
    scheduleProfileSave();
    renderCraftTab(root);
  };
  root.querySelectorAll(".craft-up").forEach((btn) => {
    btn.onclick = () => moveCraftPlan(btn.dataset.ws, btn.dataset.gear, -1);
  });
  root.querySelectorAll(".craft-down").forEach((btn) => {
    btn.onclick = () => moveCraftPlan(btn.dataset.ws, btn.dataset.gear, 1);
  });
  root.querySelectorAll(".btn-craft-now").forEach((btn) => {
    btn.onclick = async () => {
      const gid = btn.dataset.gear;
      const qtyInp = root.querySelector(`.craft-manual-qty[data-gear="${CSS.escape(gid)}"]`);
      const rawQty = Number(qtyInp?.value);
      if (!Number.isFinite(rawQty) || Math.floor(rawQty) < 1) {
        showToast("Số lượng chế tạo phải là số nguyên >= 1.", "error");
        return;
      }
      const qty = Math.floor(rawQty);
      const reqKey = state.currentKey;
      const reqSeq = state.selectSeq;
      btn.disabled = true;
      try {
        const res = await api(`/api/accounts/${encKey(reqKey)}/craft/start`, {
          method: "POST",
          body: JSON.stringify({ gear_id: gid, quantity: qty, city_id: activeCityId }),
        });
        if (state.currentKey !== reqKey || state.selectSeq !== reqSeq || state.addingNew) return;
        state.currentState = res.state;
        if (res.state?.city?.id) state.stateByCity[res.state.city.id] = res.state;
        showToast(`Đã chế tạo ${Number(res.crafted.quantity).toLocaleString("vi-VN")} × ${res.crafted.label}.`, "success");
        if (state.activeTab === "craft") renderCraftTab(root);
      } catch (err) {
        if (state.currentKey === reqKey && state.selectSeq === reqSeq) {
          showToast(`Lỗi chế tạo: ${err.message}`, "error");
          btn.disabled = false;
        }
      }
    };
  });
  root.querySelectorAll(".btn-craft-cancel").forEach((btn) => {
    btn.onclick = async () => {
      const cmd = btn.dataset.cmd;
      if (!cmd) return;
      if (!window.confirm("Bạn chắc chắn muốn hủy mẻ chế tạo này? Tài nguyên đã tiêu hao sẽ KHÔNG được hoàn trả.")) return;
      const reqKey = state.currentKey;
      const reqSeq = state.selectSeq;
      btn.disabled = true;
      try {
        const res = await api(`/api/accounts/${encKey(reqKey)}/craft/cancel`, {
          method: "POST",
          body: JSON.stringify({ command: cmd, city_id: activeCityId }),
        });
        if (state.currentKey !== reqKey || state.selectSeq !== reqSeq || state.addingNew) return;
        state.currentState = res.state;
        if (res.state?.city?.id) state.stateByCity[res.state.city.id] = res.state;
        showToast("Đã hủy mẻ chế tạo.", "success");
        if (state.activeTab === "craft") renderCraftTab(root);
      } catch (err) {
        if (state.currentKey === reqKey && state.selectSeq === reqSeq) {
          showToast(`Lỗi hủy chế tạo: ${err.message}`, "error");
          btn.disabled = false;
        }
      }
    };
  });

  updateRunningButtonsOnly();
}

// ---------------------------------------------------------------------------
// TAB 3: THẢO PHẠT & BIÊN CHẾ QUÂN ĐỘI
// ---------------------------------------------------------------------------
function getTpCityState() {
  const cid = state.profile?.thao_phat?.city_id || "";
  if (cid && state.stateByCity[cid]) return state.stateByCity[cid];
  return state.currentState || null;
}

function getMilitaryCityState(cityIdOverride = null) {
  if (cityIdOverride) {
    return (
      state.stateByCity[cityIdOverride] ||
      (state.currentState?.city?.id === cityIdOverride ? state.currentState : null)
    );
  }
  return getTpCityState();
}

function dedupeArmyIds(ids) {
  const seen = new Set();
  const out = [];
  for (const raw of ids || []) {
    const id = String(raw ?? "").trim();
    if (id && !seen.has(id)) {
      seen.add(id);
      out.push(id);
    }
  }
  return out;
}

function sortArmiesByOrder(armies, orderIds) {
  const list = armies || [];
  const byId = new Map(list.map((a) => [String(a.id), a]));
  const ordered = [];
  const used = new Set();
  for (const rawId of dedupeArmyIds(orderIds)) {
    const a = byId.get(rawId);
    if (a) {
      ordered.push(a);
      used.add(rawId);
    }
  }
  for (const a of list) {
    const aid = String(a.id);
    if (!used.has(aid)) ordered.push(a);
  }
  return ordered;
}

function toggleArmyIdInOrder(orderIds, armyId, checked) {
  const aid = String(armyId ?? "").trim();
  const clean = dedupeArmyIds(orderIds);
  if (!aid) return clean;
  if (checked) {
    return clean.includes(aid) ? clean : [...clean, aid];
  }
  return clean.filter((x) => x !== aid);
}

function moveArmyIdInOrder(orderIds, armyId, delta) {
  const aid = String(armyId ?? "").trim();
  const clean = dedupeArmyIds(orderIds);
  const idx = clean.indexOf(aid);
  if (idx < 0) return clean;
  const nextIdx = idx + delta;
  if (nextIdx < 0 || nextIdx >= clean.length) return clean;
  [clean[idx], clean[nextIdx]] = [clean[nextIdx], clean[idx]];
  return clean;
}

function filterOrderByPresentArmies(orderIds, presentIds) {
  const present = new Set((presentIds || []).map((x) => String(x)));
  if (present.size === 0) return dedupeArmyIds(orderIds);
  return dedupeArmyIds(orderIds).filter((id) => present.has(id));
}

function renderOrderSlotCell(orderIndex, totalSelected, armyId, upCls, downCls) {
  if (orderIndex < 0) {
    return `<td class="center army-order-cell"><span class="hint" style="margin:0;">—</span></td>`;
  }
  const upDis = orderIndex === 0 ? "disabled" : "";
  const dnDis = orderIndex >= totalSelected - 1 ? "disabled" : "";
  return `<td class="center army-order-cell">
    <div class="army-order-wrap">
      <span class="army-slot-badge">#${orderIndex + 1}</span>
      <button type="button" class="btn-sm army-ord-btn ${upCls}" data-aid="${esc(armyId)}" title="Đưa lên trước" ${upDis}>▲</button>
      <button type="button" class="btn-sm army-ord-btn ${downCls}" data-aid="${esc(armyId)}" title="Đưa xuống sau" ${dnDis}>▼</button>
    </div>
  </td>`;
}

function formatTroopTarget(targetObj) {
  if (!targetObj) return "—";
  const kinds = state.catalogs.troop_kinds || { infantry: "Bộ binh", archery: "Cung thủ", cavalry: "Kỵ binh", siege: "Công thành xa" };
  const shortMap = { infantry: "Bộ", archery: "Cung", cavalry: "Kỵ", siege: "Xa" };
  const order = state.catalogs.troop_order || ["infantry", "archery", "cavalry", "siege"];
  const parts = order
    .filter((k) => Number(targetObj[k] || 0) > 0)
    .map((k) => `${shortMap[k] || kinds[k] || k} ${fmtNum(targetObj[k])}`);
  return parts.length ? parts.join(" · ") : "—";
}

function scaleSharedCountsJs(weights, maxTotal) {
  const keys = ["infantry", "cavalry", "archery"];
  const cap = Math.max(0, Math.floor(Number(maxTotal || 0)));
  const clean = {};
  let total = 0;
  for (const k of keys) {
    clean[k] = Math.max(0, Math.floor(Number(weights?.[k] || 0)));
    total += clean[k];
  }
  if (cap <= 0 || total <= 0) return { infantry: 0, cavalry: 0, archery: 0 };
  if (total <= cap) return { ...clean };
  const raw = {};
  const floored = {};
  let sumFloor = 0;
  for (const k of keys) {
    raw[k] = (clean[k] * cap) / total;
    floored[k] = Math.floor(raw[k]);
    sumFloor += floored[k];
  }
  let rem = cap - sumFloor;
  const order = [...keys].sort((a, b) => {
    const diff = (raw[b] - floored[b]) - (raw[a] - floored[a]);
    if (Math.abs(diff) > 1e-12) return diff;
    if (clean[b] !== clean[a]) return clean[b] - clean[a];
    return keys.indexOf(a) - keys.indexOf(b);
  });
  for (const k of order) {
    if (rem <= 0) break;
    if (clean[k] > 0) {
      floored[k] += 1;
      rem -= 1;
    }
  }
  return floored;
}

function formatSharedTargetPreview(army, sharedTargets) {
  const base = {
    infantry: Math.max(0, Math.floor(Number(sharedTargets?.infantry || 0))),
    cavalry: Math.max(0, Math.floor(Number(sharedTargets?.cavalry || 0))),
    archery: Math.max(0, Math.floor(Number(sharedTargets?.archery || 0))),
  };
  const total = base.infantry + base.cavalry + base.archery;
  if (total <= 0) return "—";
  const cap = Math.max(0, Math.floor(Number(army?.capacity || 0)));
  const scaled = cap > 0 && total > cap;
  const eff = scaled ? scaleSharedCountsJs(base, cap) : base;
  const shortMap = { infantry: "Bộ", cavalry: "Kỵ", archery: "Cung" };
  const parts = ["infantry", "cavalry", "archery"]
    .filter((k) => Number(eff[k] || 0) > 0)
    .map((k) => `${shortMap[k]} ${fmtNum(eff[k])}`);
  const txt = parts.length ? parts.join(" · ") : "—";
  return scaled ? `${txt} (co theo sức chứa)` : txt;
}

function normalizeGearSigJs(gear) {
  const arr = [gear?.[0] || null, gear?.[1] || null, gear?.[2] || null];
  const subs = [arr[1], arr[2]].sort((a, b) => (a || "").localeCompare(b || ""));
  return JSON.stringify([arr[0], subs[0], subs[1]]);
}

function closeMilitaryModal() {
  const m = $("military-modal");
  if (m) m.classList.add("hidden");
  if ($("mil-modal-body")) $("mil-modal-body").innerHTML = "";
  if ($("mil-modal-footer")) $("mil-modal-footer").innerHTML = "";
}

function openMilitaryModal(title, bodyHtml, footerHtml) {
  const m = $("military-modal");
  if (!m) return;
  $("mil-modal-title").textContent = title;
  $("mil-modal-body").innerHTML = bodyHtml;
  $("mil-modal-footer").innerHTML = footerHtml;
  $("btn-mil-modal-close").onclick = closeMilitaryModal;
  m.classList.remove("hidden");
}

function applyMilitaryResponseState(res) {
  if (res?.profile) {
    state.profile = res.profile;
  }
  if (res?.state) {
    state.currentState = res.state;
    if (res.state.city?.id) {
      state.stateByCity[res.state.city.id] = res.state;
    }
  }
}

async function loadMilitaryCityState(cityId, { render = true } = {}) {
  if (!state.currentKey) return null;
  const qs = cityId ? `?city_id=${encodeURIComponent(cityId)}` : "";
  try {
    const s = await api(`/api/accounts/${encKey(state.currentKey)}/state${qs}`);
    state.currentState = s;
    if (s.city?.id) state.stateByCity[s.city.id] = s;
    if (render) renderActiveTab();
    return s;
  } catch (err) {
    showToast(`Không tải được quân đội: ${err.message}`, "error");
    return null;
  }
}

function openSaveArmyModal(existingArmy = null, opts = {}) {
  const isBm = opts.source === "binhman" || opts.source === "goiman";
  const cs = getMilitaryCityState(opts.cityId || null);
  const mil = cs?.military;
  if (!mil) {
    showToast('Vui lòng bấm "Tải quân" trước khi biên chế đội quân.', "error");
    return;
  }
  const tp = state.profile?.thao_phat || {};
  const cityId = opts.cityId || tp.city_id || cs?.city?.id || "";
  const isEdit = !!existingArmy;
  const order = state.catalogs.troop_order || ["infantry", "archery", "cavalry", "siege"];
  const kinds = state.catalogs.troop_kinds || { infantry: "Bộ binh", archery: "Cung thủ", cavalry: "Kỵ binh", siege: "Công thành xa" };
  const weights = state.catalogs.troop_load_weight || { infantry: 1, archery: 1, cavalry: 1, siege: 5 };
  const fmts = state.catalogs.army_formations || { truy: "Trùy hình", co: "Cơ hình", "ngu-lan": "Ngư Lân", cau: "Câu hình", "hac-duc": "Hạc Dực" };
  const tacs = state.catalogs.army_tactics || { balanced: "Đánh thường", assault: "Mãnh kích", guard: "Cố thủ", duel: "Đơn đấu" };
  const plans = state.catalogs.army_default_plans || { "": "Không dùng" };
  const retreatOpts = state.catalogs.army_retreat_options || [0, 10, 20, 30, 40, 50, 60, 70, 80, 90];

  const curAid = existingArmy?.id || "";
  const officers = mil.officers || [];
  const freeVo = officers.filter(
    (o) => o.kind === "Võ" && !o.unavailable && (!o.assigned_army_id || o.assigned_army_id === curAid),
  );
  const freeVan = officers.filter(
    (o) => o.kind === "Văn" && !o.unavailable && (!o.assigned_army_id || o.assigned_army_id === curAid),
  );

  if (!freeVo.length) {
    showToast("Không còn Võ tướng rảnh để biên chế đội quân.", "error");
    return;
  }

  const reserveMap = Object.fromEntries((mil.recruits || []).map((r) => [r.id, Number(r.count || 0)]));
  const gearStock = Object.fromEntries((mil.gear_pieces || []).map((g) => [g.id, Number(g.count || 0)]));
  const curCounts = existingArmy?.counts || { infantry: 0, archery: 0, cavalry: 0, siege: 0 };

  const selectedVoId = existingArmy?.officer || freeVo[0]?.id || "";
  const selectedVanId = existingArmy?.advisor || "";
  const voOpts = freeVo
    .map((o) => `<option value="${esc(o.id)}" data-cap="${o.capacity}" ${o.id === selectedVoId ? "selected" : ""}>${esc(o.title)} (Lv.${o.level} · Sức chứa ${fmtNum(o.capacity)})</option>`)
    .join("");
  const vanOpts = [
    `<option value="" ${!selectedVanId ? "selected" : ""}>— Không dùng Mưu sĩ —</option>`,
    ...freeVan.map((o) => `<option value="${esc(o.id)}" ${o.id === selectedVanId ? "selected" : ""}>${esc(o.title)} (Lv.${o.level})</option>`),
  ].join("");
  const retOptsHtml = retreatOpts
    .map((v) => `<option value="${v}" ${Number(existingArmy?.retreatBelow || 0) === v ? "selected" : ""}>${v ? `${v}%` : "Tắt"}</option>`)
    .join("");

  const body = `
    <div class="mil-grid-2">
      <div class="field">
        <label>Võ tướng</label>
        <select id="mil-sa-officer">${voOpts}</select>
      </div>
      <div class="field">
        <label>Mưu sĩ</label>
        <select id="mil-sa-advisor">${vanOpts}</select>
      </div>
    </div>
    <div class="mil-summary-bar" id="mil-sa-cap-bar"></div>
    <div class="mil-grid-4">
      ${order
        .map((fam) => {
          const resCnt = reserveMap[fam] || 0;
          const ownCnt = Number(curCounts[fam] || 0);
          return `<div class="field">
            <label>${esc(kinds[fam] || fam)}${fam === "siege" ? " (5 chỗ/xe)" : ""}</label>
            <input id="mil-sa-cnt-${fam}" class="mil-sa-cnt" data-fam="${fam}" type="number" min="0" value="${ownCnt}">
            <small class="hint" style="margin:0;">Dự bị: ${fmtNum(resCnt)} · Có sẵn: ${fmtNum(ownCnt)}</small>
          </div>`;
        })
        .join("")}
    </div>
    <div class="mil-grid-2">
      <div class="field"><label>Trận hình mặc định</label><select id="mil-sa-fmt">${optsHtml(fmts, existingArmy?.defaultFormation || "truy")}</select></div>
      <div class="field"><label>Lệnh chiến thuật</label><select id="mil-sa-tac">${optsHtml(tacs, existingArmy?.defaultTactic || "balanced")}</select></div>
      <div class="field"><label>Rút khi còn ≤</label><select id="mil-sa-ret">${retOptsHtml}</select></div>
      <div class="field" id="mil-sa-plan-wrap"><label>Mưu kế mặc định</label><select id="mil-sa-plan">${optsHtml(plans, existingArmy?.defaultPlan || "")}</select></div>
    </div>
    <div class="form-row" style="margin:6px 0 0;${isBm ? "display:none;" : ""}">
      <label><input id="mil-sa-upd-target" type="checkbox" ${isBm ? "" : "checked"}> Cập nhật làm Định mức Biên chế</label>
      <label><input id="mil-sa-auto-sel" type="checkbox" ${!isEdit && !isBm ? "checked" : ""}> Tick chọn xuất kích Thảo phạt</label>
    </div>
    <p id="mil-sa-err" class="hint" style="color:#f87171;margin:6px 0 0;"></p>
  `;
  const footer = `
    <button id="btn-mil-sa-cancel" type="button" class="btn-sm">Hủy</button>
    <button id="btn-mil-sa-submit" type="button" class="btn-primary btn-sm">💾 ${isEdit ? "Lưu thay đổi" : "Lập đội quân"}</button>
  `;
  openMilitaryModal(isEdit ? `✏️ Sửa biên chế: ${existingArmy.officerTitle || curAid}` : "➕ Lập Đội quân mới", body, footer);

  const calcGearCapForExisting = (fam, otherCounts) => {
    if (!existingArmy?.groups?.length) return null;
    const avail = { ...gearStock };
    const common = {};
    for (const g of existingArmy.groups) {
      const k = g.kind;
      const cnt = Number(g.count || 0);
      const slots = g.gear || [null, null, null];
      for (const gid of slots) {
        if (gid) avail[gid] = (avail[gid] || 0) + cnt;
      }
      if (!common[k]) common[k] = [...slots];
      else common[k] = common[k].map((x, i) => (slots[i] === x ? x : null));
    }
    for (const [k, cnt] of Object.entries(otherCounts)) {
      if (k === fam || cnt <= 0) continue;
      for (const gid of common[k] || []) {
        if (gid) avail[gid] = (avail[gid] || 0) - cnt;
      }
    }
    const tSlots = (common[fam] || []).filter(Boolean);
    if (!tSlots.length) return null;
    const freq = {};
    tSlots.forEach((gid) => (freq[gid] = (freq[gid] || 0) + 1));
    let minCap = Infinity;
    for (const [gid, n] of Object.entries(freq)) {
      minCap = Math.min(minCap, Math.max(0, Math.floor((avail[gid] || 0) / n)));
    }
    return minCap === Infinity ? null : minCap;
  };

  const refreshCalc = () => {
    const offSel = $("mil-sa-officer");
    const cap = Number(offSel.selectedOptions[0]?.dataset?.cap || 0);
    const hasAdv = !!$("mil-sa-advisor").value;
    $("mil-sa-plan-wrap").style.display = hasAdv ? "" : "none";
    if (!hasAdv) $("mil-sa-plan").value = "";
    const vals = {};
    let load = 0;
    let total = 0;
    for (const fam of order) {
      const v = Math.max(0, Math.floor(Number($(`mil-sa-cnt-${fam}`).value || 0)));
      vals[fam] = v;
      load += v * (weights[fam] || 1);
      total += v;
    }
    let warn = "";
    for (const fam of order) {
      const maxRes = (reserveMap[fam] || 0) + Number(curCounts[fam] || 0);
      if (vals[fam] > maxRes) {
        warn = `${kinds[fam]} vượt quân dự bị + sẵn có (tối đa ${fmtNum(maxRes)}).`;
        break;
      }
      const gCap = calcGearCapForExisting(fam, vals);
      if (gCap !== null && vals[fam] > gCap) {
        warn = `${kinds[fam]} vượt tồn kho Quân giới đang mặc (tối đa ${fmtNum(gCap)}).`;
        break;
      }
    }
    if (!warn && cap > 0 && load > cap) warn = `Vượt sức chứa Võ tướng (${fmtNum(load)} / ${fmtNum(cap)}).`;
    if (!warn && total <= 0) warn = "Cần ít nhất 1 binh chủng > 0.";
    $("mil-sa-cap-bar").innerHTML = `<span>Sức chứa: <strong style="color:${load > cap ? "#f87171" : "#4ade80"}">${fmtNum(load)} / ${fmtNum(cap)}</strong></span><span>Tổng quân: <strong>${fmtNum(total)}</strong></span>`;
    $("mil-sa-err").textContent = warn;
    $("btn-mil-sa-submit").disabled = !!warn;
  };

  $("mil-sa-officer").onchange = refreshCalc;
  $("mil-sa-advisor").onchange = refreshCalc;
  order.forEach((fam) => ($(`mil-sa-cnt-${fam}`).oninput = refreshCalc));
  $("btn-mil-sa-cancel").onclick = closeMilitaryModal;
  $("btn-mil-sa-submit").onclick = async () => {
    const units = {};
    order.forEach((fam) => (units[fam] = Math.max(0, Math.floor(Number($(`mil-sa-cnt-${fam}`).value || 0)))));
    $("btn-mil-sa-submit").disabled = true;
    try {
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/military/save-army`, {
        method: "POST",
        body: JSON.stringify({
          city_id: cityId,
          army_id: curAid,
          officer_id: $("mil-sa-officer").value,
          advisor_id: $("mil-sa-advisor").value || null,
          units,
          default_formation: $("mil-sa-fmt").value,
          default_tactic: $("mil-sa-tac").value,
          retreat_below: Number($("mil-sa-ret").value || 0),
          default_plan: $("mil-sa-plan").value || "",
          update_target: isBm ? false : $("mil-sa-upd-target").checked,
          auto_select: isBm ? false : $("mil-sa-auto-sel").checked,
        }),
      });
      applyMilitaryResponseState(res);
      closeMilitaryModal();
      showToast(isEdit ? "Đã lưu biên chế đội quân." : "Đã lập đội quân mới.", "success");
      if (opts.onAfter) await opts.onAfter(res);
      else renderActiveTab();
    } catch (err) {
      $("mil-sa-err").textContent = err.message;
      $("btn-mil-sa-submit").disabled = false;
    }
  };
  refreshCalc();
}

function openEquipArmyModal(army, opts = {}) {
  const cs = getMilitaryCityState(opts.cityId || null);
  const mil = cs?.military;
  if (!mil) return;
  const cityId = opts.cityId || state.profile?.thao_phat?.city_id || cs?.city?.id || "";
  const kinds = state.catalogs.troop_kinds || { infantry: "Bộ binh", archery: "Cung thủ", cavalry: "Kỵ binh", siege: "Công thành xa" };
  const mainGearTypes = state.catalogs.troop_main_gear_type || { infantry: "armor", archery: "weapon", cavalry: "mount", siege: "core" };
  const pieces = mil.gear_pieces || [];
  const baseStock = Object.fromEntries(pieces.map((p) => [p.id, Number(p.count || 0)]));

  // Gom theo binh chủng giống hàm cy() của server
  const rows = [];
  const seenKind = new Set();
  for (const g of army.groups || []) {
    if (seenKind.has(g.kind)) continue;
    seenKind.add(g.kind);
    const same = (army.groups || []).filter((x) => x.kind === g.kind);
    const totalCnt = same.reduce((s, x) => s + Number(x.count || 0), 0);
    for (const x of same) {
      for (const gid of x.gear || []) {
        if (gid) baseStock[gid] = (baseStock[gid] || 0) + Number(x.count || 0);
      }
    }
    const commonGear = [0, 1, 2].map((i) => {
      const v0 = same[0]?.gear?.[i] || null;
      return same.every((x) => (x.gear?.[i] || null) === v0) ? v0 : null;
    });
    rows.push({ kind: g.kind, unit: g.unit || `${g.kind}_1`, count: totalCnt, gear: commonGear });
  }
  if (!rows.length) {
    showToast("Đội quân này chưa có binh chủng nào để trang bị.", "info");
    return;
  }

  const body = `
    <p class="hint" style="margin-top:0;">Chọn Quân giới từ kho thành cho từng binh chủng (số tồn kho được tính trừ tự động theo các ô đang chọn).</p>
    ${rows
      .map(
        (r, rIdx) => `
        <div class="mil-kit-row" data-row="${rIdx}">
          <div class="mil-kit-title"><span>${esc(kinds[r.kind] || r.kind)}</span><span>${fmtNum(r.count)} quân</span></div>
          <div class="mil-kit-slots">
            ${
              r.kind === "siege"
                ? `<label>Ô chính (Lõi)<select class="mil-eq-sel" data-row="${rIdx}" data-slot="0"></select></label><div></div><div></div>`
                : [0, 1, 2]
                    .map(
                      (si) => `<label>${si === 0 ? "Ô chính" : `Ô phụ ${si}`}<select class="mil-eq-sel" data-row="${rIdx}" data-slot="${si}"></select></label>`,
                    )
                    .join("")
            }
          </div>
        </div>`,
      )
      .join("")}
    <p id="mil-eq-err" class="hint" style="color:#f87171;margin:6px 0 0;"></p>
  `;
  const footer = `
    <button id="btn-mil-eq-cancel" type="button" class="btn-sm">Hủy</button>
    <button id="btn-mil-eq-save" type="button" class="btn-primary btn-sm">💾 Lưu Quân giới</button>
  `;
  openMilitaryModal(`🛡️ Quân giới: ${army.officerTitle || army.id}`, body, footer);

  const renderSelects = () => {
    let invalid = false;
    rows.forEach((r, rIdx) => {
      const slotCount = r.kind === "siege" ? 1 : 3;
      for (let si = 0; si < slotCount; si++) {
        const avail = { ...baseStock };
        rows.forEach((or, oi) => {
          or.gear.forEach((gid, osi) => {
            if (gid && !(oi === rIdx && osi === si)) avail[gid] = (avail[gid] || 0) - or.count;
          });
        });
        const selEl = $("mil-modal-body").querySelector(`.mil-eq-sel[data-row="${rIdx}"][data-slot="${si}"]`);
        if (!selEl) continue;
        const curVal = r.gear[si] || "";
        const candidates = pieces.filter((p) => {
          const typeOk = si === 0 ? p.type === mainGearTypes[r.kind] : p.type !== "core";
          return typeOk && (avail[p.id] || 0) >= r.count;
        });
        const missingCur = curVal && !candidates.some((p) => p.id === curVal);
        if (missingCur) invalid = true;
        const missingMeta = missingCur ? pieces.find((p) => p.id === curVal) : null;
        selEl.innerHTML = [
          missingCur
            ? `<option value="${esc(curVal)}" selected>⚠️ ${esc(missingMeta?.label || curVal)} (thiếu trong kho)</option>`
            : "",
          `<option value="">${candidates.length ? "Để trống" : "Chưa đủ đồ"}</option>`,
          ...candidates.map((p) => `<option value="${esc(p.id)}" ${p.id === curVal ? "selected" : ""}>${esc(p.label)} · ${fmtNum(avail[p.id] || 0)}</option>`),
        ].join("");
        selEl.onchange = () => {
          r.gear[si] = selEl.value || null;
          renderSelects();
        };
      }
    });
    $("mil-eq-err").textContent = invalid ? "Có món Quân giới không đủ số lượng trong kho." : "";
    $("btn-mil-eq-save").disabled = invalid;
  };
  renderSelects();

  $("btn-mil-eq-cancel").onclick = closeMilitaryModal;
  $("btn-mil-eq-save").onclick = async () => {
    $("btn-mil-eq-save").disabled = true;
    try {
      const unit_gears = rows.map((r) => ({
        unit: r.unit,
        gear: r.kind === "siege" ? [r.gear[0] || null, null, null] : [r.gear[0] || null, r.gear[1] || null, r.gear[2] || null],
      }));
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/military/equip`, {
        method: "POST",
        body: JSON.stringify({ city_id: cityId, army_id: army.id, unit_gears }),
      });
      applyMilitaryResponseState(res);
      closeMilitaryModal();
      showToast("Đã cập nhật Quân giới cho đội quân.", "success");
      if (opts.onAfter) await opts.onAfter(res);
      else renderActiveTab();
    } catch (err) {
      $("mil-eq-err").textContent = err.message;
      $("btn-mil-eq-save").disabled = false;
    }
  };
}

function openRecruitModal(opts = {}) {
  const cs = getMilitaryCityState(opts.cityId || null);
  const mil = cs?.military;
  if (!mil) {
    showToast('Vui lòng bấm "Tải quân" trước khi chiêu binh.', "error");
    return;
  }
  const cityId = opts.cityId || state.profile?.thao_phat?.city_id || cs?.city?.id || "";
  const units = mil.recruitable_units || [];
  if (!units.length) {
    showToast("Không tìm thấy dữ liệu đơn vị chiêu binh.", "error");
    return;
  }
  const body = `
    <div class="mil-summary-bar">
      <span>Binh Trường: <strong>#${mil.barracks_copy || 1}</strong></span>
      <span>Dân nhàn rỗi: <strong>${fmtNum(mil.available_pop || 0)}</strong></span>
      <span>Vàng: <strong>${fmtNum(Math.floor(mil.gold || 0))}</strong></span>
    </div>
    <div class="field">
      <label>Đơn vị chiêu binh</label>
      <select id="mil-rc-unit">
        ${units
          .map(
            (u) => `<option value="${esc(u.id)}" data-pop="${u.population}" data-gold="${u.price?.gold || 0}" data-max="${u.max_affordable}" ${u.unlocked ? "" : "disabled"}>
              ${esc(u.label)} ${u.unlocked ? `(tối đa ${fmtNum(u.max_affordable)})` : `(cần Binh Trường Lv.${u.required})`}
            </option>`,
          )
          .join("")}
      </select>
    </div>
    <div class="field">
      <label>Số lượng</label>
      <div class="form-row" style="margin:0;">
        <input id="mil-rc-qty" type="number" min="1" value="1" style="flex:1;">
        <button id="btn-mil-rc-max" type="button" class="btn-sm">Tối đa</button>
      </div>
    </div>
    <p id="mil-rc-quote" class="hint" style="margin:6px 0 0;"></p>
    <p id="mil-rc-err" class="hint" style="color:#f87171;margin:4px 0 0;"></p>
  `;
  const footer = `
    <button id="btn-mil-rc-cancel" type="button" class="btn-sm">Hủy</button>
    <button id="btn-mil-rc-submit" type="button" class="btn-primary btn-sm">🪖 Chiêu binh</button>
  `;
  openMilitaryModal("🪖 Chiêu binh vào kho dự bị", body, footer);

  const updateQuote = () => {
    const opt = $("mil-rc-unit").selectedOptions[0];
    const maxAff = Number(opt?.dataset?.max || 0);
    const popC = Number(opt?.dataset?.pop || 1);
    const goldC = Number(opt?.dataset?.gold || 0);
    const qty = Math.max(0, Math.floor(Number($("mil-rc-qty").value || 0)));
    $("mil-rc-quote").textContent = maxAff > 0
      ? `Chi phí dự kiến: ${fmtNum(qty * popC)} dân · ${fmtNum(qty * goldC)} Vàng (tối đa ${fmtNum(maxAff)})`
      : "Thiếu dân nhàn rỗi, Vàng hoặc chưa mở khóa đơn vị.";
    const bad = !opt || opt.disabled || qty <= 0 || qty > maxAff;
    $("btn-mil-rc-submit").disabled = bad;
    $("mil-rc-err").textContent = maxAff > 0 && qty > maxAff ? `Vượt mức tối đa (${fmtNum(maxAff)}).` : "";
  };
  $("mil-rc-unit").onchange = updateQuote;
  $("mil-rc-qty").oninput = updateQuote;
  $("btn-mil-rc-max").onclick = () => {
    const maxAff = Number($("mil-rc-unit").selectedOptions[0]?.dataset?.max || 0);
    $("mil-rc-qty").value = Math.max(1, maxAff);
    updateQuote();
  };
  $("btn-mil-rc-cancel").onclick = closeMilitaryModal;
  $("btn-mil-rc-submit").onclick = async () => {
    $("btn-mil-rc-submit").disabled = true;
    try {
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/military/recruit`, {
        method: "POST",
        body: JSON.stringify({
          city_id: cityId,
          unit_id: $("mil-rc-unit").value,
          quantity: Number($("mil-rc-qty").value || 0),
          barracks_copy: mil.barracks_copy || 1,
        }),
      });
      applyMilitaryResponseState(res);
      closeMilitaryModal();
      showToast(`Đã chiêu binh ${fmtNum(res.quantity)} quân.`, "success");
      if (opts.onAfter) await opts.onAfter(res);
      else renderActiveTab();
    } catch (err) {
      $("mil-rc-err").textContent = err.message;
      $("btn-mil-rc-submit").disabled = false;
    }
  };
  updateQuote();
}

function openTransferModal(fromArmy, opts = {}) {
  const cs = getMilitaryCityState(opts.cityId || null);
  const armies = cs?.armies || [];
  const cityId = opts.cityId || state.profile?.thao_phat?.city_id || cs?.city?.id || "";
  const kinds = state.catalogs.troop_kinds || { infantry: "Bộ binh", archery: "Cung thủ", cavalry: "Kỵ binh", siege: "Công thành xa" };
  const weights = state.catalogs.troop_load_weight || { infantry: 1, archery: 1, cavalry: 1, siege: 5 };
  const order = state.catalogs.troop_order || ["infantry", "archery", "cavalry", "siege"];

  const receivers = armies.filter((a) => a.id !== fromArmy.id && a.transfer_eligible);
  if (!receivers.length) {
    showToast("Cần ít nhất 1 đội quân khác đang nhàn rỗi tại thành.", "error");
    return;
  }
  const availFams = order.filter((k) => Number(fromArmy.counts?.[k] || 0) > 0);
  if (!availFams.length) {
    showToast("Đội chuyển không còn quân.", "error");
    return;
  }
  const body = `
    <div class="mil-grid-2">
      <div class="field"><label>Đội chuyển</label><input type="text" value="${esc(fromArmy.officerTitle || fromArmy.id)} (${fmtNum(fromArmy.units)} quân)" disabled></div>
      <div class="field">
        <label>Đội nhận</label>
        <select id="mil-tr-to">
          ${receivers.map((a) => `<option value="${esc(a.id)}">${esc(a.officerTitle || a.id)} (${fmtNum(a.load)}/${fmtNum(a.capacity)} chỗ)</option>`).join("")}
        </select>
      </div>
    </div>
    <div class="field">
      <label>Binh chủng</label>
      <select id="mil-tr-fam">${availFams.map((k) => `<option value="${k}">${esc(kinds[k] || k)} (đang có ${fmtNum(fromArmy.counts[k])})</option>`).join("")}</select>
    </div>
    <div class="field">
      <label>Số lượng</label>
      <div class="form-row" style="margin:0;">
        <input id="mil-tr-qty" type="number" min="1" value="1" style="flex:1;">
        <button id="btn-mil-tr-max" type="button" class="btn-sm">Tối đa</button>
      </div>
    </div>
    <label id="mil-tr-rel-wrap" style="display:none;margin-top:6px;"><input id="mil-tr-rel" type="checkbox"> Chuyển hết và giải biên chế đội chuyển</label>
    <p id="mil-tr-info" class="hint" style="margin:6px 0 0;"></p>
    <p id="mil-tr-err" class="hint" style="color:#f87171;margin:4px 0 0;"></p>
  `;
  const footer = `
    <button id="btn-mil-tr-cancel" type="button" class="btn-sm">Hủy</button>
    <button id="btn-mil-tr-submit" type="button" class="btn-primary btn-sm">⇄ Chuyển quân</button>
  `;
  openMilitaryModal(`⇄ Chuyển quân từ ${fromArmy.officerTitle || fromArmy.id}`, body, footer);

  const calcMax = () => {
    const dst = receivers.find((a) => a.id === $("mil-tr-to").value);
    const fam = $("mil-tr-fam").value;
    if (!dst) return { max: 0, err: "Thiếu đội nhận." };
    const srcGroups = (fromArmy.groups || []).filter((g) => g.kind === fam && g.count > 0);
    const dstGroups = (dst.groups || []).filter((g) => g.kind === fam && g.count > 0);
    if (!srcGroups.length) return { max: 0, err: "Đội chuyển không còn binh chủng này." };
    const sig = normalizeGearSigJs(srcGroups[0].gear);
    if ([...srcGroups, ...dstGroups].some((g) => normalizeGearSigJs(g.gear) !== sig)) {
      return { max: 0, err: "Hai đội dùng Quân giới khác nhau." };
    }
    const room = Math.floor((Number(dst.capacity || 0) - Number(dst.load || 0)) / (weights[fam] || 1));
    if (room <= 0) return { max: 0, err: "Đội nhận đã đủ sức dẫn quân." };
    const srcCnt = Number(fromArmy.counts?.[fam] || 0);
    return { max: Math.min(room, srcCnt), err: "" };
  };

  const refreshTr = () => {
    const { max, err } = calcMax();
    const qty = Math.max(0, Math.floor(Number($("mil-tr-qty").value || 0)));
    const isAll = max > 0 && qty === Number(fromArmy.units || 0);
    $("mil-tr-rel-wrap").style.display = isAll ? "inline-flex" : "none";
    if (!isAll) $("mil-tr-rel").checked = false;
    $("mil-tr-info").textContent = err ? "" : `Tối đa chuyển được: ${fmtNum(max)} quân.`;
    const relErr = isAll && !$("mil-tr-rel").checked ? "Cần xác nhận giải đội khi chuyển hết quân." : "";
    const finalErr = err || (qty <= 0 || qty > max ? `Nhập từ 1 đến ${fmtNum(max)}.` : "") || relErr;
    $("mil-tr-err").textContent = finalErr;
    $("btn-mil-tr-submit").disabled = !!finalErr;
  };
  $("mil-tr-to").onchange = refreshTr;
  $("mil-tr-fam").onchange = refreshTr;
  $("mil-tr-qty").oninput = refreshTr;
  $("mil-tr-rel").onchange = refreshTr;
  $("btn-mil-tr-max").onclick = () => {
    const { max } = calcMax();
    $("mil-tr-qty").value = Math.max(1, max);
    refreshTr();
  };
  $("btn-mil-tr-cancel").onclick = closeMilitaryModal;
  $("btn-mil-tr-submit").onclick = async () => {
    $("btn-mil-tr-submit").disabled = true;
    try {
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/military/transfer`, {
        method: "POST",
        body: JSON.stringify({
          city_id: cityId,
          from_army_id: fromArmy.id,
          to_army_id: $("mil-tr-to").value,
          family: $("mil-tr-fam").value,
          quantity: Number($("mil-tr-qty").value || 0),
          release: $("mil-tr-rel").checked,
        }),
      });
      applyMilitaryResponseState(res);
      closeMilitaryModal();
      showToast("Đã điều chuyển quân.", "success");
      if (opts.onAfter) await opts.onAfter(res);
      else renderActiveTab();
    } catch (err) {
      $("mil-tr-err").textContent = err.message;
      $("btn-mil-tr-submit").disabled = false;
    }
  };
  refreshTr();
}

function renderThaoPhatTab(root) {
  const prevArmyScroll = root.querySelector("#tp-army-table-wrap")?.scrollTop;
  const tp = state.profile?.thao_phat;
  if (!tp) return;
  const cs = getTpCityState();
  const mil = cs?.military || null;
  const cities = getKnownCities();
  const cityOpts = [
    `<option value="" ${!tp.city_id ? "selected" : ""}>Mặc định (Thành chính)</option>`,
    ...cities.map((c) => `<option value="${esc(c.id)}" ${tp.city_id === c.id ? "selected" : ""}>${esc(c.title)}</option>`),
  ].join("");
  const campInfoMap = Object.fromEntries((cs?.campaigns || []).map((c) => [c.id, c]));
  const campOpts = Object.entries(state.catalogs.campaigns || {})
    .map(([k, v]) => {
      const info = campInfoMap[k];
      const suffix = info ? ` (đã qua ${info.cleared})` : "";
      return `<option value="${esc(k)}" ${tp.camp_id === k ? "selected" : ""}>${esc(v + suffix)}</option>`;
    })
    .join("");
  const armies = cs?.armies || [];
  const orderedIds = dedupeArmyIds(tp.army_ids);
  const presentIds = armies.map((a) => String(a.id));
  const activeOrderedIds = filterOrderByPresentArmies(orderedIds, presentIds);
  const orderPos = new Map(activeOrderedIds.map((id, i) => [id, i]));
  const sortedArmies = sortArmiesByOrder(armies, orderedIds);
  const selectedIds = new Set(orderedIds);
  const targets = tp.squad_targets || {};
  const refillMode = tp.refill_mode === "shared" ? "shared" : "per_squad";
  const shared = tp.shared_targets || { infantry: 0, cavalry: 0, archery: 0 };
  const refillModesCat = state.catalogs.refill_modes || { per_squad: "Theo từng đội", shared: "Biên chế chung" };
  const bt = state.profile?.battle || {};
  const btModeLbl = state.catalogs.target_modes?.[bt.target_mode || "spread"] || "Phân bổ đồng đều";
  const btCounterLbl = bt.auto_counter_formation !== false ? "Tự khắc chế đội hình" : "Giữ trận mặc định";

  const reserveText = mil
    ? (mil.recruits || []).map((r) => `${r.name}: ${fmtNum(r.count)}`).join(" · ") || "Kho dự bị trống"
    : "—";

  root.innerHTML = `
    <div class="card">
      <div class="card-title">
        <span>⚔️ Cấu hình Thảo Phạt</span>
        <div class="form-row" style="margin:0;">
          <button id="btn-tp-refresh" type="button" class="btn-primary btn-sm">🔄 Tải quân</button>
          <button id="btn-tp-train-now" type="button" class="btn-sm">🏋️ Luyện sĩ khí</button>
          <button id="btn-tgl-tp" type="button" class="btn-success btn-sm">▶️ Bắt đầu Thảo phạt</button>
        </div>
      </div>
      <div class="form-row">
        <label>Thành trì <select id="tp-city">${cityOpts}</select></label>
        <label>Chiến dịch <select id="tp-camp">${campOpts}</select></label>
        <label>Chế độ ải <select id="tp-stage-mode">${optsHtml(state.catalogs.stage_modes, tp.stage_mode)}</select></label>
        <label>Số ải <input id="tp-stage" class="num-sm" type="number" min="1" max="500" value="${tp.stage_level || 1}"></label>
        <label>Giới hạn lượt <input id="tp-max-runs" class="num-sm" type="number" min="0" value="${tp.max_runs ?? 0}"></label>
        <label>Sĩ khí tối thiểu <input id="tp-min-morale" class="num-sm" type="number" min="20" max="100" value="${tp.min_morale ?? 20}"></label>
        <label><input id="tp-train" type="checkbox" ${tp.auto_train_morale ? "checked" : ""}> Tự luyện sĩ khí</label>
        <label>Mục tiêu sĩ khí <select id="tp-train-goal">${optsHtml(state.catalogs.train_morale_goals, String(tp.train_morale_goal ?? 60))}</select></label>
        <label>Chu kỳ <input id="tp-interval" class="num-sm" type="number" min="2" value="${tp.interval_seconds ?? 10}">s</label>
      </div>
      <div class="form-row" style="margin-top:2px;">
        <label><input id="tp-auto-refill" type="checkbox" ${tp.auto_refill ? "checked" : ""}> Tự bù quân</label>
        <label><input id="tp-allow-partial" type="checkbox" ${tp.allow_partial_refill ? "checked" : ""}> Cho phép xuất quân khi bù chưa đủ</label>
        <label><input id="tp-auto-balance" type="checkbox" ${tp.auto_balance ? "checked" : ""}> Tự san đều quân</label>
        <label><input id="tp-auto-recruit" type="checkbox" ${tp.auto_recruit ? "checked" : ""}> Tự chiêu binh</label>
        <label>Dự trữ Dân <input id="tp-rsv-pop" class="num-sm" type="number" min="0" value="${tp.recruit_reserve_pop ?? 0}"></label>
        <label>Dự trữ Vàng <input id="tp-rsv-gold" class="num-sm" type="number" min="0" value="${tp.recruit_reserve_gold ?? 0}"></label>
      </div>
      <div class="form-row" style="margin-top:2px;">
        <label>Chế độ định mức <select id="tp-refill-mode">${optsHtml(refillModesCat, refillMode)}</select></label>
        <label>Bộ <input id="tp-shared-infantry" class="num-sm" type="number" min="0" value="${shared.infantry ?? 0}"></label>
        <label>Kỵ <input id="tp-shared-cavalry" class="num-sm" type="number" min="0" value="${shared.cavalry ?? 0}"></label>
        <label>Cung <input id="tp-shared-archery" class="num-sm" type="number" min="0" value="${shared.archery ?? 0}"></label>
        <button id="btn-tp-apply-shared" type="button" class="btn-primary btn-sm">📋 Áp dụng biên chế chung</button>
      </div>
      <div class="hint" style="margin:4px 0 0;">
        💡 Chiến thuật giao chiến đang dùng chung từ lõi <b>Chiến Trường</b>:
        <strong>${esc(btModeLbl)}</strong> · <strong>${esc(btCounterLbl)}</strong>.
        <button id="btn-go-battle-tab" type="button" class="btn-sm" style="margin-left:6px;">🎯 Chỉnh chiến thuật</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>🛡️ Đội quân &amp; Biên chế Quân đội</span>
        <div class="form-row" style="margin:0;">
          <button id="btn-mil-new" type="button" class="btn-primary btn-sm">➕ Lập đội mới</button>
          <button id="btn-mil-recruit" type="button" class="btn-sm">🪖 Chiêu binh</button>
          <button id="btn-tp-snapshot" type="button" class="btn-sm">📌 Lấy làm định mức</button>
          <button id="btn-tp-balance" type="button" class="btn-sm">⚖️ San đều quân</button>
        </div>
      </div>
      <div class="mil-summary-bar">
        <span>Giới hạn đội: <strong>${armies.length}/${mil?.army_limit || "?"}</strong></span>
        <span>Dự bị: <strong>${esc(reserveText)}</strong></span>
        ${mil ? `<span>Dân rảnh: <strong>${fmtNum(mil.available_pop || 0)}</strong> · Vàng: <strong>${fmtNum(Math.floor(mil.gold || 0))}</strong></span>` : ""}
      </div>
      <div id="tp-army-table-wrap" class="table-wrap" style="max-height:310px;">
        <table>
          <thead>
            <tr>
              <th class="center army-order-cell">#</th>
              <th class="center">Chọn</th>
              <th>Võ tướng / Mưu sĩ</th>
              <th class="num">Quân / Sức chứa</th>
              <th>Định mức Biên chế</th>
              <th>Quân giới</th>
              <th class="center">Sĩ khí</th>
              <th>Trạng thái</th>
              <th class="center">Thao tác</th>
            </tr>
          </thead>
          <tbody>
            ${
              sortedArmies.length
                ? sortedArmies
                    .map((a) => {
                      const advTxt = a.advisorTitle ? `<br><small class="hint" style="margin:0;">Mưu sĩ: ${esc(a.advisorTitle)}</small>` : "";
                      const stTxt = esc(formatArmyStatus(a));
                      const loadTxt = a.capacity ? `${fmtNum(a.load)}/${fmtNum(a.capacity)}` : fmtNum(a.units);
                      const editDis = a.edit_locked ? "disabled" : "";
                      const eqDis = a.equip_locked ? "disabled" : "";
                      const trDis = !a.transfer_eligible ? "disabled" : "";
                      const pos = orderPos.has(String(a.id)) ? orderPos.get(String(a.id)) : -1;
                      return `<tr>
                        ${renderOrderSlotCell(pos, activeOrderedIds.length, a.id, "tp-army-up", "tp-army-down")}
                        <td class="center"><input type="checkbox" class="tp-army-chk" value="${esc(a.id)}" ${selectedIds.has(String(a.id)) ? "checked" : ""}></td>
                        <td><strong>${esc(a.officerTitle || a.id)}</strong>${advTxt}</td>
                        <td class="num">${fmtNum(a.units)}<br><small class="hint" style="margin:0;">${loadTxt} chỗ</small></td>
                        <td>${esc(refillMode === "shared" && selectedIds.has(String(a.id)) ? formatSharedTargetPreview(a, shared) : formatTroopTarget(targets[a.id]))}</td>
                        <td title="${esc(a.gear_summary || "")}">${esc((a.gear_summary || "—").slice(0, 36))}${(a.gear_summary || "").length > 36 ? "…" : ""}</td>
                        <td class="center">${a.morale}</td>
                        <td>${stTxt}</td>
                        <td class="center">
                          <div class="mil-row-actions">
                            <button type="button" class="btn-sm btn-mil-edit" data-aid="${esc(a.id)}" ${editDis}>Sửa</button>
                            <button type="button" class="btn-sm btn-mil-equip" data-aid="${esc(a.id)}" ${eqDis}>Quân giới</button>
                            <button type="button" class="btn-sm btn-mil-transfer" data-aid="${esc(a.id)}" ${trDis}>Chuyển</button>
                            <button type="button" class="btn-sm btn-danger btn-mil-release" data-aid="${esc(a.id)}" ${editDis}>Giải</button>
                          </div>
                        </td>
                      </tr>`;
                    })
                    .join("")
                : `<tr><td colspan="9" class="hint" style="text-align:center;">Bấm "Tải quân" để nạp danh sách đội quân hiện có.</td></tr>`
            }
          </tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>📜 Nhật ký Thảo Phạt</span>
        <button id="btn-clr-tp" type="button" class="btn-sm">🗑️ Xóa</button>
      </div>
      <pre id="log-thaophat" class="log-box">Đang tải nhật ký...</pre>
    </div>`;

  const tpArmyWrap = root.querySelector("#tp-army-table-wrap");
  if (tpArmyWrap && prevArmyScroll !== undefined) tpArmyWrap.scrollTop = prevArmyScroll;

  const getTp = () => state.profile?.thao_phat;
  const syncTp = ({ includeArmies = true, save = true } = {}) => {
    const liveTp = getTp();
    if (!liveTp) return;
    liveTp.city_id = $("tp-city").value;
    liveTp.camp_id = $("tp-camp").value;
    liveTp.stage_mode = $("tp-stage-mode").value;
    liveTp.stage_level = Math.max(1, Math.min(500, Number($("tp-stage").value || 1)));
    liveTp.max_runs = Math.max(0, Number($("tp-max-runs").value || 0));
    liveTp.min_morale = Math.max(20, Math.min(100, Number($("tp-min-morale").value || 20)));
    liveTp.auto_train_morale = $("tp-train").checked;
    liveTp.train_morale_goal = Number($("tp-train-goal").value || 0);
    liveTp.interval_seconds = Math.max(2, Number($("tp-interval").value || 10));
    liveTp.auto_refill = $("tp-auto-refill").checked;
    liveTp.allow_partial_refill = $("tp-allow-partial").checked;
    liveTp.auto_balance = $("tp-auto-balance").checked;
    liveTp.auto_recruit = $("tp-auto-recruit").checked;
    liveTp.recruit_reserve_pop = Math.max(0, Math.floor(Number($("tp-rsv-pop").value || 0)));
    liveTp.recruit_reserve_gold = Math.max(0, Math.floor(Number($("tp-rsv-gold").value || 0)));
    liveTp.refill_mode = $("tp-refill-mode").value === "shared" ? "shared" : "per_squad";
    liveTp.shared_targets = {
      infantry: Math.max(0, Math.floor(Number($("tp-shared-infantry").value || 0))),
      cavalry: Math.max(0, Math.floor(Number($("tp-shared-cavalry").value || 0))),
      archery: Math.max(0, Math.floor(Number($("tp-shared-archery").value || 0))),
    };
    const chkNodes = root.querySelectorAll(".tp-army-chk");
    if (includeArmies && chkNodes.length > 0) {
      liveTp.army_ids = filterOrderByPresentArmies(
        liveTp.army_ids,
        Array.from(chkNodes).map((c) => c.value),
      );
    }
    if (save) scheduleProfileSave();
  };
  [
    "tp-camp", "tp-stage-mode", "tp-stage", "tp-max-runs", "tp-min-morale",
    "tp-train", "tp-train-goal", "tp-interval", "tp-auto-refill",
    "tp-allow-partial", "tp-auto-balance", "tp-auto-recruit", "tp-rsv-pop", "tp-rsv-gold",
    "tp-refill-mode", "tp-shared-infantry", "tp-shared-cavalry", "tp-shared-archery",
  ].forEach((id) => {
    $(id).onchange = () => {
      syncTp();
      if (id === "tp-refill-mode" || id.startsWith("tp-shared-")) renderActiveTab();
    };
  });
  $("btn-tp-apply-shared").onclick = async () => {
    syncTp();
    const liveTp = getTp();
    if (!liveTp?.army_ids?.length) {
      showToast("Chưa chọn đội quân nào — hãy tick ít nhất 1 đội.", "error");
      return;
    }
    const st = liveTp.shared_targets || {};
    if ((Number(st.infantry || 0) + Number(st.cavalry || 0) + Number(st.archery || 0)) <= 0) {
      showToast("Cấu hình Biên chế chung cần ít nhất 1 binh chủng > 0.", "error");
      return;
    }
    const btn = $("btn-tp-apply-shared");
    if (btn) btn.disabled = true;
    try {
      // Đảm bảo auto_recruit / reserve_pop / reserve_gold mới chỉnh được lưu lên server trước khi apply
      await saveProfileNow({ silent: true });
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/thaophat/apply-shared`, {
        method: "POST",
        body: JSON.stringify({
          army_ids: liveTp.army_ids,
          city_id: liveTp.city_id,
          shared_targets: st,
        }),
      });
      applyMilitaryResponseState(res);
      const moved = (res.transfers || []).length;
      const cnt = (res.refilled || []).length;
      const unmet = (res.unmet_reasons || []).length;
      const prefix = moved ? `Đã san đều ${moved} lượt · ` : "";
      const msg = cnt
        ? `${prefix}Đã áp dụng biên chế chung cho ${cnt} đội${unmet ? ` (${unmet} mục lưu ý — xem nhật ký)` : ""}.`
        : unmet
          ? `${prefix}Chưa thể bù thêm (${unmet} mục lưu ý — xem nhật ký).`
          : `${prefix}Toàn bộ đội đã chọn đã đạt Biên chế chung.`;
      showToast(msg, "success");
      renderActiveTab();
    } catch (err) {
      showToast(`Lỗi áp dụng biên chế chung: ${err.message}`, "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  };
  $("tp-city").onchange = () => {
    syncTp({ includeArmies: false });
    loadMilitaryCityState(getTp()?.city_id || "");
  };
  root.querySelectorAll(".tp-army-chk").forEach((c) => {
    c.onchange = () => {
      const liveTp = getTp();
      if (!liveTp) return;
      liveTp.army_ids = toggleArmyIdInOrder(liveTp.army_ids, c.value, c.checked);
      syncTp();
      renderActiveTab();
    };
  });
  root.querySelectorAll(".tp-army-up, .tp-army-down").forEach((btn) => {
    btn.onclick = () => {
      const liveTp = getTp();
      if (!liveTp) return;
      const delta = btn.classList.contains("tp-army-up") ? -1 : 1;
      syncTp({ includeArmies: true, save: false });
      liveTp.army_ids = moveArmyIdInOrder(liveTp.army_ids, btn.dataset.aid, delta);
      scheduleProfileSave();
      renderActiveTab();
    };
  });
  $("btn-go-battle-tab").onclick = () => {
    state.activeTab = "battle";
    renderActiveTab();
  };
  $("btn-tgl-tp").onclick = () => toggleTask("thaophat");
  $("btn-tp-refresh").onclick = () => loadMilitaryCityState(getTp()?.city_id || "");
  $("btn-mil-new").onclick = () => openSaveArmyModal(null);
  $("btn-mil-recruit").onclick = () => openRecruitModal();
  $("btn-tp-snapshot").onclick = async () => {
    syncTp();
    const liveTp = getTp();
    if (!liveTp?.army_ids?.length) {
      showToast("Chưa chọn đội quân nào — hãy tick ít nhất 1 đội.", "error");
      return;
    }
    try {
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/thaophat/snapshot-targets`, {
        method: "POST",
        body: JSON.stringify({ army_ids: liveTp.army_ids, city_id: liveTp.city_id }),
      });
      applyMilitaryResponseState(res);
      const cnt = Object.keys(res.updated || {}).length;
      showToast(`Đã lưu Định mức Biên chế cho ${cnt} đội.`, "success");
      renderActiveTab();
    } catch (err) {
      showToast(`Không chụp định mức được: ${err.message}`, "error");
    }
  };
  $("btn-tp-balance").onclick = async () => {
    syncTp();
    const liveTp = getTp();
    if (!liveTp?.army_ids || liveTp.army_ids.length < 2) {
      showToast("Cần tick ít nhất 2 đội quân để San đều Quân.", "error");
      return;
    }
    try {
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/thaophat/balance`, {
        method: "POST",
        body: JSON.stringify({ army_ids: liveTp.army_ids, city_id: liveTp.city_id }),
      });
      applyMilitaryResponseState(res);
      const moved = (res.transfers || []).length;
      showToast(moved ? `Đã gửi ${moved} lệnh san đều quân.` : "Các đội đã cân bằng (xem nhật ký).", "success");
      renderActiveTab();
    } catch (err) {
      showToast(`Không san đều được: ${err.message}`, "error");
    }
  };
  root.querySelectorAll(".btn-mil-edit").forEach((btn) => {
    btn.onclick = () => {
      const a = armies.find((x) => x.id === btn.dataset.aid);
      if (a) openSaveArmyModal(a);
    };
  });
  root.querySelectorAll(".btn-mil-equip").forEach((btn) => {
    btn.onclick = () => {
      const a = armies.find((x) => x.id === btn.dataset.aid);
      if (a) openEquipArmyModal(a);
    };
  });
  root.querySelectorAll(".btn-mil-transfer").forEach((btn) => {
    btn.onclick = () => {
      const a = armies.find((x) => x.id === btn.dataset.aid);
      if (a) openTransferModal(a);
    };
  });
  root.querySelectorAll(".btn-mil-release").forEach((btn) => {
    btn.onclick = async () => {
      const a = armies.find((x) => x.id === btn.dataset.aid);
      if (!a) return;
      if (!confirm(`Giải thể đội quân của ${a.officerTitle || a.id}? Quân sẽ trở về kho dự bị.`)) return;
      try {
        const res = await api(`/api/accounts/${encKey(state.currentKey)}/military/release-army`, {
          method: "POST",
          body: JSON.stringify({ city_id: getTp()?.city_id || "", army_id: a.id }),
        });
        applyMilitaryResponseState(res);
        showToast("Đã giải thể đội quân.", "success");
        renderActiveTab();
      } catch (err) {
        showToast(`Không giải đội được: ${err.message}`, "error");
      }
    };
  });
  $("btn-tp-train-now").onclick = async () => {
    syncTp();
    const liveTp = getTp();
    if (!liveTp?.army_ids || !liveTp.army_ids.length) {
      showToast("Chưa chọn đội quân nào — hãy tick ít nhất 1 đội trong danh sách.", "error");
      return;
    }
    const btn = $("btn-tp-train-now");
    if (btn) btn.disabled = true;
    try {
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/thaophat/train-morale`, {
        method: "POST",
        body: JSON.stringify({
          army_ids: liveTp.army_ids,
          train_morale_goal: liveTp.train_morale_goal,
          city_id: liveTp.city_id,
        }),
      });
      applyMilitaryResponseState(res);
      if (res.started && res.started.length) {
        showToast(`Đã bắt đầu luyện sĩ khí cho ${res.started.length} đội.`, "success");
      } else {
        showToast("Không có đội nào được gửi luyện (xem nhật ký Thảo Phạt).", "info");
      }
      renderActiveTab();
    } catch (err) {
      showToast(`Không luyện sĩ khí được: ${err.message}`, "error");
      if (btn) btn.disabled = false;
    }
  };
  $("btn-clr-tp").onclick = async () => {
    await api(`/api/accounts/${encKey(state.currentKey)}/logs/clear`, {
      method: "POST",
      body: JSON.stringify({ channel: "thaophat" }),
    });
    loadLogsInto("log-thaophat", "thaophat");
  };

  updateRunningButtonsOnly();
  loadLogsInto("log-thaophat", "thaophat");
}

// ---------------------------------------------------------------------------
// TAB 2A+: BÌNH MAN ĐA CĂN CỨ (THÀNH TRÌ & DOANH TRẠI)
// ---------------------------------------------------------------------------
async function refreshBinhManData(root) {
  if (!state.currentKey) return;
  const targetRoot = root || $("tab-content");
  try {
    const data = await api(`/api/accounts/${encKey(state.currentKey)}/binhman`);
    state.binhManData = data;
    const hasPendingSave = !!(state.saveTimer || state.profileSaveInFlight || state.profileSaveQueued);
    const editing = isEditingInTabContent();
    if (data.binh_man && !hasPendingSave && !editing) {
      state.profile.binh_man = data.binh_man;
    }
    if (state.activeTab === "binhman" && targetRoot && !editing) renderBinhManTab(targetRoot);
  } catch (err) {
    showToast(`Không tải được dữ liệu Bình Man: ${err.message}`, "error");
  }
}

function renderBinhManTab(root) {
  const prevBaseScroll = root.querySelector("#bm-base-table-wrap")?.scrollTop;
  const prevArmyScroll = root.querySelector("#bm-army-table-wrap")?.scrollTop;
  const getBm = () => {
    if (!state.profile) return null;
    state.profile.binh_man = state.profile.binh_man || {
      auto_claim_emblems: false,
      interval_seconds: 10,
      bases: {},
    };
    state.profile.binh_man.bases = state.profile.binh_man.bases || {};
    return state.profile.binh_man;
  };
  const bm = getBm();
  if (!bm) return;
  const data = state.binhManData || {};
  const cities = data.cities || [];
  const outposts = data.outposts || [];
  const armiesByCity = data.armies_by_city || {};
  const manTribes = state.catalogs.man_tribes || {};
  const manOrder = state.catalogs.man_order || Object.keys(manTribes);
  const manCollection = data.man_collection || [];
  const refillModesCat = state.catalogs.refill_modes || { per_squad: "Theo từng đội", shared: "Biên chế chung" };
  const bt = state.profile?.battle || {};
  const btModeLbl = state.catalogs.target_modes?.[bt.target_mode || "spread"] || "Phân bổ đồng đều";
  const btCounterLbl = bt.auto_counter_formation !== false ? "Tự khắc chế đội hình" : "Giữ trận mặc định";
  const baseKeys = Object.keys(bm.bases);
  if (!state.selectedBinhManBaseId || !bm.bases[state.selectedBinhManBaseId]) {
    state.selectedBinhManBaseId = baseKeys[0] || "";
  }
  const selId = state.selectedBinhManBaseId;
  const getSelBase = () => {
    const liveBm = getBm();
    return liveBm && selId ? liveBm.bases[selId] || null : null;
  };
  const selCfg = getSelBase();
  const isOutpost = selCfg?.base_kind === "outpost";
  const ownerCityId = selCfg ? (isOutpost ? (selCfg.from_city_id || "") : selCfg.base_id) : "";
  const bmCityState = ownerCityId ? getMilitaryCityState(ownerCityId) : null;
  const bmMil = bmCityState?.military || null;
  const bmRichArmies = bmCityState?.armies || [];
  const bmRichMap = Object.fromEntries(bmRichArmies.map((a) => [String(a.id), a]));

  const coordMap = {};
  cities.forEach((c) => (coordMap[c.id] = `(${c.x}, ${c.y})`));
  outposts.forEach((o) => (coordMap[o.id] = `(${o.x}, ${o.y})`));

  const formatTypesSummary = (cfg) =>
    (cfg.man_types || []).map((t) => manTribes[t]?.title || t).join(", ") || "Chưa chọn";

  const baseRowsHtml = baseKeys.length
    ? baseKeys
        .map((bid) => {
          const cfg = bm.bases[bid];
          const icon = cfg.base_kind === "outpost" ? "⛺" : "🏰";
          const activeCls = bid === selId ? " selected" : "";
          const typesTxt = formatTypesSummary(cfg);
          const coordTxt = coordMap[bid] || "";
          return `<tr class="row-clickable${activeCls}" data-bm-select="${esc(bid)}">
            <td class="center bm-col-tight"><input type="checkbox" data-bm-enable="${esc(bid)}" ${cfg.enabled ? "checked" : ""}></td>
            <td class="bm-wrap">${icon} <strong>${esc(cfg.name || bid)}</strong>${coordTxt ? `<br><small class="hint" style="margin:0;">${esc(coordTxt)}</small>` : ""}</td>
            <td class="center bm-col-tight" data-bm-cell="radius">${cfg.radius ?? 30}</td>
            <td class="bm-wrap" data-bm-cell="types"><small>${esc(typesTxt)}</small></td>
            <td class="center bm-col-tight" data-bm-cell="armies">${(cfg.army_ids || []).length} đội</td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="5" class="hint" style="text-align:center;">Chưa có căn cứ nào. Bấm "Đồng bộ Căn cứ" để tải Thành trì &amp; Doanh trại.</td></tr>`;

  const formatManTargetName = (campId, fallbackTitle, fallbackLevel) => {
    const spec = manTribes[campId];
    if (spec?.kind === "festival") return `Hội · ${esc(spec.title || fallbackTitle || campId)}`;
    if (spec) return `Lv.${spec.level ?? fallbackLevel ?? 0} ${esc(spec.title || fallbackTitle || campId)}`;
    return `Lv.${fallbackLevel ?? 0} ${esc(fallbackTitle || campId)}`;
  };

  const availArmies = ownerCityId ? (armiesByCity[ownerCityId] || []) : [];
  const mergedArmies = availArmies.map((a) => {
    const rich = bmRichMap[String(a.id)] || null;
    if (!rich) return { ...a, _hasRich: false };
    return {
      ...rich,
      ...a,
      advisorTitle: rich.advisorTitle || a.advisorTitle || "",
      capacity: rich.capacity,
      load: rich.load,
      gear_summary: rich.gear_summary,
      groups: rich.groups,
      counts: rich.counts,
      edit_locked: rich.edit_locked,
      equip_locked: rich.equip_locked,
      transfer_eligible: rich.transfer_eligible,
      _hasRich: true,
    };
  });

  const formatBmTargetCell = (army) => {
    if (!selCfg) return "—";
    const isSel = (selCfg.army_ids || []).includes(army.id);
    if (selCfg.refill_mode === "shared" && isSel) {
      return formatSharedTargetPreview(army, selCfg.shared_targets || {});
    }
    return formatTroopTarget(selCfg.squad_targets?.[army.id]);
  };

  let baseCfgHtml = `<div class="bm-base-divider"><p class="hint" style="margin:0;">Chọn một Căn cứ ở panel bên trái để cấu hình chi tiết.</p></div>`;
  if (selCfg) {
    const cityOpts = [
      ...(isOutpost ? [`<option value="" ${ownerCityId === "" ? "selected" : ""}>-- Chọn thành quản quân --</option>`] : []),
      ...cities.map((c) => `<option value="${esc(c.id)}" ${c.id === ownerCityId ? "selected" : ""}>${esc(c.title)} (${c.x}, ${c.y})</option>`),
    ].join("");
    const tribeChecks = manOrder
      .map((tid) => {
        const spec = manTribes[tid] || { title: tid, level: 0, troops_min: 0, troops_max: 0 };
        const checked = (selCfg.man_types || []).includes(tid) ? "checked" : "";
        const nameTxt = formatManTargetName(tid, spec.title, spec.level);
        if (spec.kind === "festival") {
          const sealsTxt = spec.seals ? ` · ${spec.seals} Ấn` : "";
          return `<label>
            <input type="checkbox" data-bm-tribe="${esc(tid)}" ${checked}>
            ${nameTxt} <small class="hint" style="margin:0;">(${fmtNum(spec.troops_min)}${sealsTxt})</small>
          </label>`;
        }
        return `<label>
          <input type="checkbox" data-bm-tribe="${esc(tid)}" ${checked}>
          ${nameTxt} <small class="hint" style="margin:0;">(${fmtNum(spec.troops_min)}–${fmtNum(spec.troops_max)})</small>
        </label>`;
      })
      .join("");
    const selCoord = coordMap[selCfg.base_id] || "";
    const curShared = selCfg.shared_targets || { infantry: 0, cavalry: 0, archery: 0 };

    baseCfgHtml = `
      <div class="bm-base-divider">
        <div class="bm-base-header">
          <span>
            <strong>${isOutpost ? "⛺ Doanh trại" : "🏰 Thành trì"}: ${esc(selCfg.name || selCfg.base_id)}</strong>
            ${selCoord ? `<small class="hint" style="margin:0 0 0 4px;">${esc(selCoord)}</small>` : ""}
          </span>
          <div class="form-row" style="margin:0;gap:8px;">
            <span id="bm-save-status" class="hint" style="margin:0;font-size:12px;">Tự động lưu khi thay đổi</span>
            <button id="btn-bm-save" type="button" class="btn-primary btn-sm">💾 Lưu cấu hình</button>
          </div>
        </div>
        <div class="form-row">
          <label>Bán kính <input id="bm-radius" class="num-sm" type="number" min="1" max="512" value="${selCfg.radius ?? 30}"> ô</label>
          <label>Số lượt tối đa <input id="bm-max-runs" class="num-sm" type="number" min="0" value="${selCfg.max_runs ?? 0}" title="0 = không giới hạn"></label>
          <label>Sĩ khí tối thiểu <input id="bm-min-morale" class="num-sm" type="number" min="20" max="100" value="${selCfg.min_morale ?? 20}"></label>
          <label><input id="bm-auto-train" type="checkbox" ${selCfg.auto_train_morale ? "checked" : ""}> Tự luyện sĩ khí</label>
          <label>Mục tiêu sĩ khí <select id="bm-train-goal">${optsHtml(state.catalogs.train_morale_goals, String(selCfg.train_morale_goal ?? 60))}</select></label>
          <label><input id="bm-reinforce" type="checkbox" ${selCfg.allow_reinforce ? "checked" : ""}> Cho phép tiếp viện</label>
          <label><input id="bm-skip-wounded" type="checkbox" ${selCfg.skip_wounded ? "checked" : ""}> Bỏ qua trọng thương</label>
        </div>
        ${
          isOutpost
            ? `<div class="bm-outpost-box">
                <div class="form-row" style="margin:0;">
                  <label>Thành quản quân <select id="bm-from-city">${cityOpts || `<option value="">--</option>`}</select></label>
                  <label><input id="bm-auto-move" type="checkbox" ${selCfg.auto_move_camp !== false ? "checked" : ""}> Tự dời trại áp sát</label>
                  <label>Cự ly tiếp cận <input id="bm-approach" class="num-sm" type="number" min="0" max="20" value="${selCfg.approach_distance ?? 2}"> ô</label>
                  <label>Ngưỡng hồi Thành <input id="bm-army-thr" class="num-sm" type="number" min="0" max="95" value="${selCfg.army_threshold ?? 30}">%</label>
                </div>
              </div>`
            : ""
        }
        <div class="form-row" style="margin-top:2px;">
          <label><input id="bm-auto-refill" type="checkbox" ${selCfg.auto_refill ? "checked" : ""}> Tự bù quân</label>
          <label><input id="bm-partial-refill" type="checkbox" ${selCfg.allow_partial_refill ? "checked" : ""}> Xuất thiếu</label>
          <label><input id="bm-auto-balance" type="checkbox" ${selCfg.auto_balance ? "checked" : ""}> San đều quân</label>
          <label><input id="bm-auto-recruit" type="checkbox" ${selCfg.auto_recruit ? "checked" : ""}> Tự chiêu binh</label>
          <label>Dự trữ Dân <input id="bm-res-pop" class="num-sm" type="number" min="0" value="${selCfg.recruit_reserve_pop ?? 0}"></label>
          <label>Dự trữ Vàng <input id="bm-res-gold" class="num-sm" type="number" min="0" value="${selCfg.recruit_reserve_gold ?? 0}"></label>
        </div>
        <div class="form-row" style="margin-top:2px;">
          <label>Chế độ định mức <select id="bm-refill-mode">${optsHtml(refillModesCat, selCfg.refill_mode || "per_squad")}</select></label>
          <span id="bm-shared-row" class="form-row" style="margin:0;">
            <label>Bộ <input id="bm-sh-inf" class="num-sm" type="number" min="0" value="${curShared.infantry ?? 0}"></label>
            <label>Kỵ <input id="bm-sh-cav" class="num-sm" type="number" min="0" value="${curShared.cavalry ?? 0}"></label>
            <label>Cung <input id="bm-sh-arc" class="num-sm" type="number" min="0" value="${curShared.archery ?? 0}"></label>
          </span>
        </div>
        <div class="field" style="margin-top:6px;margin-bottom:6px;">
          <label>Mục tiêu (Trại Man &amp; Quân hội)</label>
          <div class="bm-tribes-grid">${tribeChecks}</div>
        </div>
        <div class="hint" style="margin:4px 0 0;">
          💡 Chiến thuật giao chiến đang dùng chung từ lõi <b>Chiến Trường</b>:
          <strong>${esc(btModeLbl)}</strong> · <strong>${esc(btCounterLbl)}</strong>.
          <button id="btn-bm-go-battle-tab" type="button" class="btn-sm" style="margin-left:6px;">🎯 Chỉnh chiến thuật</button>
        </div>
      </div>`;
  }

  const reserveText = bmMil
    ? (bmMil.recruits || []).map((r) => `${r.name}: ${fmtNum(r.count)}`).join(" · ") || "Kho dự bị trống"
    : "—";
  const bmOrderedIds = dedupeArmyIds(selCfg?.army_ids);
  const bmPresentIds = mergedArmies.map((a) => String(a.id));
  const bmActiveOrderedIds = filterOrderByPresentArmies(bmOrderedIds, bmPresentIds);
  const bmOrderPos = new Map(bmActiveOrderedIds.map((id, i) => [id, i]));
  const sortedMergedArmies = sortArmiesByOrder(mergedArmies, bmOrderedIds);
  const selectedIds = new Set(bmOrderedIds);
  const armyRowsHtml = !selCfg
    ? `<tr><td colspan="9" class="hint" style="text-align:center;">Chọn một Căn cứ ở panel bên trái để xem đội quân.</td></tr>`
    : isOutpost && !ownerCityId
      ? `<tr><td colspan="9" class="hint" style="text-align:center;">Chọn "Thành quản quân" cho Doanh trại để nạp danh sách đội quân.</td></tr>`
      : sortedMergedArmies.length
        ? sortedMergedArmies
            .map((a) => {
              const advTxt = a.advisorTitle ? `<br><small class="hint" style="margin:0;">Mưu sĩ: ${esc(a.advisorTitle)}</small>` : "";
              const loadTxt = a.capacity ? `${fmtNum(a.load)}/${fmtNum(a.capacity)} chỗ` : "";
              const gearTxt = a._hasRich ? (a.gear_summary || "—") : "—";
              const stTxt = esc(formatArmyStatus(a));
              const editDis = !a._hasRich || a.edit_locked ? "disabled" : "";
              const eqDis = !a._hasRich || a.equip_locked ? "disabled" : "";
              const trDis = !a._hasRich || !a.transfer_eligible ? "disabled" : "";
              const disTitle = !a._hasRich ? ` title="Bấm Tải quân để mở thao tác biên chế"` : "";
              const pos = bmOrderPos.has(String(a.id)) ? bmOrderPos.get(String(a.id)) : -1;
              return `<tr>
                ${renderOrderSlotCell(pos, bmActiveOrderedIds.length, a.id, "bm-army-up", "bm-army-down")}
                <td class="center"><input type="checkbox" data-bm-army="${esc(a.id)}" ${selectedIds.has(String(a.id)) ? "checked" : ""}></td>
                <td><strong>${esc(a.officerTitle || a.id)}</strong>${advTxt}</td>
                <td class="num">${fmtNum(a.units)}${loadTxt ? `<br><small class="hint" style="margin:0;">${loadTxt}</small>` : ""}</td>
                <td data-bm-target="${esc(a.id)}">${esc(formatBmTargetCell(a))}</td>
                <td title="${esc(gearTxt)}">${esc(gearTxt.slice(0, 32))}${gearTxt.length > 32 ? "…" : ""}</td>
                <td class="center">${a.morale}</td>
                <td>${stTxt}</td>
                <td class="center">
                  <div class="mil-row-actions">
                    <button type="button" class="btn-sm btn-bm-mil-edit" data-aid="${esc(a.id)}" ${editDis}${disTitle}>Sửa</button>
                    <button type="button" class="btn-sm btn-bm-mil-equip" data-aid="${esc(a.id)}" ${eqDis}${disTitle}>Quân giới</button>
                    <button type="button" class="btn-sm btn-bm-mil-transfer" data-aid="${esc(a.id)}" ${trDis}${disTitle}>Chuyển</button>
                    <button type="button" class="btn-sm btn-danger btn-bm-mil-release" data-aid="${esc(a.id)}" ${editDis}${disTitle}>Giải</button>
                  </div>
                </td>
              </tr>`;
            })
            .join("")
        : `<tr><td colspan="9" class="hint" style="text-align:center;">Không có đội quân nào ở thành này (hoặc bấm "Tải quân" / "Đồng bộ Căn cứ").</td></tr>`;

  const scanSites = state.binhManScanSites || [];
  const scanRowsHtml = scanSites.length
    ? scanSites
        .map((s) => {
          const nameTxt = s.kind === "festival"
            ? `Hội · ${esc(s.title)}`
            : formatManTargetName(s.camp, s.title, s.level);
          const marchTxt = s.march_seconds != null ? formatDurationShort(s.march_seconds) : "—";
          return `<tr>
            <td>${nameTxt}</td>
            <td class="center">(${s.x}, ${s.y})</td>
            <td class="num">${s.distance} ô</td>
            <td class="num">${marchTxt}</td>
            <td class="center">${s.fighting ? "⚔️ Đang đánh" : "🟢 Trống"}</td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="5" class="hint" style="text-align:center;">Bấm "Quét mục tiêu" để xem các mục tiêu quanh căn cứ đang chọn.</td></tr>`;

  const festival = data.festival || null;
  let festivalHtml = "";
  if (festival && festival.active && festival.counters) {
    const cap = festival.cap ?? 0;
    const pills = Object.values(festival.counters)
      .map((c) => {
        const heldTxt = c.held ? ` (giữ ${c.held})` : "";
        const avail = c.available ?? c.left;
        return `<span class="pill ${avail > 0 ? "ok" : ""}">${esc(c.title)}: ${c.left}/${cap}${heldTxt}</span>`;
      })
      .join("");
    if (pills) festivalHtml = pills;
  } else if (festival && !festival.active) {
    const phaseTxt =
      festival.phase === "before"
        ? "Chưa mở"
        : festival.error
          ? "Không tải được"
          : "Hết sự kiện";
    festivalHtml = `<span class="pill">Quân hội: ${phaseTxt}</span>`;
  }

  const emblemHtml = manCollection.length
    ? manCollection
        .map(
          (m) =>
            `<span class="pill ${m.count >= m.goal ? "ok" : ""}">${esc(m.title)}: ${m.count}/${m.goal}</span>`,
        )
        .join("")
    : `<span class="hint" style="margin:0;">Chưa có dữ liệu phù hiệu.</span>`;

  root.innerHTML = `
    <div class="grid-binhman">
      <div class="card bm-base-panel">
        <div class="card-title">
          <span>🗺️ Danh sách Căn cứ</span>
        </div>
        <div id="bm-base-table-wrap" class="table-wrap" style="max-height:calc(100vh - 210px);">
          <table class="bm-base-table">
            <thead><tr><th class="center bm-col-tight">Bật</th><th>Căn cứ</th><th class="center bm-col-tight">R</th><th>Mục tiêu</th><th class="center bm-col-tight">Đội</th></tr></thead>
            <tbody>${baseRowsHtml}</tbody>
          </table>
        </div>
      </div>

      <div class="bm-main-panel">
        <div class="card">
          <div class="card-title">
            <span>🏹 Cấu hình Bình Man</span>
            <div class="form-row" style="margin:0;">
              <button id="btn-bm-sync" type="button" class="btn-primary btn-sm">🔄 Đồng bộ Căn cứ</button>
              <button id="btn-bm-scan" type="button" class="btn-sm">🔍 Quét mục tiêu</button>
              <button id="btn-bm-claim" type="button" class="btn-sm">🏅 Đổi Phù hiệu</button>
              <button id="btn-tgl-bm" type="button" class="btn-success btn-sm">▶️ Bắt đầu Bình Man</button>
            </div>
          </div>
          <div class="form-row" style="margin-bottom:2px;">
            <label><input id="bm-auto-claim" type="checkbox" ${bm.auto_claim_emblems ? "checked" : ""}> Tự động đổi Phù hiệu Man tộc khi đủ mốc</label>
            <label>Chu kỳ <input id="bm-interval" class="num-sm" type="number" min="2" max="600" value="${bm.interval_seconds ?? 10}">s</label>
            <span class="bm-status-row">${festivalHtml}${emblemHtml}</span>
          </div>
          ${baseCfgHtml}
        </div>

        <div class="card">
          <div class="card-title">
            <span>🛡️ Đội quân xuất kích &amp; Biên chế Quân đội${isOutpost ? ` <small class="hint" style="margin:0;font-weight:400;">(cùng 1 Thành quản quân)</small>` : ""}</span>
            <div class="form-row" style="margin:0;">
              <button id="btn-bm-load-armies" type="button" class="btn-primary btn-sm" ${!ownerCityId ? "disabled" : ""}>🔄 Tải quân</button>
              <button id="btn-bm-new-army" type="button" class="btn-sm" ${!bmMil ? "disabled" : ""}>➕ Lập đội mới</button>
              <button id="btn-bm-recruit" type="button" class="btn-sm" ${!bmMil ? "disabled" : ""}>🪖 Chiêu binh</button>
            </div>
          </div>
          <div class="mil-summary-bar">
            <span>Giới hạn đội: <strong>${mergedArmies.length}/${bmMil?.army_limit || "?"}</strong></span>
            <span>Dự bị: <strong>${esc(reserveText)}</strong></span>
            ${bmMil ? `<span>Dân rảnh: <strong>${fmtNum(bmMil.available_pop || 0)}</strong> · Vàng: <strong>${fmtNum(Math.floor(bmMil.gold || 0))}</strong></span>` : `<span class="hint" style="margin:0;">Bấm "Tải quân" để xem kho dự bị và thao tác biên chế.</span>`}
          </div>
          <div id="bm-army-table-wrap" class="table-wrap" style="max-height:310px;">
            <table class="bm-army-table">
              <thead>
                <tr>
                  <th class="center army-order-cell">#</th>
                  <th class="center">Chọn</th>
                  <th>Võ tướng / Mưu sĩ</th>
                  <th class="num">Quân / Sức chứa</th>
                  <th>Định mức Biên chế</th>
                  <th>Quân giới</th>
                  <th class="center">Sĩ khí</th>
                  <th>Trạng thái</th>
                  <th class="center">Thao tác</th>
                </tr>
              </thead>
              <tbody>${armyRowsHtml}</tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <div class="card-title"><span>📍 Xem trước mục tiêu</span></div>
          <div class="table-wrap" style="max-height:240px;">
            <table>
              <thead><tr><th>Mục tiêu</th><th class="center">Tọa độ</th><th class="num">Khoảng cách</th><th class="num">Hành quân</th><th class="center">Trạng thái</th></tr></thead>
              <tbody>${scanRowsHtml}</tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <div class="card-title">
            <span>📜 Nhật ký Bình Man</span>
            <button id="btn-clr-bm" type="button" class="btn-sm">🗑️ Xóa</button>
          </div>
          <pre id="log-binhman" class="log-box">Đang tải nhật ký...</pre>
        </div>
      </div>
    </div>`;

  const baseWrap = root.querySelector("#bm-base-table-wrap");
  if (baseWrap && prevBaseScroll !== undefined) baseWrap.scrollTop = prevBaseScroll;
  const bmArmyWrap = root.querySelector("#bm-army-table-wrap");
  if (bmArmyWrap && prevArmyScroll !== undefined) bmArmyWrap.scrollTop = prevArmyScroll;

  if (!state.binhManData && !state._bmLoading) {
    state._bmLoading = true;
    refreshBinhManData(root).finally(() => {
      state._bmLoading = false;
    });
  }

  const flushBmIfPending = async () => {
    bindGlobal({ save: false, isBlur: true });
    if (getSelBase()) bindSel({ save: false, isBlur: true });
    if (state.saveTimer || state.profileSaveInFlight || state.profileSaveQueued) {
      await saveProfileNow({ silent: true });
    }
  };

  const updateBaseRowSummary = (bid, cfg) => {
    if (!bid || !cfg) return;
    const tr = Array.from(root.querySelectorAll("[data-bm-select]")).find(
      (el) => el.dataset.bmSelect === bid,
    );
    if (!tr) return;
    const rCell = tr.querySelector('[data-bm-cell="radius"]');
    if (rCell) rCell.textContent = String(cfg.radius ?? 30);
    const tCell = tr.querySelector('[data-bm-cell="types"]');
    if (tCell) tCell.innerHTML = `<small>${esc(formatTypesSummary(cfg))}</small>`;
    const aCell = tr.querySelector('[data-bm-cell="armies"]');
    if (aCell) aCell.textContent = `${(cfg.army_ids || []).length} đội`;
  };

  const updateArmyTargetCells = () => {
    mergedArmies.forEach((a) => {
      const td = root.querySelector(`[data-bm-target="${CSS.escape ? CSS.escape(a.id) : a.id}"]`);
      if (td) td.textContent = formatBmTargetCell(a);
    });
  };

  const parseNumField = (id, currentVal, fallback, isBlur) => {
    const raw = $(id)?.value?.trim();
    if (raw === "" || raw === undefined) {
      return isBlur ? fallback : (Number.isFinite(Number(currentVal)) ? Number(currentVal) : fallback);
    }
    const n = Number(raw);
    return Number.isFinite(n) ? n : (isBlur ? fallback : currentVal);
  };

  const bindGlobal = ({ save = true, isBlur = true } = {}) => {
    const liveBm = getBm();
    if (!liveBm) return;
    if ($("bm-auto-claim")) liveBm.auto_claim_emblems = $("bm-auto-claim").checked;
    if ($("bm-interval")) {
      const nextInt = parseNumField("bm-interval", liveBm.interval_seconds ?? 10, 10, isBlur);
      liveBm.interval_seconds = isBlur ? Math.max(2, Math.min(600, nextInt)) : Math.max(1, Math.min(600, nextInt));
    }
    if (save) scheduleProfileSave();
  };

  const bindSel = ({ save = true, isBlur = true } = {}) => {
    const liveCfg = getSelBase();
    if (!liveCfg) return;
    const nextRadius = parseNumField("bm-radius", liveCfg.radius ?? 30, 30, isBlur);
    liveCfg.radius = isBlur ? Math.max(1, Math.min(512, nextRadius)) : nextRadius;
    const nextMaxRuns = parseNumField("bm-max-runs", liveCfg.max_runs ?? 0, 0, isBlur);
    liveCfg.max_runs = Math.max(0, nextMaxRuns);
    liveCfg.allow_reinforce = $("bm-reinforce").checked;
    liveCfg.skip_wounded = $("bm-skip-wounded").checked;
    const nextMinMorale = parseNumField("bm-min-morale", liveCfg.min_morale ?? 20, 20, isBlur);
    liveCfg.min_morale = isBlur ? Math.max(20, Math.min(100, nextMinMorale)) : nextMinMorale;
    liveCfg.auto_train_morale = $("bm-auto-train").checked;
    liveCfg.train_morale_goal = Number($("bm-train-goal").value || 60);
    liveCfg.auto_refill = $("bm-auto-refill").checked;
    liveCfg.refill_mode = $("bm-refill-mode").value;
    const curSh = liveCfg.shared_targets || {};
    liveCfg.shared_targets = {
      infantry: Math.max(0, parseNumField("bm-sh-inf", curSh.infantry ?? 0, 0, isBlur)),
      cavalry: Math.max(0, parseNumField("bm-sh-cav", curSh.cavalry ?? 0, 0, isBlur)),
      archery: Math.max(0, parseNumField("bm-sh-arc", curSh.archery ?? 0, 0, isBlur)),
    };
    liveCfg.allow_partial_refill = $("bm-partial-refill").checked;
    liveCfg.auto_balance = $("bm-auto-balance").checked;
    liveCfg.auto_recruit = $("bm-auto-recruit").checked;
    liveCfg.recruit_reserve_pop = Math.max(0, parseNumField("bm-res-pop", liveCfg.recruit_reserve_pop ?? 0, 0, isBlur));
    liveCfg.recruit_reserve_gold = Math.max(0, parseNumField("bm-res-gold", liveCfg.recruit_reserve_gold ?? 0, 0, isBlur));
    if ($("bm-from-city")) liveCfg.from_city_id = $("bm-from-city").value;
    if ($("bm-auto-move")) liveCfg.auto_move_camp = $("bm-auto-move").checked;
    if ($("bm-approach")) {
      const nextApp = parseNumField("bm-approach", liveCfg.approach_distance ?? 2, 2, isBlur);
      liveCfg.approach_distance = isBlur ? Math.max(0, Math.min(20, nextApp)) : nextApp;
    }
    if ($("bm-army-thr")) {
      const nextThr = parseNumField("bm-army-thr", liveCfg.army_threshold ?? 30, 30, isBlur);
      liveCfg.army_threshold = isBlur ? Math.max(0, Math.min(95, nextThr)) : nextThr;
    }
    liveCfg.man_types = Array.from(root.querySelectorAll("[data-bm-tribe]:checked")).map((el) => el.dataset.bmTribe);
    const bmArmyChks = root.querySelectorAll("[data-bm-army]");
    if (bmArmyChks.length > 0) {
      liveCfg.army_ids = filterOrderByPresentArmies(
        liveCfg.army_ids,
        Array.from(bmArmyChks).map((el) => el.dataset.bmArmy),
      );
    }
    updateBaseRowSummary(selId, liveCfg);
    updateArmyTargetCells();
    if (save) scheduleProfileSave();
  };

  if (state.saveTimer || state.profileSaveInFlight || state.profileSaveQueued) {
    setManSaveStatus("saving");
  }

  $("btn-tgl-bm").onclick = () => {
    bindGlobal({ save: false, isBlur: true });
    if (getSelBase()) bindSel({ save: false, isBlur: true });
    toggleTask("binhman");
  };
  if ($("btn-bm-save")) {
    $("btn-bm-save").onclick = async () => {
      bindGlobal({ save: false, isBlur: true });
      if (getSelBase()) bindSel({ save: false, isBlur: true });
      try {
        await saveProfileNow({ silent: false });
      } catch (err) {
        showToast(`Lỗi lưu cấu hình: ${err.message}`, "error");
      }
    };
  }
  if ($("btn-bm-go-battle-tab")) {
    $("btn-bm-go-battle-tab").onclick = () => {
      state.activeTab = "battle";
      renderActiveTab();
    };
  }
  $("btn-bm-sync").onclick = async () => {
    try {
      await flushBmIfPending();
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/sync/binhman`, { method: "POST" });
      state.binhManData = res;
      if (res.binh_man) state.profile.binh_man = res.binh_man;
      showToast("Đã đồng bộ danh sách Căn cứ Bình Man.", "success");
      renderBinhManTab(root);
    } catch (err) {
      showToast(err.message, "error");
    }
  };
  $("btn-bm-scan").onclick = async () => {
    if (!selId) return showToast("Chưa chọn Căn cứ để quét.", "error");
    try {
      bindGlobal({ save: false, isBlur: true });
      if (getSelBase()) bindSel({ save: false, isBlur: true });
      await saveProfileNow({ silent: true });
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/binhman/scan`, {
        method: "POST",
        body: JSON.stringify({ base_id: selId }),
      });
      state.binhManScanSites = res.sites || [];
      showToast(`Tìm thấy ${state.binhManScanSites.length} Trại Man quanh căn cứ.`, "success");
      renderBinhManTab(root);
    } catch (err) {
      showToast(err.message, "error");
    }
  };
  $("btn-bm-claim").onclick = async () => {
    try {
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/binhman/claim-emblems`, { method: "POST" });
      showToast(`Đã đổi ${(res.claimed || []).length} mốc Phù hiệu Man tộc.`, "success");
      refreshBinhManData(root);
    } catch (err) {
      showToast(err.message, "error");
    }
  };
  $("btn-bm-load-armies").onclick = async () => {
    if (!ownerCityId) return;
    try {
      await flushBmIfPending();
      await loadMilitaryCityState(ownerCityId, { render: false });
      await refreshBinhManData(root);
    } catch (err) {
      showToast(`Không tải được quân đội: ${err.message}`, "error");
    }
  };
  const bmMilOpts = {
    cityId: ownerCityId,
    source: "binhman",
    onAfter: () => refreshBinhManData(root),
  };
  $("btn-bm-new-army").onclick = async () => {
    await flushBmIfPending();
    openSaveArmyModal(null, bmMilOpts);
  };
  $("btn-bm-recruit").onclick = async () => {
    await flushBmIfPending();
    openRecruitModal(bmMilOpts);
  };
  root.querySelectorAll(".btn-bm-mil-edit").forEach((btn) => {
    btn.onclick = async () => {
      const a = mergedArmies.find((x) => x.id === btn.dataset.aid);
      if (a && a._hasRich) {
        await flushBmIfPending();
        openSaveArmyModal(a, bmMilOpts);
      }
    };
  });
  root.querySelectorAll(".btn-bm-mil-equip").forEach((btn) => {
    btn.onclick = async () => {
      const a = mergedArmies.find((x) => x.id === btn.dataset.aid);
      if (a && a._hasRich) {
        await flushBmIfPending();
        openEquipArmyModal(a, bmMilOpts);
      }
    };
  });
  root.querySelectorAll(".btn-bm-mil-transfer").forEach((btn) => {
    btn.onclick = async () => {
      const a = mergedArmies.find((x) => x.id === btn.dataset.aid);
      if (a && a._hasRich) {
        await flushBmIfPending();
        openTransferModal(a, bmMilOpts);
      }
    };
  });
  root.querySelectorAll(".btn-bm-mil-release").forEach((btn) => {
    btn.onclick = async () => {
      const a = mergedArmies.find((x) => x.id === btn.dataset.aid);
      if (!a || !a._hasRich) return;
      if (!confirm(`Giải thể đội quân của ${a.officerTitle || a.id}? Quân sẽ trở về kho dự bị.`)) return;
      try {
        await flushBmIfPending();
        const res = await api(`/api/accounts/${encKey(state.currentKey)}/military/release-army`, {
          method: "POST",
          body: JSON.stringify({ city_id: ownerCityId, army_id: a.id }),
        });
        applyMilitaryResponseState(res);
        showToast("Đã giải thể đội quân.", "success");
        await refreshBinhManData(root);
      } catch (err) {
        showToast(`Không giải đội được: ${err.message}`, "error");
      }
    };
  });
  $("bm-auto-claim").onchange = () => bindGlobal({ save: true, isBlur: true });
  $("bm-interval").oninput = () => bindGlobal({ save: true, isBlur: false });
  $("bm-interval").onchange = () => bindGlobal({ save: true, isBlur: true });
  $("btn-clr-bm").onclick = async () => {
    await api(`/api/accounts/${encKey(state.currentKey)}/logs/clear`, {
      method: "POST",
      body: JSON.stringify({ channel: "binhman" }),
    });
    loadLogsInto("log-binhman", "binhman");
  };

  root.querySelectorAll("[data-bm-enable]").forEach((cb) => {
    cb.onchange = (e) => {
      e.stopPropagation();
      const bid = cb.dataset.bmEnable;
      const liveBm = getBm();
      if (liveBm && liveBm.bases[bid]) {
        liveBm.bases[bid].enabled = cb.checked;
        scheduleProfileSave();
      }
    };
  });
  root.querySelectorAll("[data-bm-select]").forEach((tr) => {
    tr.onclick = (e) => {
      if (e.target.tagName === "INPUT") return;
      if (getSelBase()) bindSel({ save: false, isBlur: true });
      state.selectedBinhManBaseId = tr.dataset.bmSelect;
      renderBinhManTab(root);
    };
  });

  if (selCfg) {
    [
      "bm-radius",
      "bm-max-runs",
      "bm-min-morale",
      "bm-sh-inf",
      "bm-sh-cav",
      "bm-sh-arc",
      "bm-res-pop",
      "bm-res-gold",
      "bm-approach",
      "bm-army-thr",
    ].forEach((id) => {
      const el = $(id);
      if (el) {
        el.oninput = () => bindSel({ save: true, isBlur: false });
        el.onchange = () => bindSel({ save: true, isBlur: true });
      }
    });
    [
      "bm-reinforce",
      "bm-skip-wounded",
      "bm-auto-train",
      "bm-train-goal",
      "bm-auto-refill",
      "bm-refill-mode",
      "bm-partial-refill",
      "bm-auto-balance",
      "bm-auto-recruit",
      "bm-auto-move",
    ].forEach((id) => {
      const el = $(id);
      if (el) el.onchange = () => bindSel({ save: true, isBlur: true });
    });
    if ($("bm-from-city")) {
      $("bm-from-city").onchange = () => {
        const liveCfg = getSelBase();
        if (!liveCfg) return;
        liveCfg.from_city_id = $("bm-from-city").value;
        liveCfg.army_ids = [];
        scheduleProfileSave();
        renderBinhManTab(root);
      };
    }
    root.querySelectorAll("[data-bm-tribe]").forEach((cb) => {
      cb.onchange = () => bindSel({ save: true, isBlur: true });
    });
    root.querySelectorAll("[data-bm-army]").forEach((cb) => {
      cb.onchange = () => {
        const liveCfg = getSelBase();
        if (!liveCfg) return;
        liveCfg.army_ids = toggleArmyIdInOrder(liveCfg.army_ids, cb.dataset.bmArmy, cb.checked);
        bindSel({ save: true, isBlur: true });
        renderBinhManTab(root);
      };
    });
    root.querySelectorAll(".bm-army-up, .bm-army-down").forEach((btn) => {
      btn.onclick = () => {
        const liveCfg = getSelBase();
        if (!liveCfg) return;
        const delta = btn.classList.contains("bm-army-up") ? -1 : 1;
        bindSel({ save: false, isBlur: true });
        liveCfg.army_ids = moveArmyIdInOrder(liveCfg.army_ids, btn.dataset.aid, delta);
        updateBaseRowSummary(selId, liveCfg);
        scheduleProfileSave();
        renderBinhManTab(root);
      };
    });
  }

  updateRunningButtonsOnly();
  loadLogsInto("log-binhman", "binhman");
}

// ---------------------------------------------------------------------------
// TAB 2A++: GỌI MAN ĐA CĂN CỨ (THÀNH TRÌ & DOANH TRẠI)
// ---------------------------------------------------------------------------
async function refreshGoiManData(root) {
  if (!state.currentKey) return;
  const targetRoot = root || $("tab-content");
  try {
    const data = await api(`/api/accounts/${encKey(state.currentKey)}/goiman`);
    state.goiManData = data;
    const hasPendingSave = !!(state.saveTimer || state.profileSaveInFlight || state.profileSaveQueued);
    const editing = isEditingInTabContent();
    if (data.goi_man && !hasPendingSave && !editing) {
      state.profile.goi_man = data.goi_man;
    }
    if (state.activeTab === "goiman" && targetRoot && !editing) renderGoiManTab(targetRoot);
  } catch (err) {
    showToast(`Không tải được dữ liệu Gọi Man: ${err.message}`, "error");
  }
}

function renderGoiManTab(root) {
  const prevBaseScroll = root.querySelector("#gm-base-table-wrap")?.scrollTop;
  const prevArmyScroll = root.querySelector("#gm-army-table-wrap")?.scrollTop;
  const getGm = () => {
    if (!state.profile) return null;
    state.profile.goi_man = state.profile.goi_man || {
      auto_claim_emblems: false,
      caller_enabled: false,
      caller_account_key: "",
      interval_seconds: 10,
      bases: {},
    };
    state.profile.goi_man.bases = state.profile.goi_man.bases || {};
    return state.profile.goi_man;
  };
  const gm = getGm();
  if (!gm) return;
  const data = state.goiManData || {};
  const cities = data.cities || [];
  const outposts = data.outposts || [];
  const armiesByCity = data.armies_by_city || {};
  const manTribes = state.catalogs.man_tribes || {};
  const manOrder = state.catalogs.man_order || Object.keys(manTribes);
  const manTokens = state.catalogs.man_tokens || {
    basic: { short_label: "Sơ cấp", label: "Man tộc lệnh sơ cấp" },
    medium: { short_label: "Trung cấp", label: "Man tộc lệnh trung cấp" },
    advanced: { short_label: "Cao cấp", label: "Man tộc lệnh cao cấp" },
  };
  const manTokenOrder = state.catalogs.man_token_order || ["basic", "medium", "advanced"];
  const minNearR = Number(state.catalogs.goi_man_min_near_radius ?? 1);
  const maxNearR = Number(state.catalogs.goi_man_max_near_radius ?? 20);
  const defaultNearR = Number(state.catalogs.goi_man_default_near_radius ?? 6);
  const refillModesCat = state.catalogs.refill_modes || { per_squad: "Theo từng đội", shared: "Biên chế chung" };
  const bt = state.profile?.battle || {};
  const btModeLbl = state.catalogs.target_modes?.[bt.target_mode || "spread"] || "Phân bổ đồng đều";
  const btCounterLbl = bt.auto_counter_formation !== false ? "Tự khắc chế đội hình" : "Giữ trận mặc định";
  const baseKeys = Object.keys(gm.bases);
  if (!state.selectedGoiManBaseId || !gm.bases[state.selectedGoiManBaseId]) {
    state.selectedGoiManBaseId = baseKeys[0] || "";
  }
  const selId = state.selectedGoiManBaseId;
  const getSelBase = () => {
    const liveGm = getGm();
    return liveGm && selId ? liveGm.bases[selId] || null : null;
  };
  const selCfg = getSelBase();
  const isOutpost = selCfg?.base_kind === "outpost";
  const ownerCityId = selCfg ? (isOutpost ? (selCfg.from_city_id || "") : selCfg.base_id) : "";
  const gmCityState = ownerCityId ? getMilitaryCityState(ownerCityId) : null;
  const gmMil = gmCityState?.military || null;
  const gmRichArmies = gmCityState?.armies || [];
  const gmRichMap = Object.fromEntries(gmRichArmies.map((a) => [String(a.id), a]));

  const coordMap = {};
  cities.forEach((c) => (coordMap[c.id] = `(${c.x}, ${c.y})`));
  outposts.forEach((o) => (coordMap[o.id] = `(${o.x}, ${o.y})`));

  const formatTypesSummary = (cfg) =>
    (cfg.man_types || []).map((t) => manTribes[t]?.title || t).join(", ") || "Chưa chọn";

  const formatManTargetName = (campId, fallbackTitle, fallbackLevel) => {
    const spec = manTribes[campId];
    if (spec?.kind === "festival") return `Hội · ${esc(spec.title || fallbackTitle || campId)}`;
    if (spec) return `Lv.${spec.level ?? fallbackLevel ?? 0} ${esc(spec.title || fallbackTitle || campId)}`;
    return `Lv.${fallbackLevel ?? 0} ${esc(fallbackTitle || campId)}`;
  };

  const baseRowsHtml = baseKeys.length
    ? baseKeys
        .map((bid) => {
          const cfg = gm.bases[bid];
          const icon = cfg.base_kind === "outpost" ? "⛺" : "🏰";
          const activeCls = bid === selId ? " selected" : "";
          const typesTxt = formatTypesSummary(cfg);
          const coordTxt = coordMap[bid] || "";
          return `<tr class="row-clickable${activeCls}" data-gm-select="${esc(bid)}">
            <td class="center bm-col-tight"><input type="checkbox" data-gm-enable="${esc(bid)}" ${cfg.enabled ? "checked" : ""}></td>
            <td class="bm-wrap">${icon} <strong>${esc(cfg.name || bid)}</strong>${coordTxt ? `<br><small class="hint" style="margin:0;">${esc(coordTxt)}</small>` : ""}</td>
            <td class="center bm-col-tight" data-gm-cell="near_radius">${cfg.near_radius ?? 6}</td>
            <td class="bm-wrap" data-gm-cell="types"><small>${esc(typesTxt)}</small></td>
            <td class="center bm-col-tight" data-gm-cell="armies">${(cfg.army_ids || []).length} đội</td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="5" class="hint" style="text-align:center;">Chưa có căn cứ nào. Bấm "Đồng bộ Căn cứ" để tải Thành trì &amp; Doanh trại.</td></tr>`;

  const availArmies = ownerCityId ? (armiesByCity[ownerCityId] || []) : [];
  const mergedArmies = availArmies.map((a) => {
    const rich = gmRichMap[String(a.id)] || null;
    if (!rich) return { ...a, _hasRich: false };
    return {
      ...rich,
      ...a,
      advisorTitle: rich.advisorTitle || a.advisorTitle || "",
      capacity: rich.capacity,
      load: rich.load,
      gear_summary: rich.gear_summary,
      groups: rich.groups,
      counts: rich.counts,
      edit_locked: rich.edit_locked,
      equip_locked: rich.equip_locked,
      transfer_eligible: rich.transfer_eligible,
      _hasRich: true,
    };
  });

  const formatGmTargetCell = (army) => {
    if (!selCfg) return "—";
    const isSel = (selCfg.army_ids || []).includes(army.id);
    if (selCfg.refill_mode === "shared" && isSel) {
      return formatSharedTargetPreview(army, selCfg.shared_targets || {});
    }
    return formatTroopTarget(selCfg.squad_targets?.[army.id]);
  };

  let baseCfgHtml = `<div class="bm-base-divider"><p class="hint" style="margin:0;">Chọn một Căn cứ ở panel bên trái để cấu hình chi tiết.</p></div>`;
  if (selCfg) {
    const cityOpts = [
      ...(isOutpost ? [`<option value="" ${ownerCityId === "" ? "selected" : ""}>-- Chọn thành quản quân --</option>`] : []),
      ...cities.map((c) => `<option value="${esc(c.id)}" ${c.id === ownerCityId ? "selected" : ""}>${esc(c.title)} (${c.x}, ${c.y})</option>`),
    ].join("");
    const tribeChecks = manOrder
      .map((tid) => {
        const spec = manTribes[tid] || { title: tid, level: 0, troops_min: 0, troops_max: 0, token_tier: "" };
        const checked = (selCfg.man_types || []).includes(tid) ? "checked" : "";
        const nameTxt = formatManTargetName(tid, spec.title, spec.level);
        const tierLbl = manTokens[spec.token_tier]?.short_label || "";
        const extra = spec.kind === "festival"
          ? `${fmtNum(spec.troops_min)}${tierLbl ? ` · ${tierLbl}` : ""}`
          : `${fmtNum(spec.troops_min)}–${fmtNum(spec.troops_max)}${tierLbl ? ` · ${tierLbl}` : ""}`;
        return `<label>
          <input type="checkbox" data-gm-tribe="${esc(tid)}" ${checked}>
          ${nameTxt} <small class="hint" style="margin:0;">(${extra})</small>
        </label>`;
      })
      .join("");
    const selCoord = coordMap[selCfg.base_id] || "";
    const curShared = selCfg.shared_targets || { infantry: 0, cavalry: 0, archery: 0 };

    baseCfgHtml = `
      <div class="bm-base-divider">
        <div class="bm-base-header">
          <span>
            <strong>${isOutpost ? "⛺ Doanh trại" : "🏰 Thành trì"}: ${esc(selCfg.name || selCfg.base_id)}</strong>
            ${selCoord ? `<small class="hint" style="margin:0 0 0 4px;">${esc(selCoord)}</small>` : ""}
          </span>
          <div class="form-row" style="margin:0;gap:8px;">
            <span id="gm-save-status" class="hint" style="margin:0;font-size:12px;">Tự động lưu khi thay đổi</span>
            <button id="btn-gm-save" type="button" class="btn-primary btn-sm">💾 Lưu cấu hình</button>
          </div>
        </div>
        <div class="form-row">
          <label title="Bán kính đánh bãi sẵn có không tốn lệnh & giới hạn vòng ô đích kéo về">Bán kính gần <input id="gm-near-radius" class="num-sm" type="number" min="${minNearR}" max="${maxNearR}" value="${selCfg.near_radius ?? defaultNearR}"> ô</label>
          <label>Số lượt tối đa <input id="gm-max-runs" class="num-sm" type="number" min="0" value="${selCfg.max_runs ?? 0}" title="0 = không giới hạn"></label>
          <label>Sĩ khí tối thiểu <input id="gm-min-morale" class="num-sm" type="number" min="20" max="100" value="${selCfg.min_morale ?? 20}"></label>
          <label><input id="gm-auto-train" type="checkbox" ${selCfg.auto_train_morale ? "checked" : ""}> Tự luyện sĩ khí</label>
          <label>Mục tiêu sĩ khí <select id="gm-train-goal">${optsHtml(state.catalogs.train_morale_goals, String(selCfg.train_morale_goal ?? 60))}</select></label>
          <label><input id="gm-skip-wounded" type="checkbox" ${selCfg.skip_wounded ? "checked" : ""}> Bỏ qua trọng thương</label>
        </div>
        ${
          isOutpost
            ? `<div class="bm-outpost-box">
                <div class="form-row" style="margin:0;">
                  <label>Thành quản quân <select id="gm-from-city">${cityOpts || `<option value="">--</option>`}</select></label>
                  <label>Ngưỡng hồi Thành <input id="gm-army-thr" class="num-sm" type="number" min="0" max="95" value="${selCfg.army_threshold ?? 30}">%</label>
                </div>
              </div>`
            : ""
        }
        <div class="form-row" style="margin-top:2px;">
          <label><input id="gm-auto-balance" type="checkbox" ${selCfg.auto_balance ? "checked" : ""}> 1. San đều quân</label>
          <label><input id="gm-auto-refill" type="checkbox" ${selCfg.auto_refill ? "checked" : ""}> 2. Tự bù quân</label>
          <label><input id="gm-partial-refill" type="checkbox" ${selCfg.allow_partial_refill ? "checked" : ""}> Xuất thiếu</label>
          <label><input id="gm-auto-recruit" type="checkbox" ${selCfg.auto_recruit ? "checked" : ""}> Tự chiêu binh</label>
          <label>Dự trữ Dân <input id="gm-res-pop" class="num-sm" type="number" min="0" value="${selCfg.recruit_reserve_pop ?? 0}"></label>
          <label>Dự trữ Vàng <input id="gm-res-gold" class="num-sm" type="number" min="0" value="${selCfg.recruit_reserve_gold ?? 0}"></label>
        </div>
        <div class="form-row" style="margin-top:2px;">
          <label>Chế độ định mức <select id="gm-refill-mode">${optsHtml(refillModesCat, selCfg.refill_mode || "per_squad")}</select></label>
          <span id="gm-shared-row" class="form-row" style="margin:0;">
            <label>Bộ <input id="gm-sh-inf" class="num-sm" type="number" min="0" value="${curShared.infantry ?? 0}"></label>
            <label>Kỵ <input id="gm-sh-cav" class="num-sm" type="number" min="0" value="${curShared.cavalry ?? 0}"></label>
            <label>Cung <input id="gm-sh-arc" class="num-sm" type="number" min="0" value="${curShared.archery ?? 0}"></label>
          </span>
        </div>
        <div class="field" style="margin-top:6px;margin-bottom:6px;">
          <label>Mục tiêu gọi (xoay vòng &amp; fallback theo tồn kho Man tộc lệnh; không tự mua bằng DCoin)</label>
          <div class="bm-tribes-grid">${tribeChecks}</div>
        </div>
        <div class="hint" style="margin:4px 0 0;">
          💡 Thứ tự chuẩn bị quân: <b>San đều quân → Bù lính → Luyện sĩ khí</b>. Chiến thuật dùng chung từ <b>Chiến Trường</b>:
          <strong>${esc(btModeLbl)}</strong> · <strong>${esc(btCounterLbl)}</strong>.
          <button id="btn-gm-go-battle-tab" type="button" class="btn-sm" style="margin-left:6px;">🎯 Chỉnh chiến thuật</button>
        </div>
      </div>`;
  }

  const reserveText = gmMil
    ? (gmMil.recruits || []).map((r) => `${r.name}: ${fmtNum(r.count)}`).join(" · ") || "Kho dự bị trống"
    : "—";
  const gmOrderedIds = dedupeArmyIds(selCfg?.army_ids);
  const gmPresentIds = mergedArmies.map((a) => String(a.id));
  const gmActiveOrderedIds = filterOrderByPresentArmies(gmOrderedIds, gmPresentIds);
  const gmOrderPos = new Map(gmActiveOrderedIds.map((id, i) => [id, i]));
  const sortedMergedArmies = sortArmiesByOrder(mergedArmies, gmOrderedIds);
  const selectedIds = new Set(gmOrderedIds);
  const armyRowsHtml = !selCfg
    ? `<tr><td colspan="9" class="hint" style="text-align:center;">Chọn một Căn cứ ở panel bên trái để xem đội quân.</td></tr>`
    : isOutpost && !ownerCityId
      ? `<tr><td colspan="9" class="hint" style="text-align:center;">Chọn "Thành quản quân" cho Doanh trại để nạp danh sách đội quân.</td></tr>`
      : sortedMergedArmies.length
        ? sortedMergedArmies
            .map((a) => {
              const advTxt = a.advisorTitle ? `<br><small class="hint" style="margin:0;">Mưu sĩ: ${esc(a.advisorTitle)}</small>` : "";
              const loadTxt = a.capacity ? `${fmtNum(a.load)}/${fmtNum(a.capacity)} chỗ` : "";
              const gearTxt = a._hasRich ? (a.gear_summary || "—") : "—";
              const stTxt = esc(formatArmyStatus(a));
              const editDis = !a._hasRich || a.edit_locked ? "disabled" : "";
              const eqDis = !a._hasRich || a.equip_locked ? "disabled" : "";
              const trDis = !a._hasRich || !a.transfer_eligible ? "disabled" : "";
              const disTitle = !a._hasRich ? ` title="Bấm Tải quân để mở thao tác biên chế"` : "";
              const pos = gmOrderPos.has(String(a.id)) ? gmOrderPos.get(String(a.id)) : -1;
              return `<tr>
                ${renderOrderSlotCell(pos, gmActiveOrderedIds.length, a.id, "gm-army-up", "gm-army-down")}
                <td class="center"><input type="checkbox" data-gm-army="${esc(a.id)}" ${selectedIds.has(String(a.id)) ? "checked" : ""}></td>
                <td><strong>${esc(a.officerTitle || a.id)}</strong>${advTxt}</td>
                <td class="num">${fmtNum(a.units)}${loadTxt ? `<br><small class="hint" style="margin:0;">${loadTxt}</small>` : ""}</td>
                <td data-gm-target="${esc(a.id)}">${esc(formatGmTargetCell(a))}</td>
                <td title="${esc(gearTxt)}">${esc(gearTxt.slice(0, 32))}${gearTxt.length > 32 ? "…" : ""}</td>
                <td class="center">${a.morale}</td>
                <td>${stTxt}</td>
                <td class="center">
                  <div class="mil-row-actions">
                    <button type="button" class="btn-sm btn-gm-mil-edit" data-aid="${esc(a.id)}" ${editDis}${disTitle}>Sửa</button>
                    <button type="button" class="btn-sm btn-gm-mil-equip" data-aid="${esc(a.id)}" ${eqDis}${disTitle}>Quân giới</button>
                    <button type="button" class="btn-sm btn-gm-mil-transfer" data-aid="${esc(a.id)}" ${trDis}${disTitle}>Chuyển</button>
                    <button type="button" class="btn-sm btn-danger btn-gm-mil-release" data-aid="${esc(a.id)}" ${editDis}${disTitle}>Giải</button>
                  </div>
                </td>
              </tr>`;
            })
            .join("")
        : `<tr><td colspan="9" class="hint" style="text-align:center;">Không có đội quân nào ở thành này (hoặc bấm "Tải quân" / "Đồng bộ Căn cứ").</td></tr>`;

  const tokenStock = state.goiManScanResult?.token_stock || data.token_stock || {};
  const callerStock = state.goiManScanResult?.caller_token_stock || data.caller_token_stock || null;
  const renderStockPills = (stock, prefix) =>
    manTokenOrder
      .map((tier) => {
        const cnt = stock?.[tier] ?? 0;
        const lbl = manTokens[tier]?.short_label || tier;
        return `<span class="pill ${cnt > 0 ? "ok" : ""}">${esc(prefix)}${esc(lbl)}: ${fmtNum(cnt)}</span>`;
      })
      .join("");
  const stockPillsHtml = `${renderStockPills(tokenStock, "Lệnh ")}${callerStock ? ` ${renderStockPills(callerStock, "Gọi hộ · ")}` : ""}`;

  const helperCandidates = data.helper_candidates || [];
  const helperOpts = [
    `<option value="" ${!gm.caller_account_key ? "selected" : ""}>-- Chọn tài khoản gọi hộ cùng máy chủ --</option>`,
    ...helperCandidates.map((c) => {
      const st = c.logged_in ? "🟢 Đã đăng nhập" : c.session_expired ? "🔴 Hết phiên" : "⚪ Chưa đăng nhập";
      return `<option value="${esc(c.key)}" ${c.key === gm.caller_account_key ? "selected" : ""}>${esc(c.key)} (${st})</option>`;
    }),
  ].join("");

  const scanRes = state.goiManScanResult || null;
  const scanSites = scanRes?.sites || [];
  const scanCounts = scanRes?.map_counts || null;
  const scanCountsHtml = scanCounts
    ? Object.entries(scanCounts)
        .map(([tid, cnt]) => `<span class="pill ${cnt > 0 ? "ok" : ""}">${formatManTargetName(tid, tid, 0)}: ${fmtNum(cnt)} bãi</span>`)
        .join(" ")
    : "";
  const scanRowsHtml = scanSites.length
    ? scanSites
        .map((s) => {
          const nameTxt = s.kind === "festival"
            ? `Hội · ${esc(s.title)}`
            : formatManTargetName(s.camp, s.title, s.level);
          const marchTxt = s.march_seconds != null ? formatDurationShort(s.march_seconds) : "—";
          return `<tr>
            <td>${nameTxt}</td>
            <td class="center">(${s.x}, ${s.y})</td>
            <td class="num">${s.distance} ô</td>
            <td class="num">${marchTxt}</td>
            <td class="center">${s.fighting ? "⚔️ Đang đánh" : "🟢 Trống"}</td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="5" class="hint" style="text-align:center;">Bấm "Quét thử" để xem mục tiêu sẵn có trong bán kính gần &amp; thống kê toàn bản đồ.</td></tr>`;

  root.innerHTML = `
    <div class="grid-binhman">
      <div class="card bm-base-panel">
        <div class="card-title">
          <span>🗺️ Danh sách Căn cứ</span>
        </div>
        <div id="gm-base-table-wrap" class="table-wrap" style="max-height:calc(100vh - 210px);">
          <table class="bm-base-table">
            <thead><tr><th class="center bm-col-tight">Bật</th><th>Căn cứ</th><th class="center bm-col-tight">R<sub>gần</sub></th><th>Mục tiêu</th><th class="center bm-col-tight">Đội</th></tr></thead>
            <tbody>${baseRowsHtml}</tbody>
          </table>
        </div>
      </div>

      <div class="bm-main-panel">
        <div class="card">
          <div class="card-title">
            <span>📣 Cấu hình Gọi Man</span>
            <div class="form-row" style="margin:0;">
              <button id="btn-gm-sync" type="button" class="btn-primary btn-sm">🔄 Đồng bộ Căn cứ</button>
              <button id="btn-gm-scan" type="button" class="btn-sm">🔍 Quét thử</button>
              <button id="btn-tgl-gm" type="button" class="btn-success btn-sm">▶️ Bắt đầu Gọi Man</button>
            </div>
          </div>
          <div class="form-row" style="margin-bottom:4px;">
            <label><input id="gm-auto-claim" type="checkbox" ${gm.auto_claim_emblems ? "checked" : ""}> Tự đổi Phù hiệu khi đủ mốc</label>
            <label>Chu kỳ <input id="gm-interval" class="num-sm" type="number" min="2" max="600" value="${gm.interval_seconds ?? 10}">s</label>
            <span class="bm-status-row">${stockPillsHtml}</span>
          </div>
          <div class="form-row" style="margin-bottom:2px;">
            <label><input id="gm-caller-enabled" type="checkbox" ${gm.caller_enabled ? "checked" : ""}> Dùng Tài khoản Gọi hộ</label>
            <select id="gm-caller-key" ${gm.caller_enabled ? "" : "disabled"}>${helperOpts}</select>
            ${data.caller_status ? `<small class="hint" style="margin:0;">${esc(data.caller_status)}</small>` : `<small class="hint" style="margin:0;">Dừng cứng khi hết lệnh / hết phiên (không fallback).</small>`}
          </div>
          ${baseCfgHtml}
        </div>

        <div class="card">
          <div class="card-title">
            <span>🛡️ Đội quân xuất kích &amp; Biên chế Quân đội${isOutpost ? ` <small class="hint" style="margin:0;font-weight:400;">(cùng 1 Thành quản quân)</small>` : ""}</span>
            <div class="form-row" style="margin:0;">
              <button id="btn-gm-load-armies" type="button" class="btn-primary btn-sm" ${!ownerCityId ? "disabled" : ""}>🔄 Tải quân</button>
              <button id="btn-gm-new-army" type="button" class="btn-sm" ${!gmMil ? "disabled" : ""}>➕ Lập đội mới</button>
              <button id="btn-gm-recruit" type="button" class="btn-sm" ${!gmMil ? "disabled" : ""}>🪖 Chiêu binh</button>
            </div>
          </div>
          <div class="mil-summary-bar">
            <span>Giới hạn đội: <strong>${mergedArmies.length}/${gmMil?.army_limit || "?"}</strong></span>
            <span>Dự bị: <strong>${esc(reserveText)}</strong></span>
            ${gmMil ? `<span>Dân rảnh: <strong>${fmtNum(gmMil.available_pop || 0)}</strong> · Vàng: <strong>${fmtNum(Math.floor(gmMil.gold || 0))}</strong></span>` : `<span class="hint" style="margin:0;">Bấm "Tải quân" để xem kho dự bị và thao tác biên chế.</span>`}
          </div>
          <div id="gm-army-table-wrap" class="table-wrap" style="max-height:310px;">
            <table class="bm-army-table">
              <thead>
                <tr>
                  <th class="center army-order-cell">#</th>
                  <th class="center">Chọn</th>
                  <th>Võ tướng / Mưu sĩ</th>
                  <th class="num">Quân / Sức chứa</th>
                  <th>Định mức Biên chế</th>
                  <th>Quân giới</th>
                  <th class="center">Sĩ khí</th>
                  <th>Trạng thái</th>
                  <th class="center">Thao tác</th>
                </tr>
              </thead>
              <tbody>${armyRowsHtml}</tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <div class="card-title">
            <span>📍 Mục tiêu sẵn có trong bán kính gần &amp; Nguồn toàn bản đồ</span>
            <span class="bm-status-row">${scanCountsHtml}</span>
          </div>
          <div class="table-wrap" style="max-height:240px;">
            <table>
              <thead><tr><th>Mục tiêu</th><th class="center">Tọa độ</th><th class="num">Khoảng cách</th><th class="num">Hành quân</th><th class="center">Trạng thái</th></tr></thead>
              <tbody>${scanRowsHtml}</tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <div class="card-title">
            <span>📜 Nhật ký Gọi Man</span>
            <button id="btn-clr-gm" type="button" class="btn-sm">🗑️ Xóa</button>
          </div>
          <pre id="log-goiman" class="log-box">Đang tải nhật ký...</pre>
        </div>
      </div>
    </div>`;

  const baseWrap = root.querySelector("#gm-base-table-wrap");
  if (baseWrap && prevBaseScroll !== undefined) baseWrap.scrollTop = prevBaseScroll;
  const gmArmyWrap = root.querySelector("#gm-army-table-wrap");
  if (gmArmyWrap && prevArmyScroll !== undefined) gmArmyWrap.scrollTop = prevArmyScroll;

  if (!state.goiManData && !state._gmLoading) {
    state._gmLoading = true;
    refreshGoiManData(root).finally(() => {
      state._gmLoading = false;
    });
  }

  const flushGmIfPending = async () => {
    bindGlobal({ save: false, isBlur: true });
    if (getSelBase()) bindSel({ save: false, isBlur: true });
    if (state.saveTimer || state.profileSaveInFlight || state.profileSaveQueued) {
      await saveProfileNow({ silent: true });
    }
  };

  const updateBaseRowSummary = (bid, cfg) => {
    if (!bid || !cfg) return;
    const tr = Array.from(root.querySelectorAll("[data-gm-select]")).find(
      (el) => el.dataset.gmSelect === bid,
    );
    if (!tr) return;
    const rCell = tr.querySelector('[data-gm-cell="near_radius"]');
    if (rCell) rCell.textContent = String(cfg.near_radius ?? 6);
    const tCell = tr.querySelector('[data-gm-cell="types"]');
    if (tCell) tCell.innerHTML = `<small>${esc(formatTypesSummary(cfg))}</small>`;
    const aCell = tr.querySelector('[data-gm-cell="armies"]');
    if (aCell) aCell.textContent = `${(cfg.army_ids || []).length} đội`;
  };

  const updateArmyTargetCells = () => {
    mergedArmies.forEach((a) => {
      const td = root.querySelector(`[data-gm-target="${CSS.escape ? CSS.escape(a.id) : a.id}"]`);
      if (td) td.textContent = formatGmTargetCell(a);
    });
  };

  const parseNumField = (id, currentVal, fallback, isBlur) => {
    const raw = $(id)?.value?.trim();
    if (raw === "" || raw === undefined) {
      return isBlur ? fallback : (Number.isFinite(Number(currentVal)) ? Number(currentVal) : fallback);
    }
    const n = Number(raw);
    return Number.isFinite(n) ? n : (isBlur ? fallback : currentVal);
  };

  const bindGlobal = ({ save = true, isBlur = true } = {}) => {
    const liveGm = getGm();
    if (!liveGm) return;
    if ($("gm-auto-claim")) liveGm.auto_claim_emblems = $("gm-auto-claim").checked;
    if ($("gm-caller-enabled")) liveGm.caller_enabled = $("gm-caller-enabled").checked;
    if ($("gm-caller-key")) liveGm.caller_account_key = $("gm-caller-key").value;
    if ($("gm-interval")) {
      const nextInt = parseNumField("gm-interval", liveGm.interval_seconds ?? 10, 10, isBlur);
      liveGm.interval_seconds = isBlur ? Math.max(2, Math.min(600, nextInt)) : Math.max(1, Math.min(600, nextInt));
    }
    if (save) scheduleProfileSave();
  };

  const bindSel = ({ save = true, isBlur = true } = {}) => {
    const liveCfg = getSelBase();
    if (!liveCfg) return;
    const nextNear = parseNumField("gm-near-radius", liveCfg.near_radius ?? defaultNearR, defaultNearR, isBlur);
    liveCfg.near_radius = isBlur ? Math.max(minNearR, Math.min(maxNearR, nextNear)) : nextNear;
    const nextMaxRuns = parseNumField("gm-max-runs", liveCfg.max_runs ?? 0, 0, isBlur);
    liveCfg.max_runs = Math.max(0, nextMaxRuns);
    liveCfg.skip_wounded = $("gm-skip-wounded").checked;
    const nextMinMorale = parseNumField("gm-min-morale", liveCfg.min_morale ?? 20, 20, isBlur);
    liveCfg.min_morale = isBlur ? Math.max(20, Math.min(100, nextMinMorale)) : nextMinMorale;
    liveCfg.auto_train_morale = $("gm-auto-train").checked;
    liveCfg.train_morale_goal = Number($("gm-train-goal").value || 60);
    liveCfg.auto_balance = $("gm-auto-balance").checked;
    liveCfg.auto_refill = $("gm-auto-refill").checked;
    liveCfg.refill_mode = $("gm-refill-mode").value;
    const curSh = liveCfg.shared_targets || {};
    liveCfg.shared_targets = {
      infantry: Math.max(0, parseNumField("gm-sh-inf", curSh.infantry ?? 0, 0, isBlur)),
      cavalry: Math.max(0, parseNumField("gm-sh-cav", curSh.cavalry ?? 0, 0, isBlur)),
      archery: Math.max(0, parseNumField("gm-sh-arc", curSh.archery ?? 0, 0, isBlur)),
    };
    liveCfg.allow_partial_refill = $("gm-partial-refill").checked;
    liveCfg.auto_recruit = $("gm-auto-recruit").checked;
    liveCfg.recruit_reserve_pop = Math.max(0, parseNumField("gm-res-pop", liveCfg.recruit_reserve_pop ?? 0, 0, isBlur));
    liveCfg.recruit_reserve_gold = Math.max(0, parseNumField("gm-res-gold", liveCfg.recruit_reserve_gold ?? 0, 0, isBlur));
    if ($("gm-from-city")) liveCfg.from_city_id = $("gm-from-city").value;
    if ($("gm-army-thr")) {
      const nextThr = parseNumField("gm-army-thr", liveCfg.army_threshold ?? 30, 30, isBlur);
      liveCfg.army_threshold = isBlur ? Math.max(0, Math.min(95, nextThr)) : nextThr;
    }
    liveCfg.man_types = Array.from(root.querySelectorAll("[data-gm-tribe]:checked")).map((el) => el.dataset.gmTribe);
    const gmArmyChks = root.querySelectorAll("[data-gm-army]");
    if (gmArmyChks.length > 0) {
      liveCfg.army_ids = filterOrderByPresentArmies(
        liveCfg.army_ids,
        Array.from(gmArmyChks).map((el) => el.dataset.gmArmy),
      );
    }
    updateBaseRowSummary(selId, liveCfg);
    updateArmyTargetCells();
    if (save) scheduleProfileSave();
  };

  if (state.saveTimer || state.profileSaveInFlight || state.profileSaveQueued) {
    setManSaveStatus("saving");
  }

  $("btn-tgl-gm").onclick = () => {
    bindGlobal({ save: false, isBlur: true });
    if (getSelBase()) bindSel({ save: false, isBlur: true });
    toggleTask("goiman");
  };
  if ($("btn-gm-save")) {
    $("btn-gm-save").onclick = async () => {
      bindGlobal({ save: false, isBlur: true });
      if (getSelBase()) bindSel({ save: false, isBlur: true });
      try {
        await saveProfileNow({ silent: false });
      } catch (err) {
        showToast(`Lỗi lưu cấu hình: ${err.message}`, "error");
      }
    };
  }
  if ($("btn-gm-go-battle-tab")) {
    $("btn-gm-go-battle-tab").onclick = () => {
      state.activeTab = "battle";
      renderActiveTab();
    };
  }
  $("btn-gm-sync").onclick = async () => {
    try {
      await flushGmIfPending();
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/sync/goiman`, { method: "POST" });
      state.goiManData = res;
      if (res.goi_man) state.profile.goi_man = res.goi_man;
      showToast("Đã đồng bộ danh sách Căn cứ Gọi Man.", "success");
      renderGoiManTab(root);
    } catch (err) {
      showToast(err.message, "error");
    }
  };
  $("btn-gm-scan").onclick = async () => {
    if (!selId) return showToast("Chưa chọn Căn cứ để quét.", "error");
    try {
      bindGlobal({ save: false, isBlur: true });
      if (getSelBase()) bindSel({ save: false, isBlur: true });
      await saveProfileNow({ silent: true });
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/goiman/scan`, {
        method: "POST",
        body: JSON.stringify({ base_id: selId }),
      });
      state.goiManScanResult = res;
      const msg = res.caller_error
        ? `Quét xong (${(res.sites || []).length} bãi gần). ⚠️ ${res.caller_error}`
        : `Tìm thấy ${(res.sites || []).length} mục tiêu sẵn có trong bán kính gần.`;
      showToast(msg, res.caller_error ? "error" : "success");
      renderGoiManTab(root);
    } catch (err) {
      showToast(err.message, "error");
    }
  };
  $("btn-gm-load-armies").onclick = async () => {
    if (!ownerCityId) return;
    try {
      await flushGmIfPending();
      await loadMilitaryCityState(ownerCityId, { render: false });
      await refreshGoiManData(root);
    } catch (err) {
      showToast(`Không tải được quân đội: ${err.message}`, "error");
    }
  };
  const gmMilOpts = {
    cityId: ownerCityId,
    source: "goiman",
    onAfter: () => refreshGoiManData(root),
  };
  $("btn-gm-new-army").onclick = async () => {
    await flushGmIfPending();
    openSaveArmyModal(null, gmMilOpts);
  };
  $("btn-gm-recruit").onclick = async () => {
    await flushGmIfPending();
    openRecruitModal(gmMilOpts);
  };
  root.querySelectorAll(".btn-gm-mil-edit").forEach((btn) => {
    btn.onclick = async () => {
      const a = mergedArmies.find((x) => x.id === btn.dataset.aid);
      if (a && a._hasRich) {
        await flushGmIfPending();
        openSaveArmyModal(a, gmMilOpts);
      }
    };
  });
  root.querySelectorAll(".btn-gm-mil-equip").forEach((btn) => {
    btn.onclick = async () => {
      const a = mergedArmies.find((x) => x.id === btn.dataset.aid);
      if (a && a._hasRich) {
        await flushGmIfPending();
        openEquipArmyModal(a, gmMilOpts);
      }
    };
  });
  root.querySelectorAll(".btn-gm-mil-transfer").forEach((btn) => {
    btn.onclick = async () => {
      const a = mergedArmies.find((x) => x.id === btn.dataset.aid);
      if (a && a._hasRich) {
        await flushGmIfPending();
        openTransferModal(a, gmMilOpts);
      }
    };
  });
  root.querySelectorAll(".btn-gm-mil-release").forEach((btn) => {
    btn.onclick = async () => {
      const a = mergedArmies.find((x) => x.id === btn.dataset.aid);
      if (!a || !a._hasRich) return;
      if (!confirm(`Giải thể đội quân của ${a.officerTitle || a.id}? Quân sẽ trở về kho dự bị.`)) return;
      try {
        await flushGmIfPending();
        const res = await api(`/api/accounts/${encKey(state.currentKey)}/military/release-army`, {
          method: "POST",
          body: JSON.stringify({ city_id: ownerCityId, army_id: a.id }),
        });
        applyMilitaryResponseState(res);
        showToast("Đã giải thể đội quân.", "success");
        await refreshGoiManData(root);
      } catch (err) {
        showToast(`Không giải đội được: ${err.message}`, "error");
      }
    };
  });
  $("gm-auto-claim").onchange = () => bindGlobal({ save: true, isBlur: true });
  $("gm-caller-enabled").onchange = () => {
    bindGlobal({ save: true, isBlur: true });
    renderGoiManTab(root);
  };
  $("gm-caller-key").onchange = () => bindGlobal({ save: true, isBlur: true });
  $("gm-interval").oninput = () => bindGlobal({ save: true, isBlur: false });
  $("gm-interval").onchange = () => bindGlobal({ save: true, isBlur: true });
  $("btn-clr-gm").onclick = async () => {
    await api(`/api/accounts/${encKey(state.currentKey)}/logs/clear`, {
      method: "POST",
      body: JSON.stringify({ channel: "goiman" }),
    });
    loadLogsInto("log-goiman", "goiman");
  };

  root.querySelectorAll("[data-gm-enable]").forEach((cb) => {
    cb.onchange = (e) => {
      e.stopPropagation();
      const bid = cb.dataset.gmEnable;
      const liveGm = getGm();
      if (liveGm && liveGm.bases[bid]) {
        liveGm.bases[bid].enabled = cb.checked;
        scheduleProfileSave();
      }
    };
  });
  root.querySelectorAll("[data-gm-select]").forEach((tr) => {
    tr.onclick = (e) => {
      if (e.target.tagName === "INPUT") return;
      if (getSelBase()) bindSel({ save: false, isBlur: true });
      state.selectedGoiManBaseId = tr.dataset.gmSelect;
      renderGoiManTab(root);
    };
  });

  if (selCfg) {
    [
      "gm-near-radius",
      "gm-max-runs",
      "gm-min-morale",
      "gm-sh-inf",
      "gm-sh-cav",
      "gm-sh-arc",
      "gm-res-pop",
      "gm-res-gold",
      "gm-army-thr",
    ].forEach((id) => {
      const el = $(id);
      if (el) {
        el.oninput = () => bindSel({ save: true, isBlur: false });
        el.onchange = () => bindSel({ save: true, isBlur: true });
      }
    });
    [
      "gm-skip-wounded",
      "gm-auto-train",
      "gm-train-goal",
      "gm-auto-balance",
      "gm-auto-refill",
      "gm-refill-mode",
      "gm-partial-refill",
      "gm-auto-recruit",
    ].forEach((id) => {
      const el = $(id);
      if (el) el.onchange = () => bindSel({ save: true, isBlur: true });
    });
    if ($("gm-from-city")) {
      $("gm-from-city").onchange = () => {
        const liveCfg = getSelBase();
        if (!liveCfg) return;
        liveCfg.from_city_id = $("gm-from-city").value;
        liveCfg.army_ids = [];
        scheduleProfileSave();
        renderGoiManTab(root);
      };
    }
    root.querySelectorAll("[data-gm-tribe]").forEach((cb) => {
      cb.onchange = () => bindSel({ save: true, isBlur: true });
    });
    root.querySelectorAll("[data-gm-army]").forEach((cb) => {
      cb.onchange = () => {
        const liveCfg = getSelBase();
        if (!liveCfg) return;
        liveCfg.army_ids = toggleArmyIdInOrder(liveCfg.army_ids, cb.dataset.gmArmy, cb.checked);
        bindSel({ save: true, isBlur: true });
        renderGoiManTab(root);
      };
    });
    root.querySelectorAll(".gm-army-up, .gm-army-down").forEach((btn) => {
      btn.onclick = () => {
        const liveCfg = getSelBase();
        if (!liveCfg) return;
        const delta = btn.classList.contains("gm-army-up") ? -1 : 1;
        bindSel({ save: false, isBlur: true });
        liveCfg.army_ids = moveArmyIdInOrder(liveCfg.army_ids, btn.dataset.aid, delta);
        updateBaseRowSummary(selId, liveCfg);
        scheduleProfileSave();
        renderGoiManTab(root);
      };
    });
  }

  updateRunningButtonsOnly();
  loadLogsInto("log-goiman", "goiman");
}

// ---------------------------------------------------------------------------
// TAB 2B: GIÁM SÁT CHIẾN TRƯỜNG (LÕI CHIẾN THUẬT CHUNG)
// ---------------------------------------------------------------------------
function renderBattleTab(root) {
  const bt = (state.profile.battle = state.profile.battle || {
    target_mode: "spread",
    auto_counter_formation: true,
    formation: "auto",
    tactic: "auto",
    use_advisor_plan: "",
    retreat_below: null,
    auto_capture_elite: false,
    capture_min_coin: 100,
    capture_max_hp_pct: 35,
    capture_max_attempts: 5,
    interval_seconds: 3,
  });
  const manualFormations = Object.fromEntries(
    Object.entries(state.catalogs.formations || {}).filter(([k]) => k !== "auto"),
  );

  root.innerHTML = `
    <div class="card">
      <div class="card-title">
        <span>🎯 Giám Sát Chiến Trường &amp; Chiến Thuật Chung</span>
        <div class="form-row" style="margin:0;">
          <button id="btn-bt-refresh" type="button" class="btn-primary btn-sm">🔄 Tải trận</button>
          <button id="btn-tgl-battle" type="button" class="btn-success btn-sm">▶️ Bắt đầu Giám sát</button>
        </div>
      </div>
      <div class="form-row">
        <label>Phân bổ mục tiêu <select id="bt-target-mode">${optsHtml(state.catalogs.target_modes, bt.target_mode || "spread")}</select></label>
        <label><input id="bt-counter" type="checkbox" ${bt.auto_counter_formation !== false ? "checked" : ""}> Tự chỉnh đội hình khắc chế</label>
        <label>Trận mặc định <select id="bt-formation">${optsHtml(state.catalogs.formations, bt.formation || "auto")}</select></label>
        <label>Lệnh <select id="bt-tactic">${optsHtml(state.catalogs.tactics, bt.tactic || "auto")}</select></label>
        <label>Mưu kế Mưu sĩ <select id="bt-plan">${optsHtml(state.catalogs.advisor_plans, bt.use_advisor_plan || "")}</select></label>
        <label>Rút khi &lt;= % <input id="bt-retreat" class="num-sm" type="number" min="0" max="90" value="${bt.retreat_below ?? ""}" placeholder="Tắt"></label>
        <label>Chu kỳ <input id="bt-interval" class="num-sm" type="number" min="2" max="120" value="${bt.interval_seconds ?? 3}">s</label>
      </div>
      <div class="form-row" style="padding:6px 8px;background:#0f172a;border-radius:6px;">
        <label><input id="bt-cap-auto" type="checkbox" ${bt.auto_capture_elite ? "checked" : ""}> Tự động Bắt sống Tướng Man (5 Coin/lượt)</label>
        <label>Sàn Coin <input id="bt-cap-coin" class="num-sm" type="number" min="0" value="${bt.capture_min_coin ?? 100}"></label>
        <label>Bắt khi địch &lt;= % <input id="bt-cap-hp" class="num-sm" type="number" min="1" max="100" value="${bt.capture_max_hp_pct ?? 35}"></label>
        <label>Tối đa lượt/trận <input id="bt-cap-max" class="num-sm" type="number" min="1" max="50" value="${bt.capture_max_attempts ?? 5}"></label>
      </div>
      <div class="form-row" style="margin-bottom:0;">
        <label>Trận đang xem <select id="bt-run-select" style="min-width:220px;"><option value="">Đang tải...</option></select></label>
        <span id="bt-status-lbl" class="pill">Chưa có trận</span>
        <label style="margin-left:auto;">Đổi trận thủ công
          <select id="bt-manual-fmt">${optsHtml(manualFormations, "truy")}</select>
        </label>
        <button id="btn-bt-apply-fmt" type="button" class="btn-sm">🔄 Đổi trận ngay</button>
        <button id="btn-bt-retreat" type="button" class="btn-danger btn-sm">🏳️ Rút quân</button>
      </div>
    </div>

    <div id="bt-live-area" class="grid-2">
      <div class="card">
        <div class="card-title">🛡️ Phe Ta</div>
        <div class="table-wrap"><table id="bt-allies-tbl"><thead><tr><th>Tướng</th><th class="num">Quân số</th><th class="center">Sĩ khí</th><th>Trận hình</th><th>Lệnh / Kế</th><th>Mục tiêu</th><th>Ưu thế</th></tr></thead><tbody><tr><td colspan="7" class="hint" style="text-align:center;">Không có trận đấu nào đang diễn ra.</td></tr></tbody></table></div>
      </div>
      <div class="card">
        <div class="card-title">🎯 Phe Địch</div>
        <div class="table-wrap"><table id="bt-foes-tbl"><thead><tr><th>Địch</th><th class="num">Quân số</th><th class="center">Sĩ khí</th><th>Trận hình</th><th>Trạng thái</th></tr></thead><tbody><tr><td colspan="5" class="hint" style="text-align:center;">Không có dữ liệu phe địch.</td></tr></tbody></table></div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>📜 Nhật ký Chiến trường</span>
        <button id="btn-clr-bt" type="button" class="btn-sm">🗑️ Xóa</button>
      </div>
      <pre id="log-battle" class="log-box">Đang tải nhật ký...</pre>
    </div>`;

  const getBt = () => state.profile?.battle;
  const syncBt = () => {
    const liveBt = getBt();
    if (!liveBt) return;
    const rawRet = $("bt-retreat").value.trim();
    liveBt.target_mode = $("bt-target-mode").value;
    liveBt.auto_counter_formation = $("bt-counter").checked;
    liveBt.formation = $("bt-formation").value;
    liveBt.tactic = $("bt-tactic").value;
    liveBt.use_advisor_plan = $("bt-plan").value;
    liveBt.retreat_below = rawRet === "" ? null : Math.max(0, Math.min(90, Number(rawRet)));
    liveBt.auto_capture_elite = $("bt-cap-auto").checked;
    liveBt.capture_min_coin = Math.max(0, Number($("bt-cap-coin").value || 0));
    liveBt.capture_max_hp_pct = Math.max(1, Math.min(100, Number($("bt-cap-hp").value || 35)));
    liveBt.capture_max_attempts = Math.max(1, Math.min(50, Number($("bt-cap-max").value || 5)));
    liveBt.interval_seconds = Math.max(2, Math.min(120, Number($("bt-interval").value || 3)));
    scheduleProfileSave();
    refreshBattleLive();
  };
  ["bt-target-mode", "bt-counter", "bt-formation", "bt-tactic", "bt-plan", "bt-retreat", "bt-cap-auto", "bt-cap-coin", "bt-cap-hp", "bt-cap-max", "bt-interval"].forEach(
    (id) => ($(id).onchange = syncBt),
  );
  $("bt-run-select").onchange = () => {
    state.selectedBattleRunId = $("bt-run-select").value;
    refreshBattleLive();
  };
  $("btn-tgl-battle").onclick = () => toggleTask("battle");
  $("btn-bt-refresh").onclick = () => refreshBattleLive();
  $("btn-bt-apply-fmt").onclick = async () => {
    const rid = state.selectedBattleRunId || state.battleData?.selected?.run_id;
    if (!rid) return showToast("Chưa có trận đấu nào được chọn.", "error");
    try {
      const fmt = $("bt-manual-fmt").value;
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/battles/${encodeURIComponent(rid)}/formation`, {
        method: "POST",
        body: JSON.stringify({ formation: fmt }),
      });
      showToast(`Đã đổi trận hình cho ${res.updated} đạo quân.`, "success");
      refreshBattleLive();
    } catch (err) {
      showToast(err.message, "error");
    }
  };
  $("btn-bt-retreat").onclick = async () => {
    const rid = state.selectedBattleRunId || state.battleData?.selected?.run_id;
    if (!rid) return showToast("Chưa có trận đấu nào được chọn.", "error");
    if (!confirm("Xác nhận gửi lệnh rút quân cho trận này?")) return;
    try {
      await api(`/api/accounts/${encKey(state.currentKey)}/battles/${encodeURIComponent(rid)}/retreat`, {
        method: "POST",
      });
      showToast("Đã gửi lệnh rút quân.", "success");
      refreshBattleLive();
    } catch (err) {
      showToast(err.message, "error");
    }
  };
  $("btn-clr-bt").onclick = async () => {
    await api(`/api/accounts/${encKey(state.currentKey)}/logs/clear`, {
      method: "POST",
      body: JSON.stringify({ channel: "battle" }),
    });
    loadLogsInto("log-battle", "battle");
  };

  updateRunningButtonsOnly();
  refreshBattleLive();
  loadLogsInto("log-battle", "battle");
}

async function refreshBattleLive() {
  if (!state.currentKey || state.activeTab !== "battle") return;
  try {
    const qs = state.selectedBattleRunId ? `?run_id=${encodeURIComponent(state.selectedBattleRunId)}` : "";
    const data = await api(`/api/accounts/${encKey(state.currentKey)}/battles${qs}`);
    state.battleData = data;
    const sel = $("bt-run-select");
    const statusPill = $("bt-status-lbl");
    const allyBody = $("bt-allies-tbl")?.querySelector("tbody");
    const foeBody = $("bt-foes-tbl")?.querySelector("tbody");
    if (!sel || !allyBody || !foeBody) return;

    const runs = data.runs || [];
    if (!runs.length) {
      sel.innerHTML = `<option value="">Không có trận đang chạy</option>`;
      state.selectedBattleRunId = "";
      if (statusPill) statusPill.textContent = "Chưa có trận";
      allyBody.innerHTML = `<tr><td colspan="7" class="hint" style="text-align:center;">Không có trận đấu nào đang diễn ra.</td></tr>`;
      foeBody.innerHTML = `<tr><td colspan="5" class="hint" style="text-align:center;">Không có dữ liệu phe địch.</td></tr>`;
      return;
    }

    const activeId = data.selected?.run_id || runs[0].run_id;
    state.selectedBattleRunId = activeId;
    sel.innerHTML = runs
      .map(
        (r) =>
          `<option value="${esc(r.run_id)}" ${r.run_id === activeId ? "selected" : ""}>${esc(r.camp_title)} · Ải ${r.level} (${esc(r.phase_label)})</option>`,
      )
      .join("");

    const s = data.selected;
    if (statusPill && s) {
      const rem = s.remaining_seconds !== null && s.remaining_seconds !== undefined ? ` · Còn ${s.remaining_seconds}s` : "";
      statusPill.textContent = `Hiệp ${s.round || "-"} · ${s.phase_label}${rem}`;
      statusPill.className = `pill ${s.phase === "orders" ? "warn" : "ok"}`;
    }

    allyBody.innerHTML = (s?.allies || []).length
      ? s.allies
          .map(
            (a) => `<tr>
              <td>${esc(a.title)}</td>
              <td class="num">${fmtNum(a.troops)}</td>
              <td class="center">${a.morale}</td>
              <td>${esc(a.planned_formation_label)}</td>
              <td>${esc(a.tactic_label)}</td>
              <td>${esc(a.target_title)}</td>
              <td>${esc(a.matchup_label)}</td>
            </tr>`,
          )
          .join("")
      : `<tr><td colspan="7" class="hint" style="text-align:center;">Chưa có dữ liệu phe ta (đang hành quân/khởi tạo).</td></tr>`;

    foeBody.innerHTML = (s?.foes || []).length
      ? s.foes
          .map(
            (f) => `<tr>
              <td>${esc(f.title)}</td>
              <td class="num">${fmtNum(f.troops)}</td>
              <td class="center">${f.morale}</td>
              <td>${esc(f.formation_label)}</td>
              <td>${f.status === "ready" ? "Còn sống" : esc(f.status || "—")}</td>
            </tr>`,
          )
          .join("")
      : `<tr><td colspan="5" class="hint" style="text-align:center;">Chưa có dữ liệu phe địch.</td></tr>`;
  } catch {}
}

// ---------------------------------------------------------------------------
// TAB: LÔI ĐÀI
// ---------------------------------------------------------------------------
async function refreshArenaData(cityId = "") {
  if (!state.currentKey) return;
  try {
    const cid = cityId !== undefined && cityId !== "" ? cityId : state.profile?.arena?.city_id || "";
    const qs = cid ? `?city_id=${encodeURIComponent(cid)}` : "";
    const res = await api(`/api/accounts/${encKey(state.currentKey)}/arena${qs}`);
    state.arenaData = res.arena || null;
  } catch (err) {
    showToast(`Không đọc được dữ liệu Lôi Đài: ${err.message}`, "error");
  }
}

function _arenaGearOptionsHtml(kind, slotIdx, currentVal) {
  const gears = state.catalogs.arena_gears || {};
  const mainType = state.catalogs.arena_main_gear_type?.[kind] || "";
  const opts = [`<option value="" ${!currentVal ? "selected" : ""}>Để trống</option>`];
  Object.values(gears).forEach((g) => {
    if (slotIdx === 0 && g.type !== mainType) return;
    opts.push(`<option value="${esc(g.id)}" ${currentVal === g.id ? "selected" : ""}>${esc(g.label)}</option>`);
  });
  return opts.join("");
}

function _arenaEnsureGroups(ap) {
  const kinds = Object.keys(state.catalogs.arena_troop_kinds || { infantry: "Bộ binh", archery: "Cung thủ", cavalry: "Kỵ binh", siege: "Công thành xa" });
  const map = new Map((ap.groups || []).map((g) => [g.kind, g]));
  ap.groups = kinds.map((k) => {
    const existing = map.get(k);
    if (existing) {
      if (k === "siege") existing.gear = ["gear:core:1", null, null];
      else {
        const g = Array.isArray(existing.gear) ? existing.gear.slice(0, 3) : [null, null, null];
        while (g.length < 3) g.push(null);
        existing.gear = g;
      }
      return existing;
    }
    return { kind: k, count: 0, gear: k === "siege" ? ["gear:core:1", null, null] : [null, null, null] };
  });
  return ap.groups;
}

function _arenaOfficerOptionsHtml(list, savedId, savedName, placeholder) {
  const opts = [`<option value="" ${!savedId ? "selected" : ""}>${esc(placeholder)}</option>`];
  let found = false;
  (list || []).forEach((o) => {
    const isSel = String(o.id) === String(savedId);
    if (isSel) found = true;
    const lbl = `${o.title} (Lv.${o.level}${o.quality ? `, Q${o.quality}` : ""}, HP ${o.hp})`;
    opts.push(`<option value="${esc(o.id)}" data-name="${esc(o.title)}" ${isSel ? "selected" : ""}>${esc(lbl)}</option>`);
  });
  if (savedId && !found) {
    opts.push(`<option value="${esc(savedId)}" data-name="${esc(savedName || savedId)}" selected>${esc(savedName || savedId)} (đang bận / đã chọn)</option>`);
  }
  return opts.join("");
}

function renderArenaTab(root) {
  const ap = state.profile?.arena;
  if (!ap) return;
  const maxTroops = Number(state.catalogs.arena_max_troops || 10000);
  const troopLabels = state.catalogs.arena_troop_kinds || {
    infantry: "Bộ binh",
    archery: "Cung thủ",
    cavalry: "Kỵ binh",
    siege: "Công thành xa",
  };
  const groups = _arenaEnsureGroups(ap);
  const total = groups.reduce((acc, g) => acc + Math.max(0, Number(g.count || 0)), 0);
  const totalInvalid = total <= 0 || total > maxTroops;

  const ad = state.arenaData;
  const cities = getKnownCities();
  const cityOpts = [
    `<option value="" ${!ap.city_id ? "selected" : ""}>Mặc định (Thành chính)</option>`,
    ...cities.map((c) => `<option value="${esc(c.id)}" ${ap.city_id === c.id ? "selected" : ""}>${esc(c.title)}</option>`),
  ].join("");

  let statusHtml = `<span class="hint">Bấm "Tải Lôi Đài" để cập nhật lịch đấu, trạng thái đăng ký và danh sách tướng nhàn rỗi.</span>`;
  let liveHtml = "";
  if (ad) {
    const regTxt = ad.registered
      ? `✅ Đã đăng ký (${esc(ad.mine?.commander?.title || "?")} + ${esc(ad.mine?.advisor?.title || "?")}) · Biên chế: ${ad.mine?.lineup_synced ? "✅ Đã đồng bộ" : "⚠️ Chưa khớp hồ sơ"}`
      : `⚪ Chưa đăng ký`;
    statusHtml = `
      <div style="display:flex;flex-wrap:wrap;gap:12px;align-items:center;">
        <span><b>Trạng thái:</b> ${esc(ad.phase_label)}</span>
        <span><b>Khai đấu:</b> ${esc(ad.start_label || "—")}</span>
        <span><b>Số người:</b> ${ad.count} / ${ad.max_players}</span>
        <span><b>Đóng ĐK:</b> ${esc(ad.close_label || "—")}</span>
        <span>${regTxt}</span>
      </div>`;
    if (ad.live) {
      const lv = ad.live;
      const po = lv.planned_order;
      liveHtml = `
        <div class="hint" style="margin-top:6px;padding:6px 8px;background:var(--bg-deep);border-radius:6px;border:1px solid var(--border);">
          <b>🔴 Trực tiếp:</b> ${esc(lv.status_label)} · Vòng ${lv.wave} · Hiệp ${lv.turn}/${lv.max_rounds}
          ${
            po
              ? ` | vs <b>${esc(po.foe_title)}</b> (${fmtNum(po.foe_troops)} quân, trận địch: ${esc(po.foe_formation_label)})
                 → Dự kiến: <b>${esc(po.formation_label)}</b> (${esc(po.matchup_label)}) · <b>${esc(po.action_label)}</b>`
              : ""
          }
        </div>`;
    }
  }

  const rowsHtml = groups
    .map((g) => {
      const lbl = troopLabels[g.kind] || g.kind;
      const isSiege = g.kind === "siege";
      const gearCells = isSiege
        ? `<td colspan="3"><span class="hint">Lõi Công thành xa (Lôi Đài tự cấp)</span></td>`
        : [0, 1, 2]
            .map(
              (si) =>
                `<td><select class="ar-gear" data-kind="${esc(g.kind)}" data-slot="${si}">${_arenaGearOptionsHtml(g.kind, si, g.gear[si] || "")}</select></td>`,
            )
            .join("");
      return `<tr>
        <td><b>${esc(lbl)}</b></td>
        <td>
          <div style="display:flex;gap:4px;align-items:center;">
            <input type="number" class="num-sm ar-count" data-kind="${esc(g.kind)}" min="0" max="${maxTroops}" value="${Number(g.count || 0)}" style="width:84px;">
            <button type="button" class="btn-sm ar-fill" data-kind="${esc(g.kind)}">Tối đa</button>
          </div>
        </td>
        ${gearCells}
      </tr>`;
    })
    .join("");

  root.innerHTML = `
    <div class="card">
      <div class="card-title">
        <span>🏟️ Lôi Đài</span>
        <div class="form-row" style="margin:0;">
          <button id="btn-ar-refresh" type="button" class="btn-primary btn-sm">🔄 Tải Lôi Đài</button>
          <button id="btn-ar-join" type="button" class="btn-sm">📝 Đăng ký</button>
          <button id="btn-ar-save" type="button" class="btn-sm">💾 Lưu biên chế</button>
          <button id="btn-ar-withdraw" type="button" class="btn-danger btn-sm">🚪 Rút đăng ký</button>
          <button id="btn-tgl-arena" type="button" class="btn-success btn-sm">▶️ Bắt đầu Lôi đài</button>
        </div>
      </div>
      <div>${statusHtml}${liveHtml}</div>
    </div>

    <div class="card">
      <div class="card-title"><span>👥 Tướng tham gia &amp; Lịch tự động</span></div>
      <div class="form-row">
        <label>Thành trì <select id="ar-city">${cityOpts}</select></label>
        <label><input id="ar-auto-reg" type="checkbox" ${ap.auto_register !== false ? "checked" : ""}> Tự đăng ký &amp; lưu biên chế</label>
        <label>Khung giờ <select id="ar-session">${optsHtml(state.catalogs.arena_sessions, ap.session_filter || "all")}</select></label>
        <label>Chu kỳ <input id="ar-interval" class="num-sm" type="number" min="2" max="300" value="${ap.interval_seconds ?? 15}">s</label>
      </div>
      <div class="form-row">
        <label>Võ tướng <select id="ar-warrior">${_arenaOfficerOptionsHtml(ad?.warriors, ap.warrior_id, ap.warrior_name, "-- Chọn Võ tướng --")}</select></label>
        <label>Quan văn <select id="ar-scholar">${_arenaOfficerOptionsHtml(ad?.scholars, ap.scholar_id, ap.scholar_name, "-- Chọn Quan văn --")}</select></label>
      </div>
      <div class="hint" style="margin:2px 0 0;">⚠️ Hệ thống giữ chặt đúng cặp Võ tướng &amp; Quan văn đã chọn; nếu tướng đang bận lúc mở giải sẽ ghi nhật ký và chờ thử lại.</div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>🛡️ Biên chế quân đội &amp; Quân giới</span>
        <div class="form-row" style="margin:0;">
          <span id="ar-total-badge" style="font-weight:700;color:${totalInvalid ? "#f87171" : "#4ade80"};">Tổng quân: ${fmtNum(total)} / ${fmtNum(maxTroops)}</span>
          <button id="btn-ar-clear" type="button" class="btn-sm">Xóa quân</button>
        </div>
      </div>
      <div id="ar-lineup-warn" class="hint" style="color:#f87171;margin-bottom:6px;${totalInvalid ? "" : "display:none;"}">
        ${total <= 0 ? "Biên chế cần ít nhất 1 quân." : `Vượt giới hạn ${fmtNum(total - maxTroops)} quân.`}
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Binh chủng</th><th>Quân số</th><th>Quân giới Chính</th><th>Quân giới Phụ 1</th><th>Quân giới Phụ 2</th></tr></thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <div class="card-title"><span>🎯 Chiến thuật Lôi Đài (tách riêng khỏi Thảo Phạt)</span></div>
      <div class="form-row">
        <label>Trận hình mặc định <select id="ar-fmt">${optsHtml(state.catalogs.arena_formations, ap.formation || "truy")}</select></label>
        <label>Lệnh Võ tướng <select id="ar-tactic">${optsHtml(state.catalogs.arena_tactics, ap.tactic || "assault")}</select></label>
        <label>Mưu kế mặc định (lưu server) <select id="ar-def-plan">${optsHtml(state.catalogs.arena_default_plans, ap.default_plan || "")}</select></label>
        <label>Mưu kế trong trận <select id="ar-adv-plan">${optsHtml(state.catalogs.arena_advisor_plans, ap.use_advisor_plan ?? "auto")}</select></label>
        <label><input id="ar-counter" type="checkbox" ${ap.auto_counter_formation !== false ? "checked" : ""}> Tự khắc chế trận hình đối thủ</label>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>📜 Nhật ký Lôi Đài</span>
        <button id="btn-clr-arena" type="button" class="btn-sm">🗑️ Xóa</button>
      </div>
      <pre id="log-arena" class="log-box">Đang tải nhật ký...</pre>
    </div>`;

  const getAp = () => state.profile?.arena;
  const updateTotalBadge = () => {
    const liveAp = getAp();
    if (!liveAp) return;
    const liveGroups = _arenaEnsureGroups(liveAp);
    const t = liveGroups.reduce((acc, g) => acc + Math.max(0, Number(g.count || 0)), 0);
    const bad = t <= 0 || t > maxTroops;
    const badge = $("ar-total-badge");
    const warn = $("ar-lineup-warn");
    if (badge) {
      badge.textContent = `Tổng quân: ${fmtNum(t)} / ${fmtNum(maxTroops)}`;
      badge.style.color = bad ? "#f87171" : "#4ade80";
    }
    if (warn) {
      warn.style.display = bad ? "" : "none";
      warn.textContent = t <= 0 ? "Biên chế cần ít nhất 1 quân." : `Vượt giới hạn ${fmtNum(t - maxTroops)} quân.`;
    }
  };

  const syncAp = () => {
    const liveAp = getAp();
    if (!liveAp) return;
    const liveGroups = _arenaEnsureGroups(liveAp);
    liveAp.city_id = $("ar-city").value;
    liveAp.auto_register = $("ar-auto-reg").checked;
    liveAp.session_filter = $("ar-session").value;
    liveAp.interval_seconds = Math.max(2, Math.min(300, Number($("ar-interval").value || 15)));
    const wSel = $("ar-warrior");
    liveAp.warrior_id = wSel.value;
    liveAp.warrior_name = wSel.selectedOptions[0]?.dataset?.name || (liveAp.warrior_id ? liveAp.warrior_name : "");
    const sSel = $("ar-scholar");
    liveAp.scholar_id = sSel.value;
    liveAp.scholar_name = sSel.selectedOptions[0]?.dataset?.name || (liveAp.scholar_id ? liveAp.scholar_name : "");
    liveAp.formation = $("ar-fmt").value;
    liveAp.tactic = $("ar-tactic").value;
    liveAp.default_plan = $("ar-def-plan").value;
    liveAp.use_advisor_plan = $("ar-adv-plan").value;
    liveAp.auto_counter_formation = $("ar-counter").checked;
    root.querySelectorAll(".ar-count").forEach((inp) => {
      const grp = liveGroups.find((g) => g.kind === inp.dataset.kind);
      if (grp) grp.count = Math.max(0, Math.min(maxTroops, Math.floor(Number(inp.value || 0))));
    });
    root.querySelectorAll(".ar-gear").forEach((sel) => {
      const grp = liveGroups.find((g) => g.kind === sel.dataset.kind);
      if (grp && grp.kind !== "siege") {
        grp.gear[Number(sel.dataset.slot)] = sel.value || null;
      }
    });
    updateTotalBadge();
    scheduleProfileSave();
  };

  ["ar-auto-reg", "ar-session", "ar-interval", "ar-warrior", "ar-scholar", "ar-fmt", "ar-tactic", "ar-def-plan", "ar-adv-plan", "ar-counter"].forEach(
    (id) => ($(id).onchange = syncAp),
  );
  $("ar-city").onchange = async () => {
    syncAp();
    await refreshArenaData(getAp()?.city_id || "");
    renderActiveTab();
  };
  root.querySelectorAll(".ar-count").forEach((inp) => {
    inp.oninput = syncAp;
    inp.onchange = syncAp;
  });
  root.querySelectorAll(".ar-gear").forEach((sel) => (sel.onchange = syncAp));
  root.querySelectorAll(".ar-fill").forEach((btn) => {
    btn.onclick = () => {
      const liveAp = getAp();
      if (!liveAp) return;
      const liveGroups = _arenaEnsureGroups(liveAp);
      const kind = btn.dataset.kind;
      const grp = liveGroups.find((g) => g.kind === kind);
      if (!grp) return;
      const others = liveGroups.reduce((acc, g) => acc + (g.kind === kind ? 0 : Math.max(0, Number(g.count || 0))), 0);
      grp.count = Math.max(0, maxTroops - others);
      const inp = root.querySelector(`.ar-count[data-kind="${kind}"]`);
      if (inp) inp.value = String(grp.count);
      updateTotalBadge();
      scheduleProfileSave();
    };
  });
  $("btn-ar-clear").onclick = () => {
    const liveAp = getAp();
    if (!liveAp) return;
    _arenaEnsureGroups(liveAp).forEach((g) => (g.count = 0));
    root.querySelectorAll(".ar-count").forEach((inp) => (inp.value = "0"));
    updateTotalBadge();
    scheduleProfileSave();
  };
  $("btn-ar-refresh").onclick = async () => {
    await refreshArenaData(getAp()?.city_id || "");
    renderActiveTab();
  };
  $("btn-ar-join").onclick = async () => {
    syncAp();
    const liveAp = getAp();
    if (!liveAp) return;
    try {
      await saveProfileNow({ silent: true });
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/arena/join`, {
        method: "POST",
        body: JSON.stringify({
          warrior_id: liveAp.warrior_id,
          scholar_id: liveAp.scholar_id,
          city_id: liveAp.city_id,
          auto_save_lineup: true,
        }),
      });
      state.arenaData = res.arena || null;
      showToast("Đã đăng ký Lôi Đài thành công!", "success");
      renderActiveTab();
    } catch (err) {
      showToast(`Không đăng ký được: ${err.message}`, "error");
    }
  };
  $("btn-ar-save").onclick = async () => {
    syncAp();
    const liveAp = getAp();
    if (!liveAp) return;
    try {
      await saveProfileNow({ silent: true });
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/arena/save`, {
        method: "POST",
        body: JSON.stringify({ city_id: liveAp.city_id }),
      });
      state.arenaData = res.arena || null;
      showToast("Đã lưu biên chế Lôi Đài!", "success");
      renderActiveTab();
    } catch (err) {
      showToast(`Không lưu được biên chế: ${err.message}`, "error");
    }
  };
  $("btn-ar-withdraw").onclick = async () => {
    if (!confirm("Rút đăng ký giải Lôi Đài hiện tại?")) return;
    try {
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/arena/withdraw`, {
        method: "POST",
        body: JSON.stringify({ city_id: getAp()?.city_id || "" }),
      });
      state.arenaData = res.arena || null;
      showToast("Đã rút đăng ký Lôi Đài.", "info");
      renderActiveTab();
    } catch (err) {
      showToast(`Không rút đăng ký được: ${err.message}`, "error");
    }
  };
  $("btn-tgl-arena").onclick = () => toggleTask("arena");
  $("btn-clr-arena").onclick = async () => {
    await api(`/api/accounts/${encKey(state.currentKey)}/logs/clear`, {
      method: "POST",
      body: JSON.stringify({ channel: "arena" }),
    });
    loadLogsInto("log-arena", "arena");
  };

  updateRunningButtonsOnly();
  loadLogsInto("log-arena", "arena");
  if (!state.arenaData) {
    refreshArenaData(ap.city_id).then(() => {
      if (state.activeTab === "arena" && state.arenaData) renderArenaTab(root);
    });
  }
}

// ---------------------------------------------------------------------------
// TAB 3: TỔNG QUAN & QUÂN ĐỘI
// ---------------------------------------------------------------------------
function renderOverviewTab(root) {
  const s = state.currentState;
  if (!s) {
    root.innerHTML = `<div class="card"><p class="hint">Chưa có dữ liệu trạng thái thành trì.</p><button id="btn-ov-refresh" type="button" class="btn-primary btn-sm">🔄 Làm mới trạng thái</button></div>`;
    $("btn-ov-refresh").onclick = () => refreshActiveState();
    return;
  }
  const r = s.resources || {};
  root.innerHTML = `
    <div class="card">
      <div class="card-title">
        <span>💰 Tài nguyên &amp; Dân sinh (${esc(s.city.title)} · Lv.${s.city.level})</span>
        <button id="btn-ov-refresh" type="button" class="btn-primary btn-sm">🔄 Làm mới</button>
      </div>
      <div class="stats-grid">
        <div class="stat-box"><div class="stat-label">Lương thực</div><div class="stat-value">${fmtNum(r.grain)}</div></div>
        <div class="stat-box"><div class="stat-label">Gỗ</div><div class="stat-value">${fmtNum(r.wood)}</div></div>
        <div class="stat-box"><div class="stat-label">Đá</div><div class="stat-value">${fmtNum(r.stone)}</div></div>
        <div class="stat-box"><div class="stat-label">Kim loại</div><div class="stat-value">${fmtNum(r.iron)}</div></div>
        <div class="stat-box"><div class="stat-label">Vàng</div><div class="stat-value">${fmtNum(r.gold)}</div></div>
        <div class="stat-box"><div class="stat-label">Coin</div><div class="stat-value">${fmtNum(s.coin)}</div></div>
        <div class="stat-box"><div class="stat-label">Dân nộ</div><div class="stat-value">${s.city.anger}</div></div>
        <div class="stat-box"><div class="stat-label">Dân rảnh</div><div class="stat-value">${fmtNum(s.city.available_pop)}</div></div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-title">🏰 Danh sách Thành trì</div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Tên thành</th><th class="center">Cấp</th><th class="center">Loại</th></tr></thead>
            <tbody>
              ${(s.cities || [])
                .map((c) => `<tr><td>${esc(c.title)}</td><td class="center">${c.level}</td><td class="center">${c.main ? "Thành chính" : "Thành phụ"}</td></tr>`)
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-title">⚔️ Tiến độ Chiến dịch Thảo Phạt</div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Chiến dịch</th><th class="center">Đã qua</th><th class="center">Trạng thái</th></tr></thead>
            <tbody>
              ${(s.campaigns || [])
                .map((c) => `<tr><td>${esc(c.title)}</td><td class="center">${c.cleared}</td><td class="center">${c.unlocked ? "Đã mở" : "Chưa mở"}</td></tr>`)
                .join("")}
            </tbody>
          </table>
        </div>
        ${
          (s.active_runs || []).length
            ? `<div class="hint" style="margin-top:8px;">Đang diễn ra: ${s.active_runs.map((ar) => `${esc(state.catalogs.campaigns[ar.camp] || ar.camp)} ải ${ar.level} (${esc(ar.phase)})`).join(" · ")}</div>`
            : ""
        }
      </div>
    </div>

    <div class="card">
      <div class="card-title">🛡️ Danh sách Đội quân (${(s.armies || []).length})</div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Tướng</th><th class="num">Quân số</th><th class="center">Sĩ khí</th><th>Trạng thái</th></tr></thead>
          <tbody>
            ${
              (s.armies || []).length
                ? s.armies
                    .map(
                      (a) => `<tr><td>${esc(a.officerTitle || a.id)}</td><td class="num">${fmtNum(a.units)}</td><td class="center">${a.morale}</td><td>${esc(formatArmyStatus(a))}</td></tr>`,
                    )
                    .join("")
                : `<tr><td colspan="4" class="hint" style="text-align:center;">Chưa có đội quân nào.</td></tr>`
            }
          </tbody>
        </table>
      </div>
    </div>`;
  $("btn-ov-refresh").onclick = () => refreshActiveState();
}

// ---------------------------------------------------------------------------
// TAB 4: NHẬT KÝ
// ---------------------------------------------------------------------------
function renderLogsTab(root) {
  root.innerHTML = `
    <div class="card">
      <div class="card-title">
        <span>📜 Nhật ký hoạt động</span>
        <div class="form-row" style="margin:0;">
          <select id="log-channel">${optsHtml(state.catalogs.log_channels, state.logChannel)}</select>
          <button id="btn-log-clear" type="button" class="btn-sm">🗑️ Xóa</button>
        </div>
      </div>
      <pre id="log-box-main" class="log-box">Đang tải nhật ký...</pre>
    </div>`;
  $("log-channel").onchange = () => {
    state.logChannel = $("log-channel").value;
    loadLogsInto("log-box-main", state.logChannel);
  };
  $("btn-log-clear").onclick = async () => {
    await api(`/api/accounts/${encKey(state.currentKey)}/logs/clear`, {
      method: "POST",
      body: JSON.stringify({ channel: state.logChannel }),
    });
    loadLogsInto("log-box-main", state.logChannel);
  };
  loadLogsInto("log-box-main", state.logChannel);
}

function formatLogEntry(entry) {
  const chLabel = state.catalogs.log_channels?.[entry.channel] || entry.channel;
  return `[${entry.ts}] [${chLabel}] ${entry.message}`;
}

function appendLogEntryToBox(elementId, entry) {
  const el = $(elementId);
  if (!el || !entry) return;
  const seq = Number(entry.seq || 0);
  const lastSeq = Number(el.dataset.lastSeq || 0);
  if (seq && lastSeq >= seq) return;
  if (seq) el.dataset.lastSeq = String(seq);

  const line = formatLogEntry(entry);
  const stick = el.scrollHeight - el.scrollTop - el.clientHeight < 30;
  const cur = el.textContent || "";
  if (!cur || cur === "Đang tải nhật ký..." || cur === "Chưa có nhật ký.") {
    el.textContent = line;
  } else {
    const lines = cur.split("\n");
    lines.push(line);
    if (lines.length > 500) {
      el.textContent = lines.slice(lines.length - 500).join("\n");
    } else {
      el.textContent = `${cur}\n${line}`;
    }
  }
  if (stick) el.scrollTop = el.scrollHeight;
}

function applyLogEvent(entry) {
  if (!entry) return;
  const ch = String(entry.channel || "");
  if ($("log-box-main") && (!state.logChannel || state.logChannel === ch)) {
    appendLogEntryToBox("log-box-main", entry);
  }
  if (ch === "thaophat" && $("log-thaophat")) appendLogEntryToBox("log-thaophat", entry);
  if (ch === "binhman" && $("log-binhman")) appendLogEntryToBox("log-binhman", entry);
  if (ch === "goiman" && $("log-goiman")) appendLogEntryToBox("log-goiman", entry);
  if (ch === "battle" && $("log-battle")) appendLogEntryToBox("log-battle", entry);
  if (ch === "arena" && $("log-arena")) appendLogEntryToBox("log-arena", entry);
}

function applyLogsClearedEvent(channel = "") {
  const clearBox = (id) => {
    const el = $(id);
    if (!el) return;
    el.textContent = "Chưa có nhật ký.";
    el.dataset.lastSeq = "0";
  };
  if ($("log-box-main")) {
    if (!channel || state.logChannel === channel) {
      clearBox("log-box-main");
    } else if (!state.logChannel) {
      loadLogsInto("log-box-main", "");
    }
  }
  if (!channel || channel === "thaophat") clearBox("log-thaophat");
  if (!channel || channel === "binhman") clearBox("log-binhman");
  if (!channel || channel === "goiman") clearBox("log-goiman");
  if (!channel || channel === "battle") clearBox("log-battle");
  if (!channel || channel === "arena") clearBox("log-arena");
}

function reloadVisibleLogs() {
  if (state.addingNew || !state.currentKey) return;
  if ($("log-box-main")) loadLogsInto("log-box-main", state.logChannel);
  if ($("log-thaophat")) loadLogsInto("log-thaophat", "thaophat");
  if ($("log-binhman")) loadLogsInto("log-binhman", "binhman");
  if ($("log-goiman")) loadLogsInto("log-goiman", "goiman");
  if ($("log-battle")) loadLogsInto("log-battle", "battle");
  if ($("log-arena")) loadLogsInto("log-arena", "arena");
}

async function loadLogsInto(elementId, channel = "") {
  const el = $(elementId);
  if (!el || !state.currentKey) return;
  try {
    const qs = channel ? `?channel=${encodeURIComponent(channel)}` : "";
    const { logs } = await api(`/api/accounts/${encKey(state.currentKey)}/logs${qs}`);
    const text = logs.map((l) => formatLogEntry(l)).join("\n");
    const stick = el.scrollHeight - el.scrollTop - el.clientHeight < 30;
    el.textContent = text || "Chưa có nhật ký.";
    el.dataset.lastSeq = String(logs.length ? logs[logs.length - 1].seq || 0 : 0);
    if (stick) el.scrollTop = el.scrollHeight;
  } catch {}
}

function renderActiveTab() {
  if (state.activeTab === "overview") state.activeTab = "internal";
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === state.activeTab);
  });
  const root = $("tab-content");
  if (!root || !state.profile) return;
  if (state.activeTab === "internal") renderInternalTab(root);
  else if (state.activeTab === "craft") renderCraftTab(root);
  else if (state.activeTab === "thaophat") renderThaoPhatTab(root);
  else if (state.activeTab === "binhman") renderBinhManTab(root);
  else if (state.activeTab === "goiman") renderGoiManTab(root);
  else if (state.activeTab === "battle") renderBattleTab(root);
  else if (state.activeTab === "arena") renderArenaTab(root);
  else renderLogsTab(root);
}

async function refreshActiveState() {
  if (!state.currentKey) return;
  try {
    const s = await api(`/api/accounts/${encKey(state.currentKey)}/state`);
    state.currentState = s;
    if (s.city?.id) state.stateByCity[s.city.id] = s;
    renderActiveTab();
  } catch (err) {
    showToast(`Không đọc được trạng thái: ${err.message}`, "error");
  }
}

// ---------------------------------------------------------------------------
// BROWSER LOGIN
// ---------------------------------------------------------------------------
function setBrowserLoginUI(running, msg = "") {
  $("btn-browser-login").disabled = !!running;
  $("btn-browser-cancel").hidden = !running;
  const st = $("browser-login-status");
  st.textContent = msg;
  st.hidden = !msg;
}

function stopBrowserPolling() {
  if (state.browserPollTimer) {
    clearInterval(state.browserPollTimer);
    state.browserPollTimer = null;
  }
}

async function handleBrowserJobUpdate(job) {
  if (!job || !state.browserJobId || job.job_id !== state.browserJobId) return;
  if (job.state === "running") {
    setBrowserLoginUI(true, job.message);
    return;
  }
  stopBrowserPolling();
  state.browserJobId = "";
  state.browserJobTargetKey = "";
  setBrowserLoginUI(false, job.message);
  if (job.state === "succeeded") {
    state.addingNew = false;
    state.currentKey = job.account_key || state.currentKey;
    showToast(job.message || "Đăng nhập thành công!", "success");
    await loadAccounts({ keepSelection: true });
    await selectAccount(state.currentKey);
  } else if (job.state === "failed") {
    showToast(job.error || job.message || "Đăng nhập thất bại.", "error");
  } else {
    showToast(job.message || "Đã hủy đăng nhập trình duyệt.");
  }
}

async function startBrowserLogin() {
  try {
    const user = $("gl-user").value.trim();
    const server = $("gl-server").value.trim() || "S1";
    const proxy = $("gl-proxy").value.trim();
    let res;
    if (!state.addingNew && state.currentKey && !user) {
      res = await api(`/api/accounts/${encKey(state.currentKey)}/browser-login`, {
        method: "POST",
        body: JSON.stringify({ timeout_seconds: 300 }),
      });
    } else if (!state.addingNew && state.currentKey && user === currentAccount()?.username && server.toUpperCase() === currentAccount()?.server_id) {
      res = await api(`/api/accounts/${encKey(state.currentKey)}/browser-login`, {
        method: "POST",
        body: JSON.stringify({ timeout_seconds: 300 }),
      });
    } else {
      res = await api("/api/browser-login", {
        method: "POST",
        body: JSON.stringify({ username: user, server_id: server, proxy, timeout_seconds: 300 }),
      });
    }
    state.browserJobId = res.job.job_id;
    state.browserJobTargetKey = res.job.target_key || "";
    setBrowserLoginUI(true, res.job.message || "Đang mở trình duyệt...");
    stopBrowserPolling();
    state.browserPollTimer = setInterval(async () => {
      if (state.wsConnected) return;
      if (!state.browserJobId) return stopBrowserPolling();
      try {
        const { job } = await api(`/api/browser-login/${encodeURIComponent(state.browserJobId)}`);
        await handleBrowserJobUpdate(job);
      } catch (err) {
        stopBrowserPolling();
        state.browserJobId = "";
        state.browserJobTargetKey = "";
        setBrowserLoginUI(false, err.message);
        showToast(err.message, "error");
      }
    }, 1000);
  } catch (err) {
    state.browserJobTargetKey = "";
    setBrowserLoginUI(false, err.message);
    showToast(err.message, "error");
  }
}

async function cancelBrowserLogin() {
  if (!state.browserJobId) return;
  try {
    await api(`/api/browser-login/${encodeURIComponent(state.browserJobId)}/cancel`, { method: "POST" });
    setBrowserLoginUI(true, "Đang hủy đăng nhập trình duyệt...");
  } catch (err) {
    showToast(err.message, "error");
  }
}

// ---------------------------------------------------------------------------
// BOOTSTRAP & GLOBAL EVENTS
// ---------------------------------------------------------------------------
function bindEvents() {
  $("admin-login-form").onsubmit = async (e) => {
    e.preventDefault();
    const errEl = $("admin-login-error");
    errEl.textContent = "";
    const username = $("admin-user").value.trim() || "admin";
    const password = $("admin-pass").value;
    try {
      const res = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      state.auth.authenticated = true;
      state.auth.username = res.username || username;
      await bootstrapDashboard();
    } catch (err) {
      errEl.textContent = err.message;
    }
  };
  $("btn-admin-logout").onclick = async () => {
    try {
      await fetch("/api/auth/logout", { method: "POST" });
    } catch {}
    showAdminLoginView("");
  };
  $("btn-admin-password").onclick = () => openPasswordModal();
  $("btn-pwd-modal-close").onclick = () => closePasswordModal();
  $("btn-pwd-modal-cancel").onclick = () => closePasswordModal();
  $("admin-password-form").onsubmit = async (e) => {
    e.preventDefault();
    const errEl = $("pwd-modal-error");
    errEl.textContent = "";
    const newUsername = $("pwd-username").value.trim();
    const currentPassword = $("pwd-current").value;
    const newPassword = $("pwd-new").value;
    const confirmPassword = $("pwd-confirm").value;
    if (newPassword.length < 6) {
      errEl.textContent = "Mật khẩu mới phải có ít nhất 6 ký tự.";
      return;
    }
    if (newPassword !== confirmPassword) {
      errEl.textContent = "Xác nhận mật khẩu mới không khớp.";
      return;
    }
    try {
      const res = await api("/api/auth/password", {
        method: "POST",
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
          new_username: newUsername || null,
        }),
      });
      state.auth.username = res.username || state.auth.username;
      state.auth.password_from_env = !!res.password_from_env;
      closePasswordModal();
      showToast("Đã cập nhật mật khẩu Phiên Quản Trị Web.", "success");
    } catch (err) {
      errEl.textContent = err.message;
    }
  };

  $("btn-mobile-menu").onclick = () => $("sidebar").classList.toggle("open");
  $("btn-add-account").onclick = async () => {
    if ((state.saveTimer || state.profileSaveQueued) && state.currentKey && state.profile) {
      const prevKey = state.currentKey;
      const prevProfile = state.profile;
      await saveProfileNow({ silent: true, targetKey: prevKey, profileSnapshot: prevProfile }).catch(() => {});
    }
    state.selectSeq += 1;
    state.addingNew = true;
    state.profile = null;
    state.profileRevision += 1;
    state.profileSaveQueued = false;
    state.profileSaveQueuedSilent = true;
    state.currentState = null;
    state.stateByCity = {};
    renderSidebar();
    showLoginView(null);
  };
  $("btn-refresh").onclick = async () => {
    await syncBuildings(state.selectedBldCityId, { silent: true, skipRender: true });
    await syncTechnologies({ silent: true, skipRender: true });
    await refreshActiveState();
  };
  $("btn-relogin").onclick = () => {
    const acc = currentAccount();
    if (acc) showLoginView(acc);
  };
  $("btn-renew-session").onclick = async () => {
    if (!state.currentKey) return;
    const btn = $("btn-renew-session");
    btn.disabled = true;
    try {
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/session/renew`, { method: "POST" });
      if (res.account) {
        const idx = state.accounts.findIndex((a) => a.key === res.account.key);
        if (idx >= 0) state.accounts[idx] = res.account;
      }
      renderTopbar();
      renderSidebar();
      showToast("Đã gia hạn phiên thành công!", "success");
    } catch (err) {
      showToast(`Không gia hạn được phiên: ${err.message}`, "error");
      await loadAccounts({ keepSelection: true });
    } finally {
      btn.disabled = false;
    }
  };
  const syncSessOpts = () => {
    if (!state.profile) return;
    state.profile.session = state.profile.session || {
      auto_renew: true,
      auto_resume_tasks: true,
      keepalive_interval_seconds: 300,
      renew_before_seconds: 1800,
    };
    state.profile.session.auto_renew = $("hdr-auto-renew").checked;
    state.profile.session.auto_resume_tasks = $("hdr-auto-resume").checked;
    scheduleProfileSave();
  };
  $("hdr-auto-renew").onchange = syncSessOpts;
  $("hdr-auto-resume").onchange = syncSessOpts;
  $("btn-account-logout").onclick = async () => {
    if (!state.currentKey) return;
    clearTimeout(state.saveTimer);
    state.saveTimer = null;
    state.profileSaveQueued = false;
    state.profileSaveQueuedSilent = true;
    state.selectSeq += 1;
    await api(`/api/accounts/${encKey(state.currentKey)}/logout`, { method: "POST" });
    state.profile = null;
    state.profileRevision += 1;
    state.currentState = null;
    state.stateByCity = {};
    showToast("Đã đăng xuất.");
    await loadAccounts({ keepSelection: true });
  };

  $("hdr-profile-save").onclick = () => saveProfileNow({ silent: false }).catch((e) => showToast(e.message, "error"));
  $("hdr-profile-import").onchange = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || !state.currentKey) return;
    markSelfProfileEcho();
    try {
      const parsed = JSON.parse(await file.text());
      const res = await api(`/api/accounts/${encKey(state.currentKey)}/profile`, {
        method: "PUT",
        body: JSON.stringify(parsed),
      });
      state.profile = res.profile;
      state.profile.research.plans = ensureAll21TechPlans(state.profile.research.plans);
      state.profileRevision += 1;
      syncSessionHeaderControls();
      renderActiveTab();
      showToast("Đã nạp hồ sơ JSON.", "success");
    } catch (err) {
      unmarkSelfProfileEcho();
      showToast(`Không nạp được JSON: ${err.message}`, "error");
    }
  };

  $("form-account-meta").onsubmit = async (e) => {
    e.preventDefault();
    const user = $("gl-user").value.trim();
    const server = $("gl-server").value.trim() || "S1";
    const proxy = $("gl-proxy").value.trim();
    if (!user) return showToast("Nhập tên tài khoản để lưu, hoặc bấm Mở trình duyệt đăng nhập.", "error");
    try {
      const { account } = await api("/api/accounts", {
        method: "POST",
        body: JSON.stringify({ username: user, server_id: server, proxy }),
      });
      state.addingNew = false;
      state.currentKey = account.key;
      showToast(`Đã lưu tài khoản ${account.key}.`, "success");
      await loadAccounts({ keepSelection: true });
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  $("btn-delete-account").onclick = async () => {
    if (!state.currentKey || !confirm(`Xóa tài khoản '${state.currentKey}'?`)) return;
    await api(`/api/accounts/${encKey(state.currentKey)}`, { method: "DELETE" });
    state.currentKey = "";
    showToast("Đã xóa tài khoản.");
    await loadAccounts({ keepSelection: false });
  };

  $("btn-browser-login").onclick = () => startBrowserLogin();
  $("btn-browser-cancel").onclick = () => cancelBrowserLogin();

  $("form-manual-login").onsubmit = async (e) => {
    e.preventDefault();
    try {
      let key = state.currentKey;
      if (state.addingNew || !key) {
        const user = $("gl-user").value.trim();
        const server = $("gl-server").value.trim() || "S1";
        const proxy = $("gl-proxy").value.trim();
        if (!user) return showToast("Vui lòng nhập Tên tài khoản trước khi đăng nhập thủ công.", "error");
        const { account } = await api("/api/accounts", {
          method: "POST",
          body: JSON.stringify({ username: user, server_id: server, proxy }),
        });
        key = account.key;
        state.addingNew = false;
        state.currentKey = key;
      }
      await api(`/api/accounts/${encKey(key)}/login`, {
        method: "POST",
        body: JSON.stringify({
          cookie: $("gl-cookie").value,
          connect_url: $("gl-connect").value,
        }),
      });
      showToast("Đăng nhập thành công!", "success");
      await loadAccounts({ keepSelection: true });
      await selectAccount(key);
    } catch (err) {
      showToast(err.message, "error");
    }
  };

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.onclick = () => {
      state.activeTab = btn.dataset.tab;
      renderActiveTab();
      if (
        state.activeTab === "craft" &&
        currentAccount()?.logged_in &&
        !currentAccount()?.session_expired &&
        !(state.selectedCraftCityId && state.stateByCity[state.selectedCraftCityId]?.workshops)
      ) {
        syncCraft(state.selectedCraftCityId, { silent: true });
      }
      if (
        state.activeTab === "binhman" &&
        currentAccount()?.logged_in &&
        !currentAccount()?.session_expired &&
        !state._bmLoading
      ) {
        state._bmLoading = true;
        refreshBinhManData($("tab-content")).finally(() => {
          state._bmLoading = false;
        });
      }
      if (
        state.activeTab === "goiman" &&
        currentAccount()?.logged_in &&
        !currentAccount()?.session_expired &&
        !state._gmLoading
      ) {
        state._gmLoading = true;
        refreshGoiManData($("tab-content")).finally(() => {
          state._gmLoading = false;
        });
      }
    };
  });
}

async function applyAccountsSnapshot(accounts) {
  const prevAcc = currentAccount();
  const prevLoggedIn = !!prevAcc?.logged_in;
  const inLoginView = !$("game-login-view")?.classList.contains("hidden");
  state.accounts = Array.isArray(accounts) ? accounts : [];
  if (!state.accounts.length) {
    state.currentKey = "";
    state.addingNew = true;
    renderSidebar();
    showLoginView(null);
    return;
  }
  if (!state.addingNew && (!state.currentKey || !state.accounts.some((a) => a.key === state.currentKey))) {
    state.currentKey = state.accounts[0].key;
    renderSidebar();
    await selectAccount(state.currentKey);
    return;
  }
  renderSidebar();
  const cur = currentAccount();
  if (!state.addingNew && cur) {
    if (!prevLoggedIn && cur.logged_in && inLoginView) {
      await selectAccount(state.currentKey);
      return;
    }
    if (prevLoggedIn && !cur.logged_in && !inLoginView) {
      showLoginView(cur);
      return;
    }
    updateRunningButtonsOnly();
  } else {
    renderTopbar();
  }
}

async function handleWsEvent(msg) {
  if (!msg || !msg.event) return;
  const { event, account_key, payload } = msg;

  if (event === "connected" || event === "accounts_changed") {
    const accounts = msg.accounts || payload?.accounts || [];
    await applyAccountsSnapshot(accounts);
    return;
  }

  if (event === "status_changed" && payload?.key) {
    const prev = state.accounts.find((a) => a.key === payload.key);
    const prevLoggedIn = !!prev?.logged_in;
    const idx = state.accounts.findIndex((a) => a.key === payload.key);
    if (idx >= 0) state.accounts[idx] = payload;
    else state.accounts.push(payload);
    if (account_key === state.currentKey && !state.addingNew) {
      const inLoginView = !$("game-login-view")?.classList.contains("hidden");
      if (!prevLoggedIn && payload.logged_in && inLoginView) {
        await selectAccount(state.currentKey);
        return;
      }
      if (prevLoggedIn && !payload.logged_in && !inLoginView) {
        renderSidebar();
        showLoginView(payload);
        return;
      }
      updateRunningButtonsOnly();
    } else {
      renderSidebar();
    }
    return;
  }

  if (event === "log") {
    if (account_key === state.currentKey && !state.addingNew) {
      applyLogEvent(payload);
    }
    return;
  }

  if (event === "logs_cleared") {
    if (account_key === state.currentKey && !state.addingNew) {
      applyLogsClearedEvent(payload?.channel || "");
    }
    return;
  }

  if (event === "profile_updated") {
    if (account_key === state.currentKey && !state.addingNew && payload) {
      if (state.pendingSelfProfileUpdates > 0 && Date.now() < state.pendingSelfProfileExpiresAt) {
        unmarkSelfProfileEcho();
        return;
      }
      if (state.saveTimer || state.profileSaveInFlight || state.profileSaveQueued) {
        return;
      }
      state.pendingSelfProfileUpdates = 0;
      state.pendingSelfProfileExpiresAt = 0;
      const incomingProfile =
        payload && typeof payload.profile === "object" && !payload.building && !payload.binh_man && !payload.goi_man
          ? payload.profile
          : payload;
      if (!incomingProfile || typeof incomingProfile !== "object") return;
      state.profile = incomingProfile;
      state.profile.research = state.profile.research || { plans: [] };
      state.profile.research.plans = ensureAll21TechPlans(state.profile.research.plans);
      ensureCraftProfile(state.profile);
      state.profileRevision += 1;
      syncSessionHeaderControls();
      if (!isEditingInTabContent()) {
        renderActiveTab();
      }
    }
    return;
  }

  if (event === "state_updated") {
    if (account_key === state.currentKey && !state.addingNew && payload?.state) {
      state.currentState = payload.state;
      if (payload.city_id) state.stateByCity[payload.city_id] = payload.state;
      const inSelfSyncWindow = state.pendingSelfProfileUpdates > 0 && Date.now() < state.pendingSelfProfileExpiresAt;
      if (
        !inSelfSyncWindow &&
        !isEditingInTabContent() &&
        (state.activeTab === "internal" || state.activeTab === "craft" || state.activeTab === "thaophat" || state.activeTab === "overview")
      ) {
        renderActiveTab();
      }
    }
    return;
  }

  if (event === "browser_login_updated") {
    await handleBrowserJobUpdate(payload);
  }
}

function connectWebSocket() {
  if (state.wsReconnectTimer) {
    clearTimeout(state.wsReconnectTimer);
    state.wsReconnectTimer = null;
  }
  if (state.wsPingTimer) {
    clearInterval(state.wsPingTimer);
    state.wsPingTimer = null;
  }
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  let ws;
  try {
    ws = new WebSocket(`${proto}//${location.host}/ws`);
  } catch {
    state.wsConnected = false;
    setWsPill(false);
    state.wsReconnectTimer = setTimeout(connectWebSocket, 3000);
    return;
  }
  state.ws = ws;
  ws.onopen = () => {
    state.wsConnected = true;
    setWsPill(true);
    if (state.wsHasConnectedOnce) {
      reloadVisibleLogs();
    }
    state.wsHasConnectedOnce = true;
    state.wsPingTimer = setInterval(() => {
      try {
        if (ws.readyState === WebSocket.OPEN) ws.send("ping");
      } catch {}
    }, 25000);
  };
  ws.onmessage = (ev) => {
    if (ev.data === "pong") return;
    try {
      const msg = JSON.parse(ev.data);
      handleWsEvent(msg).catch(() => {});
    } catch {}
  };
  ws.onclose = (ev) => {
    if (state.wsPingTimer) {
      clearInterval(state.wsPingTimer);
      state.wsPingTimer = null;
    }
    state.wsConnected = false;
    setWsPill(false);
    if (ev && ev.code === 4401) {
      showAdminLoginView("Phiên Quản Trị Web đã hết hạn. Vui lòng đăng nhập lại.");
      return;
    }
    if (!state.auth.auth_enabled || state.auth.authenticated) {
      state.wsReconnectTimer = setTimeout(connectWebSocket, 3000);
    }
  };
  ws.onerror = () => {
    try {
      ws.close();
    } catch {}
  };
}

async function bootstrapDashboard() {
  showAppShell();
  stopPolling();
  disconnectWebSocket();
  await loadCatalogs();
  await loadAccounts({ keepSelection: false });
  if (state.currentKey && currentAccount()?.logged_in) {
    await selectAccount(state.currentKey);
  }
  connectWebSocket();
  state.pollTimer = setInterval(async () => {
    if (state.wsConnected) {
      if (
        !state.addingNew &&
        state.activeTab === "battle" &&
        currentAccount()?.logged_in &&
        !currentAccount()?.session_expired
      ) {
        try {
          await refreshBattleLive();
        } catch {}
      }
      return;
    }
    if (!state.accounts.length && !state.currentKey) return;
    try {
      const { accounts } = await api("/api/accounts");
      state.accounts = accounts;
      if (!state.addingNew && currentAccount()?.logged_in) {
        const cur = currentAccount();
        updateRunningButtonsOnly();
        if (state.activeTab === "logs") await loadLogsInto("log-box-main", state.logChannel);
        if (state.activeTab === "thaophat") await loadLogsInto("log-thaophat", "thaophat");
        if (state.activeTab === "binhman") await loadLogsInto("log-binhman", "binhman");
        if (state.activeTab === "goiman") await loadLogsInto("log-goiman", "goiman");
        if (state.activeTab === "battle") {
          if (!cur?.session_expired) await refreshBattleLive();
          await loadLogsInto("log-battle", "battle");
        }
        if (state.activeTab === "arena") {
          await loadLogsInto("log-arena", "arena");
        }
      } else {
        renderSidebar();
      }
    } catch {}
  }, 3000);
}

(async () => {
  bindEvents();
  try {
    const authInfo = await api("/api/auth/status");
    state.auth = {
      auth_enabled: authInfo.auth_enabled !== false,
      authenticated: !!authInfo.authenticated,
      username: authInfo.username || "admin",
      password_from_env: !!authInfo.password_from_env,
    };
    if (!state.auth.auth_enabled || state.auth.authenticated) {
      await bootstrapDashboard();
    } else {
      showAdminLoginView("");
    }
  } catch (err) {
    showAdminLoginView(err.message || "Không kiểm tra được trạng thái xác thực.");
  }
})();
