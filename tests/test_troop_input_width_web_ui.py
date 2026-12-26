"""E2E headless Chrome regression tests ensuring troop count & reserve/coin inputs display >= 10000 cleanly."""

from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time

import pytest
import uvicorn

from dthienha.profile import BinhManBaseConfig, GoiManBaseConfig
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


class _FakeGW:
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
            "resources": {"grain": 500000, "wood": 500000, "stone": 500000, "iron": 500000, "gold": 500000},
            "services": {
                "military": {
                    "armies": [
                        {"id": "a1", "officerTitle": "Quan Vũ", "units": 25000, "morale": 100, "status": "idle"},
                        {"id": "a2", "officerTitle": "Trương Phi", "units": 15000, "morale": 95, "status": "idle"},
                    ],
                    "jobs": [],
                    "workshops": {},
                },
                "missions": {"manCollection": []},
                "campaigns": {"list": [{"id": "camp1", "title": "Sơn Tặc"}]},
                "arena": {
                    "status": "open",
                    "lineup": {"groups": [{"kind": "infantry", "count": 10000, "gear": [None, None, None]}]},
                },
            },
        }

    def get_map_overview(self, *, city_id=None):
        return {
            "patrols": [],
            "settlements": [
                {"id": "c1", "kind": "city", "title": "Hứa Xương", "x": 100, "y": 100, "owner": "me"},
            ],
        }

    def get_festival(self, *, city_id=None):
        return {"phase": "inactive"}

    def get_arena(self, history=None, *, city_id=None):
        return {
            "status": "open",
            "maxTroops": 10000,
            "groups": [{"kind": "infantry", "count": 10000, "gear": [None, None, None]}],
        }


_CHROME = _find_chrome()
_NODE = shutil.which("node")


@pytest.mark.skipif(
    not _CHROME or not _NODE,
    reason="Headless Chrome and Node.js are required for browser E2E tests.",
)
def test_troop_and_reserve_inputs_fit_large_numbers_e2e(tmp_path):
    app = create_app(base_dir=tmp_path, allow_no_auth=True)
    mgr = app.state.manager
    sess = mgr.upsert_account("troopwidth", "S1")
    sess.logged_in = True
    sess.gateway = _FakeGW()

    prof = sess.profile
    prof.binh_man.bases["c1"] = BinhManBaseConfig(
        base_id="c1",
        base_kind="city",
        name="Hứa Xương",
        enabled=True,
        radius=10,
        man_types=["uy-quoc"],
        army_ids=["a1"],
    )
    prof.goi_man.bases["c1"] = GoiManBaseConfig(
        base_id="c1",
        base_kind="city",
        name="Hứa Xương",
        enabled=True,
        man_types=["uy-quoc"],
        army_ids=["a1"],
    )
    sess.save_profile(prof)

    port = _find_free_port()
    cdp_port = _find_free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    script_path = tmp_path / "troop_width_e2e.cjs"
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
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "dthienha_tw_cdp_"));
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
    await cdp.send("DOM.enable");

    await cdp.send("Page.navigate", {{ url: `http://127.0.0.1:${{PORT}}/` }});
    await sleep(1000);

    const assertFitsValue = async (selector, testValue) => {{
      const valStr = String(testValue);
      const metrics = await cdp.eval(`(() => {{
        const el = document.querySelector(${{JSON.stringify(selector)}});
        if (!el) return {{ missing: true }};
        el.focus();
        el.value = ${{JSON.stringify(valStr)}};
        const cs = getComputedStyle(el);
        const canvas = document.createElement("canvas");
        const ctx = canvas.getContext("2d");
        ctx.font = cs.font || (cs.fontSize + " " + cs.fontFamily);
        return {{
          missing: false,
          textW: Math.round(ctx.measureText(${{JSON.stringify(valStr)}}).width * 10) / 10,
          clientW: el.clientWidth,
          cssW: cs.width,
        }};
      }})()`);
      assert(!metrics.missing, `Element not found: ${{selector}}`);

      const doc = await cdp.send("DOM.getDocument", {{ depth: -1, pierce: true }});
      const q = await cdp.send("DOM.querySelector", {{ nodeId: doc.root.nodeId, selector }});
      assert(q && q.nodeId, `DOM.querySelector failed for ${{selector}}`);
      const desc = await cdp.send("DOM.describeNode", {{ nodeId: q.nodeId, depth: -1, pierce: true }});

      const walk = (n, out = []) => {{
        if (!n) return out;
        if (n.attributes) {{
          for (let i = 0; i < n.attributes.length; i += 2) {{
            if (n.attributes[i] === "id" && n.attributes[i + 1] === "editing-view-port") {{
              out.push(n.backendNodeId);
            }}
          }}
        }}
        for (const sr of (n.shadowRoots || [])) walk(sr, out);
        for (const c of (n.children || [])) walk(c, out);
        return out;
      }};
      const evpNodes = walk(desc.node);
      assert(evpNodes.length > 0, `Shadow #editing-view-port not found for ${{selector}}`);
      const bm = await cdp.send("DOM.getBoxModel", {{ backendNodeId: evpNodes[0] }});
      const editPortW = Math.round((bm.model.content[2] - bm.model.content[0]) * 10) / 10;
      assert(
        editPortW >= metrics.textW + 4,
        `${{selector}} clips "${{valStr}}": editPortW=${{editPortW}}px < textW=${{metrics.textW}}px + 4px (cssW=${{metrics.cssW}})`,
      );
    }};

    const switchTab = async (tab) => {{
      await cdp.eval(`document.querySelector('.tab-btn[data-tab="${{tab}}"]').click()`);
      await sleep(600);
    }};

    // Tab Thao Phat
    await switchTab("thaophat");
    for (const sel of [
      "#tp-shared-infantry",
      "#tp-shared-cavalry",
      "#tp-shared-archery",
      "#tp-rsv-pop",
      "#tp-rsv-gold",
    ]) {{
      await assertFitsValue(sel, "10000");
      await assertFitsValue(sel, "999999");
    }}
    const stageWidth = await cdp.eval(`document.getElementById("tp-stage")?.clientWidth || 0`);
    assert(stageWidth > 0 && stageWidth <= 70, `Expected #tp-stage to stay compact (<= 70px), got ${{stageWidth}}px`);

    // Tab Binh Man
    await switchTab("binhman");
    for (const sel of [
      "#bm-sh-inf",
      "#bm-sh-cav",
      "#bm-sh-arc",
      "#bm-res-pop",
      "#bm-res-gold",
    ]) {{
      await assertFitsValue(sel, "10000");
      await assertFitsValue(sel, "999999");
    }}

    // Tab Goi Man
    await switchTab("goiman");
    for (const sel of [
      "#gm-sh-inf",
      "#gm-sh-cav",
      "#gm-sh-arc",
      "#gm-res-pop",
      "#gm-res-gold",
    ]) {{
      await assertFitsValue(sel, "10000");
      await assertFitsValue(sel, "999999");
    }}

    // Tab Battle
    await switchTab("battle");
    await assertFitsValue("#bt-cap-coin", "10000");
    await assertFitsValue("#bt-cap-coin", "999999");

    // Tab Arena
    await switchTab("arena");
    await assertFitsValue('.ar-count[data-kind="infantry"]', "10000");

    assert(cdp.errors.length === 0, "Unexpected JS exceptions: " + JSON.stringify(cdp.errors));
    console.log("ALL_TROOP_WIDTH_E2E_PASSED");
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
        assert "ALL_TROOP_WIDTH_E2E_PASSED" in proc.stdout
    finally:
        sess.stop_all()
        server.should_exit = True
        thread.join(timeout=5)
