"""E2E headless Chrome regression tests for the Craft tab city selection & toggling UI."""

from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time

import pytest
import uvicorn

from dthienha.profile import CraftCityConfig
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


_CHROME = _find_chrome()
_NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(
    not _CHROME or not _NODE,
    reason="Headless Chrome and Node.js are required for browser E2E tests.",
)


def test_craft_web_city_selection_and_toggling_e2e(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    mgr = app.state.manager
    sess = mgr.upsert_account("crafter", "S1")
    sess.logged_in = True

    prof = sess.profile
    prof.craft.cities["c1"] = CraftCityConfig(enabled=True, name="Hứa Xương")
    prof.craft.cities["c2"] = CraftCityConfig(enabled=True, name="Lạc Dương")
    prof.craft.cities["c3"] = CraftCityConfig(enabled=False, name="Trường An")
    sess.save_profile(prof)

    cities = [
        {"id": "c1", "title": "Hứa Xương", "level": 3, "main": True},
        {"id": "c2", "title": "Lạc Dương", "level": 3, "main": False},
        {"id": "c3", "title": "Trường An", "level": 2, "main": False},
    ]

    class _FakeCraftGW:
        def __init__(self):
            self.delays = {"c1": 0.08, "c2": 0.35, "c3": 0.08}

        def get_state(self, city_id=None, full_sync=False):
            cid = str(city_id or "c1")
            time.sleep(self.delays.get(cid, 0.08))
            meta = next((c for c in cities if c["id"] == cid), cities[0])
            return {
                "world": {"clock": {"now": 1_000_000}},
                "city": {
                    "id": meta["id"],
                    "title": meta["title"],
                    "level": meta["level"],
                    "main": meta["main"],
                    "buildings": [
                        {"type": "armory", "copy": 1, "level": 16},
                        {"type": "weapons", "copy": 1, "level": 16},
                        {"type": "stables", "copy": 1, "level": 10},
                    ],
                    "quarter": {"plots": []},
                    "works": [],
                    "queued": [],
                },
                "colonies": {"main": cities[0], "cities": cities[1:]},
                "resources": {"grain": 50000, "wood": 50000, "stone": 50000, "iron": 50000, "gold": 50000},
                "services": {
                    "technology": {"armorForge": 16},
                    "military": {
                        "jobs": [],
                        "workshops": {
                            "armory": [{"id": "gear:armor:1", "type": "armor", "tier": 1, "count": 200}],
                        },
                    },
                },
            }

    sess.gateway = _FakeCraftGW()

    port = _find_free_port()
    cdp_port = _find_free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    script_path = tmp_path / "craft_e2e.cjs"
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
  constructor(wsUrl) {{ this.ws = new WebSocket(wsUrl); this.id = 1; this.pending = new Map(); }}
  async open() {{
    await new Promise((res, rej) => {{ this.ws.onopen = res; this.ws.onerror = rej; }});
    this.ws.onmessage = (ev) => {{
      const msg = JSON.parse(ev.data);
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
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "dthienha_cdp_"));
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

    await cdp.eval(`document.querySelector('.tab-btn[data-tab="craft"]').click()`);
    await sleep(700);

    const snap = async () => cdp.eval(`(async () => {{
      const res = await (await fetch("/api/accounts/crafter%20%40%20S1/profile")).json();
      const prof = res.profile || res;
      const serverCities = {{}};
      for (const [k, v] of Object.entries(prof.craft?.cities || {{}})) serverCities[k] = v.enabled;
      const clientCities = {{}};
      for (const [k, v] of Object.entries(state.profile?.craft?.cities || {{}})) clientCities[k] = v.enabled;
      const chips = Array.from(document.querySelectorAll(".craft-city-chip")).map(el => ({{
        cid: el.dataset.cid,
        selected: el.classList.contains("selected"),
        enabled: el.classList.contains("enabled"),
        checked: !!el.querySelector(".craft-city-chk")?.checked,
      }}));
      return {{
        hasCityList: !!document.getElementById("craft-city-list"),
        selectedCraftCityId: state.selectedCraftCityId,
        activeChk: document.getElementById("craft-city-enabled")?.checked,
        summaryText: document.getElementById("craft-enabled-summary")?.textContent?.trim() || "",
        chips,
        clientCities,
        serverCities,
      }};
    }})()`);

    const s0 = await snap();
    assert(s0.hasCityList, "Expected #craft-city-list multi-city chip grid to exist");
    assert(s0.selectedCraftCityId === "c1", "Expected initial active city c1, got " + s0.selectedCraftCityId);
    assert(s0.summaryText === "Đã bật 2/3 thành", "Expected initial summary 'Đã bật 2/3 thành', got " + s0.summaryText);

    // 1. Direct 1-click toggle per city without switching viewed city
    await cdp.eval(`document.querySelector('.craft-city-chk[data-cid="c3"]').click()`);
    await sleep(600);
    const s1 = await snap();
    assert(s1.selectedCraftCityId === "c1", "Direct toggle must NOT switch active city away from c1");
    assert(s1.clientCities.c3 === true && s1.serverCities.c3 === true, "Expected c3 enabled on client and server");
    assert(s1.chips.find(c => c.cid === "c3")?.enabled === true, "Expected c3 chip to have .enabled class");
    assert(s1.summaryText === "Đã bật 3/3 thành", "Expected summary 'Đã bật 3/3 thành', got " + s1.summaryText);

    // 2. Bulk toggles: none -> syncCraft must stay all false -> all
    await cdp.eval(`document.getElementById("btn-craft-cities-none").click()`);
    await sleep(600);
    await cdp.eval(`document.getElementById("btn-craft-sync").click()`);
    await sleep(500);
    const s2a = await snap();
    assert(
      s2a.serverCities.c1 === false && s2a.serverCities.c2 === false && s2a.serverCities.c3 === false,
      "Expected all cities disabled after Bỏ hết + sync, got " + JSON.stringify(s2a.serverCities)
    );
    assert(s2a.activeChk === false && s2a.summaryText === "Đã bật 0/3 thành", "Expected 0/3 summary and activeChk=false");

    await cdp.eval(`document.getElementById("btn-craft-cities-all").click()`);
    await sleep(600);
    const s2b = await snap();
    assert(
      s2b.serverCities.c1 === true && s2b.serverCities.c2 === true && s2b.serverCities.c3 === true,
      "Expected all cities enabled after Chọn hết, got " + JSON.stringify(s2b.serverCities)
    );
    assert(s2b.activeChk === true && s2b.summaryText === "Đã bật 3/3 thành", "Expected 3/3 summary and activeChk=true");

    // 3. Out-of-order city switching: c2 (slow 350ms) then c3 (fast 80ms) must stay on c3
    await cdp.eval(`document.querySelector('.craft-city-pick[data-cid="c2"]').click()`);
    await sleep(40);
    await cdp.eval(`document.querySelector('.craft-city-pick[data-cid="c3"]').click()`);
    await sleep(900);
    const s3 = await snap();
    assert(s3.selectedCraftCityId === "c3", "Out-of-order syncCraft snapped active city to " + s3.selectedCraftCityId);
    assert(s3.chips.find(c => c.cid === "c3")?.selected === true, "Expected c3 chip selected");

    // 4. Toggle during in-flight syncCraft on active city (c3 is true -> toggle to false while sync runs)
    await cdp.eval(`document.getElementById("btn-craft-sync").click()`);
    await sleep(20);
    await cdp.eval(`document.getElementById("craft-city-enabled").click()`);
    await sleep(800);
    const s4 = await snap();
    assert(
      s4.clientCities.c3 === false && s4.serverCities.c3 === false && s4.activeChk === false,
      "Toggle during in-flight syncCraft was lost: " + JSON.stringify(s4)
    );

    // 5. Bidirectional active-city checkbox sync -> updates chip, checkbox, and summary immediately
    await cdp.eval(`document.getElementById("craft-city-enabled").click()`);
    const s5Immediate = await cdp.eval(`({{
      chipEnabled: document.querySelector('.craft-city-chip[data-cid="c3"]').classList.contains("enabled"),
      chipChecked: document.querySelector('.craft-city-chk[data-cid="c3"]').checked,
      summary: document.getElementById("craft-enabled-summary").textContent.trim(),
    }})`);
    assert(s5Immediate.chipEnabled === true && s5Immediate.chipChecked === true, "Chip must sync immediately with #craft-city-enabled");
    assert(s5Immediate.summary === "Đã bật 3/3 thành", "Summary must sync immediately, got " + s5Immediate.summary);
    await sleep(600);
    const s5 = await snap();
    assert(s5.serverCities.c3 === true, "Expected c3 persisted true after bidirectional toggle");

    console.log("ALL_CRAFT_E2E_PASSED");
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
        assert "ALL_CRAFT_E2E_PASSED" in proc.stdout
    finally:
        server.should_exit = True
        thread.join(timeout=5)
