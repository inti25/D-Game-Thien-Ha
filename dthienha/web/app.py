"""Ứng dụng FastAPI cho Bảng Điều Khiển Web Auto D-Game: Thiên Hạ."""

import asyncio
from contextlib import asynccontextmanager
import hashlib
import os
from pathlib import Path
import sys
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..auth import LoginError, TurnstileRequiredError
from ..catalog import DEFAULT_BASE_URL
from ..gateway import GatewayError
from ..profile import Profile
from ..runtime import WorkspaceManager
from ..security import SESSION_COOKIE_NAME, SESSION_TTL_SECONDS, WEB_COOKIE_SECURE_ENV, WebAdminAuth

def _resolve_static_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cand = Path(meipass) / "dthienha" / "web" / "static"
        if cand.is_dir():
            return cand
    return Path(__file__).resolve().parent / "static"


STATIC_DIR = _resolve_static_dir()

_NO_CACHE_HEADERS: dict[str, str] = {
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "CDN-Cache-Control": "no-store",
    "Cloudflare-CDN-Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Expires": "0",
}

_ASSET_VERSION_CACHE: dict[str, tuple[int, int, str]] = {}


def _static_asset_version(filename: str, static_dir: Path = STATIC_DIR) -> str:
    asset_path = static_dir / filename
    try:
        st = asset_path.stat()
    except OSError:
        return "0"
    cache_key = str(asset_path)
    cached = _ASSET_VERSION_CACHE.get(cache_key)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    digest = hashlib.sha256(asset_path.read_bytes()).hexdigest()[:12]
    _ASSET_VERSION_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, digest)
    return digest


def _render_index_html(static_dir: Path = STATIC_DIR) -> Optional[str]:
    idx = static_dir / "index.html"
    if not idx.is_file():
        return None
    html = idx.read_text(encoding="utf-8")
    css_v = _static_asset_version("styles.css", static_dir=static_dir)
    js_v = _static_asset_version("app.js", static_dir=static_dir)
    html = html.replace('href="/static/styles.css"', f'href="/static/styles.css?v={css_v}"')
    html = html.replace('src="/static/app.js"', f'src="/static/app.js?v={js_v}"')
    return html


class NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        for header_name, header_value in _NO_CACHE_HEADERS.items():
            response.headers[header_name] = header_value
        return response


class WebSocketHub:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        if self._loop is None or self._loop.is_closed():
            self._loop = asyncio.get_running_loop()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def _broadcast(self, message: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)

    def publish_from_thread(self, account_key: str, event_type: str, payload: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed() or not self._clients:
            return
        message = {
            "account_key": account_key,
            "event": event_type,
            "payload": payload,
        }
        try:
            loop.call_soon_threadsafe(lambda: loop.create_task(self._broadcast(message)))
        except RuntimeError:
            pass


class AdminLoginRequest(BaseModel):
    username: str = "admin"
    password: str = ""


class AdminPasswordChangeRequest(BaseModel):
    current_password: str = ""
    new_password: str
    new_username: Optional[str] = None


def _should_use_secure_cookie(request: Request) -> bool:
    override = os.environ.get(WEB_COOKIE_SECURE_ENV, "").strip().lower()
    if override in {"1", "true", "yes"}:
        return True
    if override in {"0", "false", "no"}:
        return False
    if request.url.scheme == "https":
        return True
    fwd = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return fwd == "https"


class AccountCreateRequest(BaseModel):
    username: str
    server_id: str = "S1"
    proxy: str = ""
    proxy_user: str = ""
    proxy_pass: str = ""
    base_url: str = DEFAULT_BASE_URL


class AccountLoginRequest(BaseModel):
    cookie: str = ""
    connect_url: str = ""
    password: str = ""
    captcha_token: str = ""


class BrowserLoginRequest(BaseModel):
    username: str = ""
    server_id: str = "S1"
    proxy: str = ""
    proxy_user: str = ""
    proxy_pass: str = ""
    base_url: str = DEFAULT_BASE_URL
    timeout_seconds: float = 300.0


class TaskControlRequest(BaseModel):
    task_id: str


class SyncRequest(BaseModel):
    city_id: str = ""


class ClearLogsRequest(BaseModel):
    channel: str = ""


class BinhManScanRequest(BaseModel):
    base_id: str


class GoiManScanRequest(BaseModel):
    base_id: str


class ManualCraftRequest(BaseModel):
    gear_id: str
    quantity: int
    city_id: str = ""
    copy_num: Optional[int] = None


class CancelCraftRequest(BaseModel):
    command: str
    city_id: str = ""


class ManualFormationRequest(BaseModel):
    formation: str


class ManualTrainMoraleRequest(BaseModel):
    army_ids: Optional[list[str]] = None
    train_morale_goal: Optional[int] = None
    city_id: Optional[str] = None


class SaveArmyRequest(BaseModel):
    city_id: str = ""
    army_id: str = ""
    officer_id: str
    advisor_id: Optional[str] = None
    units: dict[str, int]
    default_formation: str = "truy"
    default_tactic: str = "balanced"
    retreat_below: int = 0
    default_plan: str = ""
    update_target: bool = True
    auto_select: bool = False


class EquipArmyRequest(BaseModel):
    city_id: str = ""
    army_id: str
    unit_gears: list[dict[str, Any]]


class ReleaseArmyRequest(BaseModel):
    city_id: str = ""
    army_id: str


class RecruitTroopsRequest(BaseModel):
    city_id: str = ""
    unit_id: str
    quantity: int
    barracks_copy: Optional[int] = None


class TransferTroopsRequest(BaseModel):
    city_id: str = ""
    from_army_id: str
    to_army_id: str
    family: str
    quantity: int
    release: bool = False


class BalanceSquadsRequest(BaseModel):
    city_id: Optional[str] = None
    army_ids: Optional[list[str]] = None


class SnapshotTargetsRequest(BaseModel):
    city_id: Optional[str] = None
    army_ids: Optional[list[str]] = None


class ApplySharedTargetsRequest(BaseModel):
    city_id: Optional[str] = None
    army_ids: Optional[list[str]] = None
    shared_targets: Optional[dict[str, int]] = None


class ArenaJoinRequest(BaseModel):
    warrior_id: Optional[str] = None
    scholar_id: Optional[str] = None
    city_id: Optional[str] = None
    auto_save_lineup: bool = True


class ArenaCityRequest(BaseModel):
    city_id: Optional[str] = None


def create_app(
    base_dir: Optional[Path] = None,
    *,
    manager: Optional[WorkspaceManager] = None,
    auth: Optional[WebAdminAuth] = None,
    host: str = "127.0.0.1",
    allow_no_auth: bool = False,
) -> FastAPI:
    manager = manager or WorkspaceManager(base_dir=base_dir)
    admin_auth = auth or WebAdminAuth(base_dir=manager.base_dir, host=host, allow_no_auth=allow_no_auth)
    hub = WebSocketHub()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        hub.bind_loop(asyncio.get_running_loop())
        manager.subscribe(hub.publish_from_thread)
        manager.restore_saved_sessions_async()
        try:
            yield
        finally:
            manager.unsubscribe(hub.publish_from_thread)
            manager.stop_all()

    app = FastAPI(title="Auto D-Game: Thiên Hạ", version="0.1.0", lifespan=lifespan)
    app.state.manager = manager
    app.state.auth = admin_auth
    app.state.hub = hub

    if STATIC_DIR.is_dir():
        app.mount("/static", NoCacheStaticFiles(directory=str(STATIC_DIR)), name="static")

    def require_admin(request: Request) -> None:
        if not admin_auth.auth_enabled:
            return
        token = request.cookies.get(SESSION_COOKIE_NAME)
        if not admin_auth.verify_session_token(token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Phiên Quản Trị Web chưa đăng nhập hoặc đã hết hạn.",
            )

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "auth_enabled": admin_auth.auth_enabled}

    @app.get("/api/auth/status")
    def auth_status(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        return {
            "auth_enabled": admin_auth.auth_enabled,
            "authenticated": admin_auth.verify_session_token(token),
            "username": admin_auth.username,
            "password_from_env": admin_auth.password_from_env,
        }

    @app.post("/api/auth/login")
    def auth_login(req: AdminLoginRequest, request: Request, response: Response) -> dict[str, Any]:
        if not admin_auth.verify_credentials(req.username, req.password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Sai tên đăng nhập hoặc mật khẩu quản trị.",
            )
        token = admin_auth.create_session_token()
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=_should_use_secure_cookie(request),
            max_age=SESSION_TTL_SECONDS,
            path="/",
        )
        return {"ok": True, "username": admin_auth.username}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return {"ok": True}

    @app.post("/api/auth/password", dependencies=[Depends(require_admin)])
    def auth_change_password(
        req: AdminPasswordChangeRequest,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        if admin_auth.auth_enabled and not admin_auth.verify_credentials(admin_auth.username, req.current_password):
            raise HTTPException(status_code=400, detail="Mật khẩu hiện tại không đúng.")
        try:
            admin_auth.change_password(req.new_password, req.new_username)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if admin_auth.auth_enabled:
            token = admin_auth.create_session_token()
            response.set_cookie(
                key=SESSION_COOKIE_NAME,
                value=token,
                httponly=True,
                samesite="lax",
                secure=_should_use_secure_cookie(request),
                max_age=SESSION_TTL_SECONDS,
                path="/",
            )
        return {
            "ok": True,
            "username": admin_auth.username,
            "password_from_env": admin_auth.password_from_env,
        }

    @app.get("/", include_in_schema=False)
    def index():
        html = _render_index_html(STATIC_DIR)
        if html is not None:
            return HTMLResponse(content=html, headers=dict(_NO_CACHE_HEADERS))
        return {"ok": True, "service": "auto-dthienha"}

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket):
        if admin_auth.auth_enabled:
            token = ws.cookies.get(SESSION_COOKIE_NAME)
            if not admin_auth.verify_session_token(token):
                await ws.close(code=4401)
                return
        await hub.connect(ws)
        try:
            await ws.send_json({"event": "connected", "accounts": manager.list_accounts()})
            while True:
                msg = await ws.receive_text()
                if msg == "ping":
                    await ws.send_text("pong")
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            hub.disconnect(ws)

    @app.get("/api/catalogs", dependencies=[Depends(require_admin)])
    def get_catalogs() -> dict[str, Any]:
        return manager.catalogs()

    @app.get("/api/accounts", dependencies=[Depends(require_admin)])
    def list_accounts() -> dict[str, Any]:
        return {"accounts": manager.list_accounts()}

    @app.post("/api/accounts", dependencies=[Depends(require_admin)])
    def create_account(req: AccountCreateRequest) -> dict[str, Any]:
        try:
            sess = manager.upsert_account(
                req.username,
                req.server_id,
                proxy=req.proxy,
                proxy_user=req.proxy_user,
                proxy_pass=req.proxy_pass,
                base_url=req.base_url,
            )
            return {"account": sess.to_summary()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/accounts/{key:path}", dependencies=[Depends(require_admin)])
    def delete_account(key: str) -> dict[str, Any]:
        ok = manager.remove_account(key)
        if not ok:
            raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
        return {"ok": True}

    def _require_session(key: str):
        sess = manager.get_session(key)
        if sess is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
        return sess

    @app.post("/api/accounts/{key}/login", dependencies=[Depends(require_admin)])
    def login_account(key: str, req: AccountLoginRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            info = sess.login(
                cookie=req.cookie,
                connect_url=req.connect_url,
                password=req.password,
                captcha_token=req.captcha_token,
            )
            return {"account": sess.to_summary(), "user": {"id": info.user_id, "login": info.login}}
        except TurnstileRequiredError as exc:
            raise HTTPException(
                status_code=403,
                detail={"code": "TURNSTILE_REQUIRED", "sitekey": exc.turnstile_key, "message": str(exc)},
            ) from exc
        except LoginError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/browser-login", dependencies=[Depends(require_admin)])
    def start_quick_browser_login(req: BrowserLoginRequest) -> dict[str, Any]:
        try:
            job = manager.start_browser_login(
                None,
                username=req.username,
                server_id=req.server_id,
                proxy=req.proxy,
                proxy_user=req.proxy_user,
                proxy_pass=req.proxy_pass,
                base_url=req.base_url,
                timeout_seconds=req.timeout_seconds,
            )
            return {"job": job}
        except (ValueError, LoginError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/browser-login", dependencies=[Depends(require_admin)])
    def start_account_browser_login(key: str, req: Optional[BrowserLoginRequest] = None) -> dict[str, Any]:
        _require_session(key)
        timeout = req.timeout_seconds if req is not None else 300.0
        try:
            job = manager.start_browser_login(key, timeout_seconds=timeout)
            return {"job": job}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, LoginError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/browser-login/{job_id}", dependencies=[Depends(require_admin)])
    def get_browser_login_status(job_id: str) -> dict[str, Any]:
        job = manager.get_browser_login_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ đăng nhập trình duyệt.")
        return {"job": job}

    @app.post("/api/browser-login/{job_id}/cancel", dependencies=[Depends(require_admin)])
    def cancel_browser_login_job(job_id: str) -> dict[str, Any]:
        job = manager.cancel_browser_login(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ đăng nhập trình duyệt.")
        return {"job": job}

    @app.post("/api/accounts/{key}/logout", dependencies=[Depends(require_admin)])
    def logout_account(key: str) -> dict[str, Any]:
        sess = _require_session(key)
        sess.logout()
        return {"account": sess.to_summary()}

    @app.post("/api/accounts/{key}/session/renew", dependencies=[Depends(require_admin)])
    def renew_account_session(key: str) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.renew_session(force_reenter=True, reason="thủ công")
        except (LoginError, GatewayError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/accounts/{key}/state", dependencies=[Depends(require_admin)])
    def get_account_state(key: str, city_id: Optional[str] = Query(default=None)) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.summarize_state(city_id=city_id)
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.get("/api/accounts/{key}/profile", dependencies=[Depends(require_admin)])
    def get_profile(key: str) -> dict[str, Any]:
        sess = _require_session(key)
        return {"profile": sess.profile.to_dict()}

    @app.get("/api/accounts/{key}/profile/export", dependencies=[Depends(require_admin)])
    def export_profile(key: str) -> Response:
        import json

        sess = _require_session(key)
        payload = json.dumps(sess.profile.to_dict(), ensure_ascii=False, indent=2)
        filename = sess.profile_store.path.name
        return Response(
            content=payload,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.put("/api/accounts/{key}/profile", dependencies=[Depends(require_admin)])
    def update_profile(key: str, payload: dict[str, Any]) -> dict[str, Any]:
        sess = _require_session(key)
        new_prof = Profile.from_dict(payload, username=sess.entry.username, server_id=sess.entry.server_id)
        sess.save_profile(new_prof)
        return {"profile": new_prof.to_dict()}

    @app.post("/api/accounts/{key}/sync/buildings", dependencies=[Depends(require_admin)])
    def sync_buildings(key: str, req: Optional[SyncRequest] = None) -> dict[str, Any]:
        sess = _require_session(key)
        cid = (req.city_id if req is not None else "").strip() or None
        try:
            return sess.sync_city_buildings(city_id=cid)
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/sync/technologies", dependencies=[Depends(require_admin)])
    def sync_technologies(key: str, req: Optional[SyncRequest] = None) -> dict[str, Any]:
        sess = _require_session(key)
        cid = (req.city_id if req is not None else "").strip() or None
        try:
            return sess.sync_technologies(city_id=cid)
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/sync/craft", dependencies=[Depends(require_admin)])
    def sync_craft(key: str, req: Optional[SyncRequest] = None) -> dict[str, Any]:
        sess = _require_session(key)
        cid = (req.city_id if req is not None else "").strip() or None
        try:
            return sess.sync_city_craft(city_id=cid)
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/craft/start", dependencies=[Depends(require_admin)])
    def start_craft_manual(key: str, req: ManualCraftRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_craft_gear(
                req.gear_id,
                req.quantity,
                city_id=req.city_id.strip() or None,
                copy_num=req.copy_num,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/craft/cancel", dependencies=[Depends(require_admin)])
    def cancel_craft_manual(key: str, req: CancelCraftRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_cancel_craft(req.command, city_id=req.city_id.strip() or None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/tasks/start", dependencies=[Depends(require_admin)])
    def start_task(key: str, req: TaskControlRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            started = sess.start_task(req.task_id)
            return {"started": started, "account": sess.to_summary()}
        except (ValueError, GatewayError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/tasks/stop", dependencies=[Depends(require_admin)])
    def stop_task(key: str, req: TaskControlRequest) -> dict[str, Any]:
        sess = _require_session(key)
        stopped = sess.stop_task(req.task_id)
        return {"stopped": stopped, "account": sess.to_summary()}

    @app.get("/api/accounts/{key}/logs", dependencies=[Depends(require_admin)])
    def get_logs(key: str, channel: Optional[str] = None, limit: int = 200) -> dict[str, Any]:
        sess = _require_session(key)
        return {"logs": sess.get_logs(channel=channel, limit=limit)}

    @app.post("/api/accounts/{key}/logs/clear", dependencies=[Depends(require_admin)])
    def clear_logs(key: str, req: Optional[ClearLogsRequest] = None) -> dict[str, Any]:
        sess = _require_session(key)
        ch = (req.channel if req is not None else "").strip() or None
        sess.clear_logs(channel=ch)
        return {"ok": True}

    @app.post("/api/accounts/{key}/thaophat/train-morale", dependencies=[Depends(require_admin)])
    def train_thaophat_morale(key: str, req: Optional[ManualTrainMoraleRequest] = None) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_train_morale(
                army_ids=req.army_ids if req is not None else None,
                train_morale_goal=req.train_morale_goal if req is not None else None,
                city_id=req.city_id if req is not None else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.get("/api/accounts/{key}/military", dependencies=[Depends(require_admin)])
    def get_military(key: str, city_id: Optional[str] = Query(default=None)) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return {"military": sess.inspect_military(city_id=city_id)}
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/military/save-army", dependencies=[Depends(require_admin)])
    def military_save_army(key: str, req: SaveArmyRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_save_army(
                city_id=req.city_id.strip() or None,
                army_id=req.army_id,
                officer_id=req.officer_id,
                advisor_id=req.advisor_id,
                units_by_family=req.units,
                default_formation=req.default_formation,
                default_tactic=req.default_tactic,
                retreat_below=req.retreat_below,
                default_plan=req.default_plan,
                update_target=req.update_target,
                auto_select=req.auto_select,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/military/equip", dependencies=[Depends(require_admin)])
    def military_equip(key: str, req: EquipArmyRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            pairs = [
                (str(item.get("unit") or ""), list(item.get("gear") or []))
                for item in req.unit_gears
            ]
            return sess.manual_equip_army(
                city_id=req.city_id.strip() or None,
                army_id=req.army_id,
                unit_gears=pairs,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/military/release-army", dependencies=[Depends(require_admin)])
    def military_release_army(key: str, req: ReleaseArmyRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_release_army(
                city_id=req.city_id.strip() or None,
                army_id=req.army_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/military/recruit", dependencies=[Depends(require_admin)])
    def military_recruit(key: str, req: RecruitTroopsRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_recruit_troops(
                city_id=req.city_id.strip() or None,
                unit_id=req.unit_id,
                quantity=req.quantity,
                barracks_copy=req.barracks_copy,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/military/transfer", dependencies=[Depends(require_admin)])
    def military_transfer(key: str, req: TransferTroopsRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_transfer_troops(
                city_id=req.city_id.strip() or None,
                from_army_id=req.from_army_id,
                to_army_id=req.to_army_id,
                family=req.family,
                quantity=req.quantity,
                release=req.release,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/thaophat/balance", dependencies=[Depends(require_admin)])
    def balance_thaophat_squads(key: str, req: Optional[BalanceSquadsRequest] = None) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_balance_squads(
                city_id=req.city_id if req is not None else None,
                army_ids=req.army_ids if req is not None else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/thaophat/snapshot-targets", dependencies=[Depends(require_admin)])
    def snapshot_thaophat_targets(key: str, req: Optional[SnapshotTargetsRequest] = None) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.snapshot_thao_phat_targets(
                city_id=req.city_id if req is not None else None,
                army_ids=req.army_ids if req is not None else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/thaophat/apply-shared", dependencies=[Depends(require_admin)])
    def apply_shared_thaophat_targets(key: str, req: Optional[ApplySharedTargetsRequest] = None) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_apply_shared_targets(
                city_id=req.city_id if req is not None else None,
                army_ids=req.army_ids if req is not None else None,
                shared_targets=req.shared_targets if req is not None else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.get("/api/accounts/{key}/binhman", dependencies=[Depends(require_admin)])
    def get_binhman(key: str) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.inspect_binh_man()
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/sync/binhman", dependencies=[Depends(require_admin)])
    def sync_binhman(key: str) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.sync_binh_man_bases()
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/binhman/scan", dependencies=[Depends(require_admin)])
    def scan_binhman(key: str, req: BinhManScanRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.scan_man_targets(req.base_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/binhman/claim-emblems", dependencies=[Depends(require_admin)])
    def claim_binhman_emblems(key: str) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_claim_man_emblems()
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.get("/api/accounts/{key}/goiman", dependencies=[Depends(require_admin)])
    def get_goiman(key: str) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.inspect_goi_man()
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/sync/goiman", dependencies=[Depends(require_admin)])
    def sync_goiman(key: str) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.sync_goi_man_bases()
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/goiman/scan", dependencies=[Depends(require_admin)])
    def scan_goiman(key: str, req: GoiManScanRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.scan_goi_man_targets(req.base_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.get("/api/accounts/{key}/arena", dependencies=[Depends(require_admin)])
    def get_arena(key: str, city_id: Optional[str] = Query(default=None)) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return {"arena": sess.inspect_arena(city_id=city_id)}
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/arena/join", dependencies=[Depends(require_admin)])
    def join_arena(key: str, req: Optional[ArenaJoinRequest] = None) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_arena_join(
                warrior_id=req.warrior_id if req is not None else None,
                scholar_id=req.scholar_id if req is not None else None,
                city_id=req.city_id if req is not None else None,
                auto_save_lineup=req.auto_save_lineup if req is not None else True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/arena/save", dependencies=[Depends(require_admin)])
    def save_arena_lineup(key: str, req: Optional[ArenaCityRequest] = None) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_arena_save_lineup(city_id=req.city_id if req is not None else None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/arena/withdraw", dependencies=[Depends(require_admin)])
    def withdraw_arena(key: str, req: Optional[ArenaCityRequest] = None) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_arena_withdraw(city_id=req.city_id if req is not None else None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.get("/api/accounts/{key}/battles", dependencies=[Depends(require_admin)])
    def get_battles(key: str, run_id: Optional[str] = Query(default=None)) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.inspect_battles(run_id=run_id)
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/battles/{run_id}/formation", dependencies=[Depends(require_admin)])
    def change_battle_formation(key: str, run_id: str, req: ManualFormationRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_change_formation(run_id, req.formation)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/battles/{run_id}/retreat", dependencies=[Depends(require_admin)])
    def retreat_from_battle(key: str, run_id: str) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.manual_retreat_battle(run_id)
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    return app


def __getattr__(name: str):
    if name == "app":
        return create_app(host=os.environ.get("DTHIENHA_WEB_HOST") or "127.0.0.1")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
