const $ = (id) => document.getElementById(id);

const state = {
  catalogs: {
    buildings: {},
    technologies: {},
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
  const active = ["building", "research", "thaophat", "battle", "arena"]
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

function scheduleProfileSave() {
  if (!state.currentKey || !state.profile) return;
  state.profileRevision += 1;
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
      }
      if (!silent) showToast("Đã lưu cấu hình.", "success");
    } catch (err) {
      if (isCurrent) unmarkSelfProfileEcho();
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
          if (!runSilent) showToast("Đã lưu cấu hình.", "success");
        } catch (err) {
          unmarkSelfProfileEcho();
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
  setToggle("btn-tgl-tp", !!tasks.thaophat?.running, "Thảo phạt");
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
    state.profileRevision += 1;
    if (!state.selectedBldCityId || state.selectedBldCityId === "main") {
      state.selectedBldCityId = Object.keys(state.profile.building.cities || {}).find((k) => k !== "main") || "";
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
    state.profileRevision += 1;
    state.selectedBldCityId = Object.keys(state.profile.building.cities || {}).find((k) => k !== "main") || "";
    if (!acc.session_expired) {
      await syncBuildings(state.selectedBldCityId, { silent: true, skipRender: true, reqKey: key, reqSeq });
      if (state.selectSeq !== reqSeq || state.currentKey !== key || state.addingNew) return;
      await syncTechnologies({ silent: true, skipRender: true, reqKey: key, reqSeq });
      if (state.selectSeq !== reqSeq || state.currentKey !== key || state.addingNew) return;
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
// TAB 2: THẢO PHẠT
// ---------------------------------------------------------------------------
function renderThaoPhatTab(root) {
  const tp = state.profile?.thao_phat;
  if (!tp) return;
  const cities = getKnownCities();
  const cityOpts = [
    `<option value="" ${!tp.city_id ? "selected" : ""}>Mặc định (Thành chính)</option>`,
    ...cities.map((c) => `<option value="${esc(c.id)}" ${tp.city_id === c.id ? "selected" : ""}>${esc(c.title)}</option>`),
  ].join("");
  const campInfoMap = Object.fromEntries((state.currentState?.campaigns || []).map((c) => [c.id, c]));
  const campOpts = Object.entries(state.catalogs.campaigns || {})
    .map(([k, v]) => {
      const info = campInfoMap[k];
      const suffix = info ? ` (đã qua ${info.cleared})` : "";
      return `<option value="${esc(k)}" ${tp.camp_id === k ? "selected" : ""}>${esc(v + suffix)}</option>`;
    })
    .join("");
  const armies = state.currentState?.armies || [];
  const selectedIds = new Set((tp.army_ids || []).map(String));
  const bt = state.profile?.battle || {};
  const btModeLbl = state.catalogs.target_modes?.[bt.target_mode || "spread"] || "Phân bổ đồng đều";
  const btCounterLbl = bt.auto_counter_formation !== false ? "Tự khắc chế đội hình" : "Giữ trận mặc định";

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
      <div class="hint" style="margin:4px 0 0;">
        💡 Chiến thuật giao chiến đang dùng chung từ lõi <b>Chiến Trường</b>:
        <strong>${esc(btModeLbl)}</strong> · <strong>${esc(btCounterLbl)}</strong>.
        <button id="btn-go-battle-tab" type="button" class="btn-sm" style="margin-left:6px;">🎯 Chỉnh chiến thuật</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>🛡️ Đội quân xuất kích</span>
        <span class="hint" style="margin:0;">(Bắt buộc tick chọn các đội quân xuất kích — toàn bộ đội đã tick phải đạt Sĩ khí tối thiểu)</span>
      </div>
      <div class="table-wrap" style="max-height:240px;">
        <table>
          <thead><tr><th class="center">Chọn</th><th>Tướng</th><th class="num">Quân số</th><th class="center">Sĩ khí</th><th>Trạng thái</th></tr></thead>
          <tbody>
            ${
              armies.length
                ? armies
                    .map(
                      (a) => `<tr>
                        <td class="center"><input type="checkbox" class="tp-army-chk" value="${esc(a.id)}" ${selectedIds.has(String(a.id)) ? "checked" : ""}></td>
                        <td>${esc(a.officerTitle || a.id)}</td>
                        <td class="num">${fmtNum(a.units)}</td>
                        <td class="center">${a.morale}</td>
                        <td>${a.ready ? "Sẵn sàng" : esc(a.status || "Bận")}</td>
                      </tr>`,
                    )
                    .join("")
                : `<tr><td colspan="5" class="hint" style="text-align:center;">Bấm "Tải quân" để nạp danh sách đội quân hiện có.</td></tr>`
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

  const getTp = () => state.profile?.thao_phat;
  const syncTp = () => {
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
    liveTp.army_ids = Array.from(root.querySelectorAll(".tp-army-chk:checked")).map((c) => c.value);
    scheduleProfileSave();
  };
  ["tp-city", "tp-camp", "tp-stage-mode", "tp-stage", "tp-max-runs", "tp-min-morale", "tp-train", "tp-train-goal", "tp-interval"].forEach(
    (id) => ($(id).onchange = syncTp),
  );
  root.querySelectorAll(".tp-army-chk").forEach((c) => (c.onchange = syncTp));
  $("btn-go-battle-tab").onclick = () => {
    state.activeTab = "battle";
    renderActiveTab();
  };
  $("btn-tgl-tp").onclick = () => toggleTask("thaophat");
  $("btn-tp-refresh").onclick = () => refreshActiveState();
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
      if (res.state) {
        state.currentState = res.state;
        if (res.state.city?.id) state.stateByCity[res.state.city.id] = res.state;
      }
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
    liveBt.interval_seconds = Math.max(2, Math.min(120, Number($("bt-interval").value || 3)));
    scheduleProfileSave();
    refreshBattleLive();
  };
  ["bt-target-mode", "bt-counter", "bt-formation", "bt-tactic", "bt-plan", "bt-retreat", "bt-interval"].forEach(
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
                      (a) => `<tr><td>${esc(a.officerTitle || a.id)}</td><td class="num">${fmtNum(a.units)}</td><td class="center">${a.morale}</td><td>${a.ready ? "Sẵn sàng" : esc(a.status || "Bận")}</td></tr>`,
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
  if (!channel || channel === "battle") clearBox("log-battle");
  if (!channel || channel === "arena") clearBox("log-arena");
}

function reloadVisibleLogs() {
  if (state.addingNew || !state.currentKey) return;
  if ($("log-box-main")) loadLogsInto("log-box-main", state.logChannel);
  if ($("log-thaophat")) loadLogsInto("log-thaophat", "thaophat");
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
  else if (state.activeTab === "thaophat") renderThaoPhatTab(root);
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
      state.profile = payload;
      state.profile.research.plans = ensureAll21TechPlans(state.profile.research.plans);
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
        (state.activeTab === "internal" || state.activeTab === "thaophat" || state.activeTab === "overview")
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
