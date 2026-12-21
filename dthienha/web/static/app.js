let catalogs = { buildings: {}, technologies: {}, campaigns: {}, formations: {}, tactics: {} };
let currentKey = "";
let currentProfile = null;

const $ = (sel) => document.querySelector(sel);

function toast(msg, isError = false) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.toggle("error", isError);
  el.hidden = false;
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => (el.hidden = true), 4500);
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data?.detail;
    const msg = typeof detail === "string" ? detail : detail?.message || `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

function encKey(k) {
  return encodeURIComponent(k);
}

function setBadge(el, text, kind) {
  el.textContent = text;
  el.className = `badge ${kind}`;
}

async function loadCatalogs() {
  catalogs = await api("/api/catalogs");
  const fmtSel = $("#tp-formation");
  const tacSel = $("#tp-tactic");
  fmtSel.innerHTML = Object.entries(catalogs.formations)
    .map(([k, v]) => `<option value="${k}">${v}</option>`)
    .join("");
  tacSel.innerHTML = Object.entries(catalogs.tactics)
    .map(([k, v]) => `<option value="${k}">${v}</option>`)
    .join("");
}

async function loadAccounts() {
  const { accounts } = await api("/api/accounts");
  const sel = $("#account-select");
  sel.innerHTML = accounts
    .map((a) => `<option value="${a.key}">${a.key}${a.logged_in ? " ●" : ""}</option>`)
    .join("");
  if (accounts.length === 0) {
    currentKey = "";
    setBadge($("#login-badge"), "Chưa có tài khoản", "off");
    return;
  }
  if (!currentKey || !accounts.some((a) => a.key === currentKey)) {
    currentKey = accounts[0].key;
  }
  sel.value = currentKey;
  const active = accounts.find((a) => a.key === currentKey);
  updateStatusUI(active);
  await loadProfile();
  await loadLogs();
}

function updateStatusUI(acc) {
  if (!acc) return;
  setBadge($("#login-badge"), acc.logged_in ? `Online: ${acc.user_id}` : "Chưa đăng nhập", acc.logged_in ? "ok" : "off");
  for (const tid of ["building", "research", "thaophat"]) {
    const info = acc.tasks?.[tid] || { running: false, status: "Đã dừng" };
    const el = $(`#status-${tid}`);
    if (el) setBadge(el, info.status, info.running ? "ok" : "off");
  }
}

function renderPlanRow(container, opts, item, isBuilding) {
  const row = document.createElement("div");
  row.className = "plan-row";
  const keyOpts = Object.entries(opts)
    .map(([k, v]) => `<option value="${k}" ${k === (isBuilding ? item.type : item.subject) ? "selected" : ""}>${v}</option>`)
    .join("");
  row.innerHTML = `
    <select data-field="key">${keyOpts}</select>
    ${isBuilding ? `<input data-field="copy" type="number" min="1" value="${item.copy || 1}" title="Copy">` : `<span></span>`}
    <input data-field="target_level" type="number" min="1" max="35" value="${item.target_level || 10}" title="Cấp đích">
    <label><input data-field="enabled" type="checkbox" ${item.enabled !== false ? "checked" : ""}> Bật</label>
    <button class="btn danger" type="button">×</button>
  `;
  row.querySelector("button").onclick = () => row.remove();
  container.appendChild(row);
}

async function loadProfile() {
  if (!currentKey) return;
  const { profile } = await api(`/api/accounts/${encKey(currentKey)}/profile`);
  currentProfile = profile;

  const bp = profile.building;
  $("#bld-even").checked = !!bp.even_upgrade;
  $("#bld-queue").checked = !!bp.use_queue;
  $("#bld-speedup").checked = !!bp.auto_speedup;
  $("#bld-speedup-mode").value = bp.speedup_mode || "half";
  $("#bld-civic").checked = !!bp.auto_civic_aid;
  $("#bld-anger").value = bp.civic_aid_anger_threshold ?? 20;
  $("#bld-interval").value = bp.interval_seconds ?? 20;
  const firstCity = Object.keys(bp.cities || {})[0] || "";
  $("#bld-city").value = firstCity;
  const bldBox = $("#bld-plans");
  bldBox.innerHTML = "";
  const bPlans = firstCity ? bp.cities[firstCity].plans || [] : [];
  bPlans.forEach((p) => renderPlanRow(bldBox, catalogs.buildings, p, true));

  const rp = profile.research;
  $("#res-even").checked = !!rp.even_research;
  $("#res-queue").checked = !!rp.use_queue;
  $("#res-interval").value = rp.interval_seconds ?? 25;
  $("#res-city").value = rp.city_id || "";
  const resBox = $("#res-plans");
  resBox.innerHTML = "";
  (rp.plans || []).forEach((p) => renderPlanRow(resBox, catalogs.technologies, p, false));

  const tp = profile.thao_phat;
  $("#tp-camp").value = tp.camp_id || "grass-bandits";
  $("#tp-stage-mode").value = tp.stage_mode || "auto_next";
  $("#tp-stage").value = tp.stage_level || 1;
  $("#tp-formation").value = tp.formation || "auto";
  $("#tp-tactic").value = tp.tactic || "auto";
  $("#tp-retreat").value = tp.retreat_below ?? "";
  $("#tp-max-runs").value = tp.max_runs ?? 0;
  $("#tp-train").checked = !!tp.auto_train_morale;
  $("#tp-train-goal").value = String(tp.train_morale_goal || 60);
  $("#tp-interval").value = tp.interval_seconds ?? 10;
}

async function saveProfile() {
  if (!currentKey || !currentProfile) return toast("Chưa chọn tài khoản.", true);
  const cityId = $("#bld-city").value.trim() || "main";
  const bPlans = Array.from($("#bld-plans").querySelectorAll(".plan-row")).map((row) => ({
    type: row.querySelector('[data-field="key"]').value,
    copy: Number(row.querySelector('[data-field="copy"]')?.value || 1),
    target_level: Number(row.querySelector('[data-field="target_level"]').value || 10),
    enabled: row.querySelector('[data-field="enabled"]').checked,
  }));
  currentProfile.building = {
    even_upgrade: $("#bld-even").checked,
    use_queue: $("#bld-queue").checked,
    auto_speedup: $("#bld-speedup").checked,
    speedup_mode: $("#bld-speedup-mode").value,
    speedup_min_seconds: currentProfile.building.speedup_min_seconds || 3600,
    speedup_min_coin: currentProfile.building.speedup_min_coin || 10,
    auto_build_pass: currentProfile.building.auto_build_pass || false,
    auto_civic_aid: $("#bld-civic").checked,
    civic_aid_id: currentProfile.building.civic_aid_id || "alms",
    civic_aid_anger_threshold: Number($("#bld-anger").value || 20),
    interval_seconds: Number($("#bld-interval").value || 20),
    cities: { [cityId]: { enabled: true, plans: bPlans } },
  };

  const rPlans = Array.from($("#res-plans").querySelectorAll(".plan-row")).map((row) => ({
    subject: row.querySelector('[data-field="key"]').value,
    target_level: Number(row.querySelector('[data-field="target_level"]').value || 10),
    enabled: row.querySelector('[data-field="enabled"]').checked,
  }));
  currentProfile.research = {
    city_id: $("#res-city").value.trim(),
    even_research: $("#res-even").checked,
    use_queue: $("#res-queue").checked,
    interval_seconds: Number($("#res-interval").value || 25),
    plans: rPlans,
  };

  const rawRetreat = $("#tp-retreat").value.trim();
  currentProfile.thao_phat = {
    ...currentProfile.thao_phat,
    camp_id: $("#tp-camp").value,
    stage_mode: $("#tp-stage-mode").value,
    stage_level: Number($("#tp-stage").value || 1),
    formation: $("#tp-formation").value,
    tactic: $("#tp-tactic").value,
    retreat_below: rawRetreat === "" ? null : Number(rawRetreat),
    max_runs: Number($("#tp-max-runs").value || 0),
    auto_train_morale: $("#tp-train").checked,
    train_morale_goal: Number($("#tp-train-goal").value || 60),
    interval_seconds: Number($("#tp-interval").value || 10),
  };

  await api(`/api/accounts/${encKey(currentKey)}/profile`, {
    method: "PUT",
    body: JSON.stringify(currentProfile),
  });
  toast("Đã lưu cấu hình.");
}

async function refreshState() {
  if (!currentKey) return;
  try {
    const s = await api(`/api/accounts/${encKey(currentKey)}/state`);
    if (!$("#bld-city").value.trim()) $("#bld-city").value = s.city.id;
    if (!$("#res-city").value.trim()) $("#res-city").value = s.city.id;
    const lines = [
      `Thành: ${s.city.title} (id=${s.city.id}, Lv.${s.city.level}) | Dân nộ: ${s.city.anger} | Dân rảnh: ${s.city.available_pop}`,
      `Tài nguyên: Lương ${s.resources.grain} | Gỗ ${s.resources.wood} | Đá ${s.resources.stone} | KL ${s.resources.iron} | Vàng ${s.resources.gold} | Coin ${s.coin}`,
      `Công trình đang thi công: ${s.city.works.length} | Hàng đợi: ${s.city.queued.length}`,
      `Nghiên cứu đang chạy: ${s.research_active.length} / ${s.research_slots} suất`,
      `Đội quân sẵn sàng: ${s.armies.filter((a) => a.ready).length} / ${s.armies.length}`,
      `Chiến dịch đang chạy: ${s.active_runs.length}`,
    ];
    $("#state-summary").textContent = lines.join("\n");
  } catch (err) {
    $("#state-summary").textContent = `Không đọc được trạng thái: ${err.message}`;
  }
}

async function loadLogs() {
  if (!currentKey) return;
  const ch = $("#log-channel").value;
  const qs = ch ? `?channel=${encodeURIComponent(ch)}` : "";
  const { logs } = await api(`/api/accounts/${encKey(currentKey)}/logs${qs}`);
  $("#log-box").textContent = logs.map((l) => `[${l.ts}] [${l.channel}] ${l.message}`).join("\n");
}

function bindEvents() {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`#tab-${btn.dataset.tab}`).classList.add("active");
    };
  });

  $("#account-select").onchange = async (e) => {
    currentKey = e.target.value;
    await loadProfile();
    await loadLogs();
    await refreshState();
  };

  $("#form-add-account").onsubmit = async (e) => {
    e.preventDefault();
    const fd = Object.fromEntries(new FormData(e.target));
    try {
      const { account } = await api("/api/accounts", { method: "POST", body: JSON.stringify(fd) });
      currentKey = account.key;
      toast(`Đã lưu tài khoản ${account.key}.`);
      await loadAccounts();
    } catch (err) {
      toast(err.message, true);
    }
  };

  $("#form-login").onsubmit = async (e) => {
    e.preventDefault();
    if (!currentKey) return toast("Hãy tạo tài khoản trước.", true);
    const fd = Object.fromEntries(new FormData(e.target));
    try {
      await api(`/api/accounts/${encKey(currentKey)}/login`, { method: "POST", body: JSON.stringify(fd) });
      toast("Đăng nhập thành công!");
      await loadAccounts();
      await refreshState();
    } catch (err) {
      toast(err.message, true);
    }
  };

  $("#btn-logout").onclick = async () => {
    if (!currentKey) return;
    await api(`/api/accounts/${encKey(currentKey)}/logout`, { method: "POST" });
    toast("Đã đăng xuất.");
    await loadAccounts();
  };

  $("#btn-refresh").onclick = async () => {
    await loadAccounts();
    await refreshState();
  };

  $("#btn-add-bld").onclick = () => renderPlanRow($("#bld-plans"), catalogs.buildings, { type: "homes", copy: 1, target_level: 10, enabled: true }, true);
  $("#btn-add-res").onclick = () => renderPlanRow($("#res-plans"), catalogs.technologies, { subject: "logging", target_level: 10, enabled: true }, false);
  $("#btn-save-bld").onclick = () => saveProfile().catch((e) => toast(e.message, true));
  $("#btn-save-res").onclick = () => saveProfile().catch((e) => toast(e.message, true));
  $("#btn-save-tp").onclick = () => saveProfile().catch((e) => toast(e.message, true));

  document.querySelectorAll("[data-start]").forEach((btn) => {
    btn.onclick = async () => {
      if (!currentKey) return toast("Chưa chọn tài khoản.", true);
      try {
        await saveProfile();
        const { account } = await api(`/api/accounts/${encKey(currentKey)}/tasks/start`, {
          method: "POST",
          body: JSON.stringify({ task_id: btn.dataset.start }),
        });
        updateStatusUI(account);
        toast(`Đã khởi chạy ${btn.dataset.start}.`);
      } catch (err) {
        toast(err.message, true);
      }
    };
  });

  document.querySelectorAll("[data-stop]").forEach((btn) => {
    btn.onclick = async () => {
      if (!currentKey) return;
      const { account } = await api(`/api/accounts/${encKey(currentKey)}/tasks/stop`, {
        method: "POST",
        body: JSON.stringify({ task_id: btn.dataset.stop }),
      });
      updateStatusUI(account);
      toast(`Đã dừng ${btn.dataset.stop}.`);
    };
  });

  $("#log-channel").onchange = () => loadLogs();
}

(async () => {
  bindEvents();
  await loadCatalogs();
  await loadAccounts();
  setInterval(async () => {
    if (!currentKey) return;
    try {
      const { accounts } = await api("/api/accounts");
      const acc = accounts.find((a) => a.key === currentKey);
      if (acc) updateStatusUI(acc);
      if ($("#tab-logs").classList.contains("active")) await loadLogs();
    } catch {}
  }, 3000);
})();
