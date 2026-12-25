"""Các tác vụ tự động hóa chính cho D-Game: Thiên Hạ."""

from .binh_man import BinhManTask
from .building import BuildingTask
from .research import ResearchTask
from .thao_phat import ThaoPhatTask
from .tutorial import TutorialTask
from .welfare import WelfareTask

__all__ = ["BinhManTask", "BuildingTask", "ResearchTask", "ThaoPhatTask", "TutorialTask", "WelfareTask"]
