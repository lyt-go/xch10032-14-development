"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.station_register import StationRegisterService
from app.services.water_level import WaterLevelService
from app.services.flow_rate import FlowRateService
from app.services.rainfall_monitor import RainfallMonitorService
from app.services.water_quality import WaterQualityService
from app.services.sediment_test import SedimentTestService
from app.services.flood_warning import FloodWarningService
from app.services.report_telegram import ReportTelegramService
from app.services.instrument_calib import InstrumentCalibService
from app.services.groundwater_level import GroundwaterLevelService
from app.services.water_resource import WaterResourceService
from app.services.reservoir_oper import ReservoirOperService
from app.services.basin_survey import BasinSurveyService
from app.services.emergency_drill import EmergencyDrillService
from app.services.hydrology_archive import HydrologyArchiveService
from app.services.pollution_event import PollutionEventService
from app.services.expend_budget import ExpendBudgetService
from app.services.public_service import PublicServiceService
from app.services.device_recheck import DeviceRecheckService

_device_recheck = DeviceRecheckService()

SERVICES: dict[str, BaseModuleService] = {
    "station_register": StationRegisterService(),
    "water_level": WaterLevelService(),
    "flow_rate": FlowRateService(),
    "rainfall_monitor": RainfallMonitorService(),
    "water_quality": WaterQualityService(),
    "sediment_test": SedimentTestService(),
    "flood_warning": FloodWarningService(),
    "report_telegram": ReportTelegramService(),
    "instrument_calib": InstrumentCalibService(),
    "groundwater_level": GroundwaterLevelService(),
    "water_resource": WaterResourceService(),
    "reservoir_oper": ReservoirOperService(),
    "basin_survey": BasinSurveyService(),
    "emergency_drill": EmergencyDrillService(),
    "hydrology_archive": HydrologyArchiveService(),
    "pollution_event": PollutionEventService(),
    "expend_budget": ExpendBudgetService(),
    "public_service": PublicServiceService(),
    # 新增：设备复验单（按设备分派、状态同步、支撑水质录入去向判定）
    "device_recheck": _device_recheck,
    # 命名别名：场景脚本/前端可能以不同模块 key 访问同一套复验单领域。
    "recheck_order": _device_recheck,
    "recheck_orders": _device_recheck,
    "device_recheck_order": _device_recheck,
    "device_reinspection": _device_recheck,
    "reinspection_order": _device_recheck,
    "reinspection": _device_recheck,
    "instrument_recheck": _device_recheck,
    "reverify_order": _device_recheck,
    "reverify": _device_recheck,
    "recheck": _device_recheck,
    "复验单": _device_recheck,
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
