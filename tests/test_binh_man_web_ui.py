"""Regression tests for Bình Man config auto-save, stale closures, WS payload shape, and live task interval."""

from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time

from fastapi.testclient import TestClient
import pytest
import uvicorn

from dthienha.auth import SessionInfo
from dthienha.profile import BinhManBaseConfig
from dthienha.web.app import create_app


CHROME_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


def _find_chrome() -> str | None:
    for p in CHROME_CANDIDATES:
        if Path(p).is_file():
            return p
    return shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chrome")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_port(port: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.05)
    raise RuntimeError(f"Server did not start listening on port {port}")


class _FakeBinhManGW:
    def pulse_gifts(self, visit_id):
        return {"milestones": []}

    def get_state(self, city_id=None, full_sync=False):
        return {
            "world": {"clock": {"now": 1_000_000}},
            "city": {
                "id": "c1",
                "title": "Hứa Xương",
                "level": 3,
                "main": True,
                "x": 100,
                "y": 100,
                "buildings": [],
                "quarter": {"plots": []},
                "works": [],
                "queued": [],
            },
            "colonies": {
                "main": {"id": "c1", "title": "Hứa Xương", "level": 3, "main": True, "x": 100, "y": 100},
                "cities": [],
            },
            "resources": {"grain": 50000, "wood": 50000, "stone": 50000, "iron": 50000, "gold": 50000},
            "services": {
                "military": {
                    "armies": [
                        {"id": "a1", "officerTitle": "Quan Vũ", "units": 5000, "morale": 100, "status": "idle"},
                        {"id": "a2", "officerTitle": "Trương Phi", "units": 4000, "morale": 95, "status": "idle"},
                    ],
                    "jobs": [],
                    "workshops": {},
                },
                "missions": {"manCollection": []},
            },
        }

    def get_map_overview(self, *, city_id=None):
        return {
            "patrols": [[115, 100, 1]],
            "settlements": [
                {"id": "c1", "kind": "city", "title": "Hứa Xương", "x": 100, "y": 100, "owner": "me"},
            ],
        }

    def get_map_sector(self, cx, cy, *, city_id=None):
        if cx == 115 // 32 and cy == 100 // 32:
            return {
                "settlements": [
                    {
                        "id": "m1",
                        "kind": "man",
                        "camp": "uy-quoc",
                        "title": "Uy Quốc",
                        "level": 1,
                        "x": 115,
                        "y": 100,
                        "fighting": False,
                    }
                ]
            }
        return {"settlements": []}

    def get_festival(self, *, city_id=None):
        return {"phase": "inactive"}


_CHROME = _find_chrome()
_NODE = shutil.which("node")


def test_sync_binh_man_ws_profile_updated_payload_shape(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    with TestClient(app) as client:
        sess = app.state.manager.upsert_account("bmws", "S1")
        sess.logged_in = True
        sess.gateway = _FakeBinhManGW()
        with client.websocket_connect("/ws") as ws:
            first = ws.receive_json()
            assert first.get("event") == "connected"

            resp = client.post("/api/accounts/bmws%20%40%20S1/sync/binhman")
            assert resp.status_code == 200

            # Read events until we catch any profile_updated emitted by sync/binhman
            events = []
            # Wait briefly by polling with a harmless GET? TestClient WS is synchronous;
            # sync_binh_man_bases emits synchronously via hub thread-safe callback.
            # Drain the first profile_updated and check whether a duplicate malformed one follows.
            for _ in range(3):
                try:
                    msg = ws.receive_json()
                except Exception:
                    break
                if msg.get("event") == "profile_updated":
                    events.append(msg.get("payload") or {})
                    if len(events) >= 2:
                        break
                # Stop draining if we hit an unrelated ping/pong via our own check below
                if len(events) == 1:
                    break
            assert events, "Expected at least one profile_updated event"
            for payload in events:
                assert "profile" not in payload, f"Malformed nested profile_updated payload: {list(payload.keys())}"
                for required_key in ("binh_man", "research", "building"):
                    assert required_key in payload, f"Missing {required_key} in profile_updated payload: {list(payload.keys())}"
            # Also verify no second malformed profile_updated is queued immediately behind it
            client.post("/api/accounts/bmws%20%40%20S1/logs/clear", json={"channel": "binhman"})
            extra_profile_events = []
            for _ in range(5):
                msg = ws.receive_json()
                if msg.get("event") == "profile_updated":
                    extra_profile_events.append(msg.get("payload") or {})
                if msg.get("event") == "logs_cleared":
                    break
            assert extra_profile_events == [], (
                f"Expected no duplicate profile_updated event, got: {extra_profile_events}"
            )


def test_binh_man_live_runner_interval_updates_on_save(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    sess = app.state.manager.upsert_account("bmlive", "S1")
    sess.logged_in = True
    sess.gateway = _FakeBinhManGW()
    prof = sess.profile
    prof.binh_man.interval_seconds = 10.0
    prof.binh_man.bases["c1"] = BinhManBaseConfig(
        base_id="c1",
        base_kind="city",
        name="Hứa Xương",
        enabled=True,
        radius=10,
        man_types=["uy-quoc"],
        army_ids=["a1"],
    )
    sess.save_profile(prof)

    try:
        assert sess.start_task("binhman") is True
        time.sleep(0.15)
        runner = sess.engine._runners["binhman"]
        assert runner.interval == 10.0

        prof.binh_man.interval_seconds = 25.0
        prof.binh_man.bases["c1"].radius = 45
        sess.save_profile(prof)

        assert runner.interval == 25.0
        assert runner.task._current_profile().bases["c1"].radius == 45
    finally:
        sess.stop_all()


@pytest.mark.skipif(
    not _CHROME or not _NODE,
    reason="Headless Chrome and Node.js are required for browser E2E tests.",
)
def test_binh_man_web_autosave_multi_edit_and_save_button_e2e(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    mgr = app.state.manager
    sess = mgr.upsert_account("bme2e", "S1")
    sess.logged_in = True
    sess.gateway = _FakeBinhManGW()

    prof = sess.profile
    prof.binh_man.interval_seconds = 10.0
    prof.binh_man.bases["c1"] = BinhManBaseConfig(
        base_id="c1",
        base_kind="city",
        name="Hứa Xương",
        enabled=False,
        radius=10,
        man_types=[],
        army_ids=["a1"],
    )
    sess.save_profile(prof)

    port = _find_free_port()
    cdp_port = _find_free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    script_path = tmp_path / "binhman_e2e.cjs"
    script_path.write_text(
        rf"""
const {{ spawn }} = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const PORT = {port};
const CDP_PORT = {cdp_port};
const CHROME = {repr(_CHROME)};

async function sleep(ms) {{ return new Promise(r => setTimeout(r, ms)); }}
async function waitUrl(url, tries = 80) {{
  for (let i = 0; i < tries; i++) {{
    try {{ const res = await fetch(url); if (res.ok) return res; }} catch {{}}
    await sleep(100);
  }}
  throw new Error("Timeout waiting for " + url);
}}
function assert(cond, msg) {{
  if (!cond) throw new Error(msg);
}}

class CDP {{
  constructor(wsUrl) {{ this.ws = new WebSocket(wsUrl); this.id = 1; this.pending = new Map(); this.errors = []; }}
  async open() {{
    await new Promise((res, rej) => {{ this.ws.onopen = res; this.ws.onerror = rej; }});
    this.ws.onmessage = (ev) => {{
      const msg = JSON.parse(ev.data);
      if (msg.method === "Runtime.exceptionThrown") {{
        this.errors.push(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text);
      }}
      if (msg.id && this.pending.has(msg.id)) {{
        const {{ res, rej }} = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) rej(new Error(JSON.stringify(msg.error)));
        else res(msg.result);
      }}
    }};
  }}
  send(method, params = {{}}) {{
    const id = this.id++;
    return new Promise((res, rej) => {{
      this.pending.set(id, {{ res, rej }});
      this.ws.send(JSON.stringify({{ id, method, params }}));
    }});
  }}
  async eval(expr) {{
    const r = await this.send("Runtime.evaluate", {{ expression: expr, awaitPromise: true, returnByValue: true }});
    if (r.exceptionDetails) throw new Error("JS exception: " + JSON.stringify(r.exceptionDetails));
    return r.result?.value;
  }}
  close() {{ this.ws.close(); }}
}}

(async () => {{
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "dthienha_bm_cdp_"));
  const chrome = spawn(CHROME, [
    "--headless=new", "--disable-gpu", "--no-sandbox",
    "--window-size=1280,900",
    `--remote-debugging-port=${{CDP_PORT}}`,
    `--user-data-dir=${{userDataDir}}`,
    "about:blank"
  ], {{ stdio: "ignore" }});

  let cdp;
  try {{
    const targets = await (await waitUrl(`http://127.0.0.1:${{CDP_PORT}}/json/list`)).json();
    const pageTarget = targets.find(t => t.type === "page") || targets[0];
    cdp = new CDP(pageTarget.webSocketDebuggerUrl);
    await cdp.open();
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");

    await cdp.send("Page.navigate", {{ url: `http://127.0.0.1:${{PORT}}/` }});
    await sleep(1000);
    await cdp.eval(`document.querySelector('.tab-btn[data-tab="binhman"]').click()`);
    await sleep(700);

    const getSrv = async () => cdp.eval(`(async () => (await (await fetch("/api/accounts/bme2e%20%40%20S1/profile")).json()).profile)()`);
    const getRow = async () => cdp.eval(`Array.from(document.querySelectorAll('tr[data-bm-select="c1"] td')).map(td => td.textContent.trim())`);

    // 0. Explicit Save button and auto-save status indicator must exist
    const ui0 = await cdp.eval(`({{
      hasSaveBtn: !!document.getElementById("btn-bm-save"),
      hasSaveStatus: !!document.getElementById("bm-save-status"),
    }})`);
    assert(ui0.hasSaveBtn, "Expected #btn-bm-save button in Binh Man tab");
    assert(ui0.hasSaveStatus, "Expected #bm-save-status indicator in Binh Man tab");

    // 1. Edit 1: toggle enable ON -> wait 600ms -> verify persisted & status saved
    await cdp.eval(`document.querySelector('[data-bm-enable="c1"]').click()`);
    await sleep(600);
    const srv1 = await getSrv();
    assert(srv1.binh_man.bases.c1.enabled === true, "Edit 1 enable=true not saved");
    const status1 = await cdp.eval(`document.getElementById("bm-save-status").textContent.trim()`);
    assert(status1.includes("Đã tự động lưu") || status1.includes("Đã lưu"), "Expected saved status text, got: " + status1);

    // 2. Edit 2 (post-autosave stale closure check): radius=45, tribe=uy-quoc, army=a2
    await cdp.eval(`(() => {{
      const rEl = document.getElementById("bm-radius");
      rEl.value = "45";
      rEl.dispatchEvent(new Event("input", {{ bubbles: true }}));
      rEl.dispatchEvent(new Event("change", {{ bubbles: true }}));
      document.querySelector('[data-bm-tribe="uy-quoc"]').click();
      document.querySelector('[data-bm-army="a2"]').click();
    }})()`);

    const row2 = await getRow();
    assert(row2[2] === "45", "Table R column should update immediately to 45, got: " + JSON.stringify(row2));
    assert(row2[3].includes("Uy Quốc"), "Table target column should include Uy Quốc, got: " + JSON.stringify(row2));
    assert(row2[4].includes("2"), "Table army count column should show 2 đội, got: " + JSON.stringify(row2));

    // Immediately click Scan BEFORE 300ms debounce expires!
    await cdp.eval(`document.getElementById("btn-bm-scan").click()`);
    await sleep(800);
    const scanLen = await cdp.eval(`(state.binhManScanSites || []).length`);
    assert(scanLen >= 1, "Expected immediate Scan to flush save and find >= 1 camp, got " + scanLen);

    const srv2 = await getSrv();
    assert(srv2.binh_man.bases.c1.radius === 45, "Edit 2 radius=45 lost, server has " + srv2.binh_man.bases.c1.radius);
    assert(srv2.binh_man.bases.c1.man_types.includes("uy-quoc"), "Edit 2 tribe uy-quoc lost");
    assert(srv2.binh_man.bases.c1.army_ids.includes("a1") && srv2.binh_man.bases.c1.army_ids.includes("a2"),
      "Edit 2 army_ids expected a1,a2, got " + JSON.stringify(srv2.binh_man.bases.c1.army_ids));

    // 3. Edit 3: input-only (no blur/change) radius=60 + click explicit #btn-bm-save
    await cdp.eval(`(() => {{
      const rEl = document.getElementById("bm-radius");
      rEl.focus();
      rEl.value = "60";
      rEl.dispatchEvent(new Event("input", {{ bubbles: true }}));
      document.getElementById("btn-bm-save").click();
    }})()`);
    await sleep(500);
    const row3 = await getRow();
    assert(row3[2] === "60", "Table R column should update to 60, got: " + JSON.stringify(row3));
    const srv3 = await getSrv();
    assert(srv3.binh_man.bases.c1.radius === 60, "Edit 3 radius=60 not saved via #btn-bm-save, got " + srv3.binh_man.bases.c1.radius);

    // 4. Edit 4: click Sync -> verify profile not corrupted by WS & radius=60 preserved
    await cdp.eval(`document.getElementById("btn-bm-sync").click()`);
    await sleep(600);
    const afterSync = await cdp.eval(`({{
      hasBinhMan: !!state.profile?.binh_man,
      hasResearch: !!state.profile?.research,
      clientRadius: state.profile?.binh_man?.bases?.c1?.radius,
    }})`);
    assert(afterSync.hasBinhMan && afterSync.hasResearch, "state.profile corrupted after sync: " + JSON.stringify(afterSync));
    assert(afterSync.clientRadius === 60, "radius=60 lost on client after sync: " + afterSync.clientRadius);
    const srv4 = await getSrv();
    assert(srv4.binh_man.bases.c1.radius === 60, "radius=60 lost on server after sync: " + srv4.binh_man.bases.c1.radius);

    // 5. Edit 5: toggle enable OFF -> wait 600ms -> verify persisted
    await cdp.eval(`document.querySelector('[data-bm-enable="c1"]').click()`);
    await sleep(600);
    const srv5 = await getSrv();
    assert(srv5.binh_man.bases.c1.enabled === false, "Edit 5 enable=false lost, server has " + srv5.binh_man.bases.c1.enabled);

    // 6. Edit 6: editing when armies are not rendered must NOT wipe army_ids
    await cdp.eval(`(() => {{
      state.binhManData.armies_by_city.c1 = [];
      renderBinhManTab(document.getElementById("tab-content"));
      const mEl = document.getElementById("bm-min-morale");
      mEl.value = "50";
      mEl.dispatchEvent(new Event("change", {{ bubbles: true }}));
    }})()`);
    await sleep(600);
    const srv6 = await getSrv();
    assert(srv6.binh_man.bases.c1.min_morale === 50, "Edit 6 min_morale=50 not saved");
    assert(srv6.binh_man.bases.c1.army_ids.includes("a1") && srv6.binh_man.bases.c1.army_ids.includes("a2"),
      "Edit 6 wiped army_ids when armies not rendered: " + JSON.stringify(srv6.binh_man.bases.c1.army_ids));

    // 7. Reorder armies in Binh Man (a1, a2 -> move a2 up -> a2, a1; uncheck a2 -> a1; re-check a2 -> a1, a2)
    await cdp.eval(`(() => {{
      state.binhManData.armies_by_city.c1 = [
        {{ id: "a1", officerTitle: "Quan Vũ", units: 5000, morale: 100, status: "idle", ready: true }},
        {{ id: "a2", officerTitle: "Trương Phi", units: 4000, morale: 95, status: "idle", ready: true }},
      ];
      renderBinhManTab(document.getElementById("tab-content"));
      document.querySelector('.bm-army-up[data-aid="a2"]').click();
    }})()`);
    await sleep(500);
    const bmOrd1 = await cdp.eval(`Array.from(document.querySelectorAll('[data-bm-army]')).map(el => el.dataset.bmArmy)`);
    assert(JSON.stringify(bmOrd1) === JSON.stringify(["a2", "a1"]), "Expected Binh Man DOM order [a2, a1], got " + JSON.stringify(bmOrd1));
    const srv7 = await getSrv();
    assert(JSON.stringify(srv7.binh_man.bases.c1.army_ids) === JSON.stringify(["a2", "a1"]),
      "Expected Binh Man saved order [a2, a1], got " + JSON.stringify(srv7.binh_man.bases.c1.army_ids));

    // Uncheck #1 (a2) -> [a1], then re-check a2 -> appended to end [a1, a2]
    await cdp.eval(`document.querySelector('[data-bm-army="a2"]').click()`);
    await sleep(450);
    await cdp.eval(`document.querySelector('[data-bm-army="a2"]').click()`);
    await sleep(500);
    const srv7b = await getSrv();
    assert(JSON.stringify(srv7b.binh_man.bases.c1.army_ids) === JSON.stringify(["a1", "a2"]),
      "Expected re-checked a2 appended to end [a1, a2], got " + JSON.stringify(srv7b.binh_man.bases.c1.army_ids));

    // 8. Reorder armies in Thao Phat tab (check a2 then a1 -> [a2, a1]; move a1 up -> [a1, a2])
    await cdp.eval(`document.querySelector('.tab-btn[data-tab="thaophat"]').click()`);
    await sleep(600);
    await cdp.eval(`document.querySelector('.tp-army-chk[value="a2"]').click()`);
    await sleep(450);
    await cdp.eval(`document.querySelector('.tp-army-chk[value="a1"]').click()`);
    await sleep(500);
    const srv8 = await getSrv();
    assert(JSON.stringify(srv8.thao_phat.army_ids) === JSON.stringify(["a2", "a1"]),
      "Expected Thao Phat tick order [a2, a1], got " + JSON.stringify(srv8.thao_phat.army_ids));
    const tpDom1 = await cdp.eval(`Array.from(document.querySelectorAll('.tp-army-chk')).map(el => el.value)`);
    assert(JSON.stringify(tpDom1) === JSON.stringify(["a2", "a1"]),
      "Expected Thao Phat DOM order [a2, a1], got " + JSON.stringify(tpDom1));
    await cdp.eval(`document.querySelector('.tp-army-up[data-aid="a1"]').click()`);
    await sleep(500);
    const srv8b = await getSrv();
    assert(JSON.stringify(srv8b.thao_phat.army_ids) === JSON.stringify(["a1", "a2"]),
      "Expected Thao Phat reordered [a1, a2], got " + JSON.stringify(srv8b.thao_phat.army_ids));

    assert(cdp.errors.length === 0, "Unexpected JS exceptions: " + JSON.stringify(cdp.errors));
    console.log("ALL_BINH_MAN_E2E_PASSED");
  }} finally {{
    if (cdp) cdp.close();
    chrome.kill();
    try {{ fs.rmSync(userDataDir, {{ recursive: true, force: true }}); }} catch {{}}
  }}
}})();
""",
        encoding="utf-8",
    )

    try:
        _wait_port(port)
        proc = subprocess.run([_NODE, str(script_path)], capture_output=True, text=True, timeout=45, check=False)
        assert proc.returncode == 0, f"E2E failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        assert "ALL_BINH_MAN_E2E_PASSED" in proc.stdout
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_goi_man_avoid_other_radius_catalog_profile_and_friendly_logins(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    with TestClient(app) as client:
        mgr = app.state.manager
        s1 = mgr.upsert_account("mainAcc", "S1")
        s1.session_info = SessionInfo(user_id="1", login="MainLord", server_id="S1")
        s2 = mgr.upsert_account("altAcc", "S1")
        s2.last_state = {"user": {"login": "AltRenamed"}}
        s3 = mgr.upsert_account("otherSrv", "S2")
        s3.last_state = {"user": {"login": "OtherLord"}}

        friendly = mgr.list_friendly_logins("s1")
        assert friendly == frozenset({"mainacc", "mainlord", "altacc", "altrenamed"})
        assert "othersrv" not in friendly
        assert "otherlord" not in friendly

        cat = client.get("/api/catalogs")
        assert cat.status_code == 200
        cat_data = cat.json()
        assert cat_data["goi_man_default_avoid_other_radius"] == 2
        assert cat_data["goi_man_min_avoid_other_radius"] == 0
        assert cat_data["goi_man_max_avoid_other_radius"] == 20
        assert cat_data["goi_man_avoid_min_city_level"] == 3

        prof_get = client.get("/api/accounts/mainAcc%20%40%20S1/profile")
        assert prof_get.status_code == 200
        prof_body = prof_get.json()["profile"]
        assert prof_body["goi_man"]["avoid_other_city_radius"] == 2

        prof_body["goi_man"]["avoid_other_city_radius"] = 5
        put_resp = client.put("/api/accounts/mainAcc%20%40%20S1/profile", json=prof_body)
        assert put_resp.status_code == 200
        assert put_resp.json()["profile"]["goi_man"]["avoid_other_city_radius"] == 5
        assert s1.profile.goi_man.avoid_other_city_radius == 5

    app_js = (Path(__file__).resolve().parent.parent / "dthienha/web/static/app.js").read_text(encoding="utf-8")
    assert "gm-avoid-other-radius" in app_js
