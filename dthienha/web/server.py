"""Trình khởi chạy Uvicorn cho Bảng Điều Khiển Web."""

import argparse
import os
from pathlib import Path
import sys
from typing import Optional

import uvicorn

from ..paths import ensure_data_dir
from ..runtime import WorkspaceManager
from ..security import WEB_PASSWORD_ENV, WebAdminAuth, is_loopback_host
from .app import create_app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dthienha-web",
        description="Khởi chạy Bảng Điều Khiển Web Auto D-Game: Thiên Hạ.",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("DTHIENHA_WEB_HOST") or "127.0.0.1",
        help="Địa chỉ IP lắng nghe (mặc định: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("DTHIENHA_WEB_PORT") or "8080"),
        help="Cổng HTTP/WebSocket (mặc định: 8080).",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="Thư mục lưu cấu hình, hồ sơ, logs và web_auth.json (ưu tiên hơn DTHIENHA_DATA_DIR).",
    )
    parser.add_argument(
        "--no-auth",
        action="store_true",
        help="Tắt xác thực Phiên Quản Trị Web (chỉ có hiệu lực khi bind 127.0.0.1/localhost/::1).",
    )
    return parser


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: Optional[list[str]] = None) -> int:
    _ensure_utf8_stdio()
    args = build_parser().parse_args(argv)
    base_dir = ensure_data_dir(Path(args.data_dir).expanduser()) if args.data_dir else ensure_data_dir()

    if args.no_auth and not is_loopback_host(args.host):
        print(
            "⚠️  Cảnh báo bảo mật: Không thể tắt xác thực Phiên Quản Trị Web khi bind "
            f"ra địa chỉ mạng '{args.host}'. Xác thực vẫn được bật bắt buộc.",
            file=sys.stderr,
        )

    manager = WorkspaceManager(base_dir=base_dir)
    admin_auth = WebAdminAuth(
        base_dir=base_dir,
        host=args.host,
        allow_no_auth=bool(args.no_auth),
    )
    info = admin_auth.startup_info()

    print("============================================================")
    print(f"🌐 Auto D-Game: Thiên Hạ Web: http://{args.host}:{args.port}")
    print(f"📁 Thư mục dữ liệu          : {base_dir.resolve()}")
    if info.auth_enabled:
        print(f"🛡️  Phiên Quản Trị Web       : Đã bật (Tài khoản: {info.username})")
        if info.generated_password:
            print(f"🔑 Mật khẩu khởi tạo lần đầu: {info.generated_password}")
            print(f"   (Hãy đổi mật khẩu ngay trên Web Dashboard hoặc đặt {WEB_PASSWORD_ENV})")
        elif info.password_from_env:
            print(f"🔑 Nguồn mật khẩu           : Biến môi trường {WEB_PASSWORD_ENV}")
    else:
        print("🔓 Phiên Quản Trị Web       : Đã tắt (Localhost only)")
    print("============================================================")

    app = create_app(
        base_dir=base_dir,
        manager=manager,
        auth=admin_auth,
        host=args.host,
        allow_no_auth=bool(args.no_auth),
    )
    uvicorn.run(app, host=args.host, port=args.port, reload=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
