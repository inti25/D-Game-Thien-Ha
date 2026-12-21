"""Trình khởi chạy Uvicorn cho Bảng Điều Khiển Web."""

import argparse
from typing import Optional

import uvicorn


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="dthienha-web")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args(argv)
    uvicorn.run("dthienha.web.app:app", host=args.host, port=args.port, reload=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
