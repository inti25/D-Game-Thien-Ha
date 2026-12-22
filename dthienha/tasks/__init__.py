"""Các tác vụ tự động hóa chính cho D-Game: Thiên Hạ."""

from .building import BuildingTask
from .research import ResearchTask
from .thao_phat import ThaoPhatTask
from .welfare import WelfareTask

__all__ = ["BuildingTask", "ResearchTask", "ThaoPhatTask", "WelfareTask"]
