"""Ứng dụng FastAPI cho Bảng Điều Khiển Web Auto D-Game: Thiên Hạ."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..auth import LoginError, TurnstileRequiredError
from ..catalog import DEFAULT_BASE_URL
from ..gateway import GatewayError
from ..profile import Profile
from ..runtime import WorkspaceManager

STATIC_DIR = Path(__file__).resolve().parent / "static"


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


class TaskControlRequest(BaseModel):
    task_id: str


def create_app(base_dir: Optional[Path] = None) -> FastAPI:
    manager = WorkspaceManager(base_dir=base_dir)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        manager.stop_all()

    app = FastAPI(title="Auto D-Game: Thiên Hạ", version="0.1.0", lifespan=lifespan)
    app.state.manager = manager

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        idx = STATIC_DIR / "index.html"
        if idx.is_file():
            return FileResponse(idx)
        return {"ok": True, "service": "auto-dthienha"}

    @app.get("/api/catalogs")
    def get_catalogs() -> dict[str, Any]:
        return manager.catalogs()

    @app.get("/api/accounts")
    def list_accounts() -> dict[str, Any]:
        return {"accounts": manager.list_accounts()}

    @app.post("/api/accounts")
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

    @app.delete("/api/accounts/{key:path}")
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

    @app.post("/api/accounts/{key}/login")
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

    @app.post("/api/accounts/{key}/logout")
    def logout_account(key: str) -> dict[str, Any]:
        sess = _require_session(key)
        sess.logout()
        return {"account": sess.to_summary()}

    @app.get("/api/accounts/{key}/state")
    def get_account_state(key: str, city_id: Optional[str] = Query(default=None)) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            return sess.summarize_state(city_id=city_id)
        except GatewayError as exc:
            raise HTTPException(status_code=exc.status or 400, detail=str(exc)) from exc

    @app.get("/api/accounts/{key}/profile")
    def get_profile(key: str) -> dict[str, Any]:
        sess = _require_session(key)
        return {"profile": sess.profile.to_dict()}

    @app.put("/api/accounts/{key}/profile")
    def update_profile(key: str, payload: dict[str, Any]) -> dict[str, Any]:
        sess = _require_session(key)
        new_prof = Profile.from_dict(payload, username=sess.entry.username, server_id=sess.entry.server_id)
        sess.save_profile(new_prof)
        return {"profile": new_prof.to_dict()}

    @app.post("/api/accounts/{key}/tasks/start")
    def start_task(key: str, req: TaskControlRequest) -> dict[str, Any]:
        sess = _require_session(key)
        try:
            started = sess.start_task(req.task_id)
            return {"started": started, "account": sess.to_summary()}
        except (ValueError, GatewayError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/accounts/{key}/tasks/stop")
    def stop_task(key: str, req: TaskControlRequest) -> dict[str, Any]:
        sess = _require_session(key)
        stopped = sess.stop_task(req.task_id)
        return {"stopped": stopped, "account": sess.to_summary()}

    @app.get("/api/accounts/{key}/logs")
    def get_logs(key: str, channel: Optional[str] = None, limit: int = 200) -> dict[str, Any]:
        sess = _require_session(key)
        return {"logs": sess.get_logs(channel=channel, limit=limit)}

    return app


app = create_app()
