"""D-Game: Thiên Hạ Auto Bot - Điểm khởi chạy Web Dashboard (FastAPI + Uvicorn)."""

import sys

from dthienha.web.server import main


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
