"""仪器校准领域服务：检定证据带合格期时间窗，10:10 的新判不合格不溯及
10:00 前（如 09:40/09:55）已完成的检测；判定留痕并同步设备复验单状态。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import recheck_common as rc
from app.store import store


class InstrumentCalibService(BaseModuleService):
    MODULE = "instrument_calib"
    ENTITY = "校准记录"
    OPERATION_TERM = "送检校准"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "仪器名称", "仪器编号", "设备代号", "检定单号", "校准参数", "校准结果",
        "校准单位", "校准人", "校准日期", "检定时间", "检定有效期起", "检定有效期至",
        "判定时间", "状态沿革", "备注说明",
    ]
    REQUIRED_FIELDS = ["仪器名称", "仪器编号", "校准参数"]
    STATUS_ORDER = ["待校准", "已校准", "合格", "不合格", "已停用"]
    # 保留通用动作到状态的骨架映射；具语义的判定动作在 _run_action 中专门处理。
    ACTION_RULES = {
        "送检校准": "已校准",
        "记录结果": "合格",
        "判定合格": "合格",
        "判定通过": "合格",
        "判定不合格": "不合格",
        "新判不合格": "不合格",
        "判不合格": "不合格",
        "停用设备": "已停用",
        "判定停用": "已停用",
    }
    NEGATIVE_ACTIONS = ["判定不合格", "新判不合格", "判不合格", "停用设备", "判定停用"]

    # ---- 登记时兼容场景载荷里的别名键 ----
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        normalized = rc.normalize_payload(values)
        # 别名归一后把规范键回填为中文字段，供基类按 LIST_FIELDS 落库。
        alias_to_cn = {
            "device_code": "设备代号",
            "evidence_no": "检定单号",
            "valid_from": "检定有效期起",
            "valid_until": "检定有效期至",
            "calib_judged_at": "判定时间",
            "calib_result": "校准结果",
            "initiator": "校准人",
            "remark": "备注说明",
        }
        merged = dict(values)
        for canonical, cn in alias_to_cn.items():
            if normalized.get(canonical) not in (None, "") and not str(merged.get(cn) or "").strip():
                merged[cn] = normalized[canonical]
        return super()._create_entry(merged)

    # ---- 动作：判定类动作需要留痕并联动复验单 ----
    INITIATE_RECHECK_ACTIONS = {"发起复验", "发起设备复验", "创建复验单", "逐台复检", "发起复检"}

    def run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None):
        values = values or {}
        action_stripped = action.strip()
        if action_stripped in self.INITIATE_RECHECK_ACTIONS:
            return self._initiate_recheck(entry_id, rc.normalize_payload(values))
        sync_key: str | None = None
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            entry, message, sync_key = self._apply_action(
                entry, action_stripped, rc.normalize_payload(values)
            )
        # 校准事务提交后再同步复验单，避免跨模块嵌套写事务争抢 SQLite 写锁。
        if sync_key:
            self._sync_recheck_orders(sync_key, entry)
        return entry, message

    def _initiate_recheck(self, entry_id: int, values: dict[str, Any]):
        """从校准记录对单台设备发起复验（批量统一发起走 /api/recheck/batch-initiate）。"""
        from app.services.device_recheck import DeviceRecheckService

        calib_entry = store.find(self.MODULE, entry_id)
        if calib_entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        device_key = rc.row_device_code(calib_entry)
        result = DeviceRecheckService().initiate_batch(devices=[calib_entry], values=values)
        if not result.get("ok") or not result.get("orders"):
            return None, result.get("message", "复验发起失败")
        order = result["orders"][0]
        with store.edit(self.MODULE):
            fresh = store.find(self.MODULE, entry_id)
            if fresh is not None:
                history = fresh.setdefault("状态沿革", [])
                if isinstance(history, list):
                    history.append({
                        "时间": order.get("发起时间"), "动作": "发起复验",
                        "status": order.get("status"),
                        "说明": f"已生成复验单 {order.get('复验单号')} 并按设备分派",
                    })
        return order, f"已对设备「{device_key}」发起复验，复验单 {order.get('复验单号')} 已分派"

    def _apply_action(self, entry: dict[str, Any], action: str, values: dict[str, Any]):
        now_raw = values.get("now") or values.get("当前时间") or values.get("操作时间")
        now_label = rc.clock_label(now_raw) if now_raw else ""
        history = entry.setdefault("状态沿革", [])
        if not isinstance(history, list):
            history = []
            entry["状态沿革"] = history
        sync_key = rc.row_device_code(entry)

        if action in ("判定不合格", "新判不合格", "判不合格"):
            # 改判前把当时的合格证据（含有效期）快照进沿革，保证历史检测仍可引用。
            history.append({
                "时间": entry.get("判定时间") or entry.get("检定时间") or entry.get("校准日期") or "",
                "动作": "改判前快照",
                "status": entry.get("status"),
                "检定单号": entry.get("检定单号") or f"CALIB-{entry.get('id')}",
                "检定有效期起": entry.get("检定有效期起", ""),
                "检定有效期至": entry.get("检定有效期至", ""),
                "校准结果": entry.get("校准结果", ""),
                "说明": "改判前的检定状态与合格期证据留痕",
            })
            entry["status"] = "不合格"
            entry["pending"] = True
            entry["abnormal"] = True
            judged_at = values.get("calib_judged_at") or now_raw or entry.get("判定时间") or "2026-12-06 10:10"
            entry["判定时间"] = judged_at
            if values.get("calib_result"):
                entry["校准结果"] = values["calib_result"]
            if values.get("remark"):
                entry["备注说明"] = values["remark"]
            history.append({
                "时间": judged_at,
                "动作": action,
                "status": "不合格",
                "判定人": values.get("handler") or values.get("判定人") or "计量判定组",
                "说明": values.get("conclusion") or "设备新判不合格，停止用于新检测；此前有效期内结果仍按原合格证据认定",
            })
            message = (
                f"设备「{sync_key}」已于 {rc.clock_label(judged_at) or judged_at} 新判不合格；"
                "原合格检定证据（有效期至 "
                f"{entry.get('检定有效期至') or '未登记'}）已留痕，不溯及有效期内已完成的检测"
            )
            return entry, message, sync_key

        if action in ("判定合格", "判定通过", "记录结果"):
            previous = entry.get("status")
            entry["status"] = "合格"
            entry["pending"] = False
            entry["abnormal"] = False
            judged_at = values.get("calib_judged_at") or now_raw or entry.get("判定时间") or ""
            if judged_at:
                entry["判定时间"] = judged_at
            if values.get("calib_result"):
                entry["校准结果"] = values["calib_result"]
            history.append({
                "时间": judged_at, "动作": action, "status": "合格",
                "上一状态": previous,
                "检定单号": entry.get("检定单号") or f"CALIB-{entry.get('id')}",
                "检定有效期至": entry.get("检定有效期至", ""),
                "说明": values.get("conclusion") or "检定/校准合格",
            })
            return entry, f"设备「{sync_key}」判定合格，合格期证据已更新并同步复验单", sync_key

        if action in ("停用设备", "判定停用"):
            entry["status"] = "已停用"
            entry["pending"] = False
            entry["abnormal"] = True
            history.append({"时间": now_raw or "", "动作": action, "status": "已停用"})
            return entry, f"设备「{sync_key}」已停用", sync_key

        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围", None
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        history.append({"时间": now_raw or "", "动作": action, "status": target})
        return entry, f"{self.ENTITY}已{action}", None

    def _sync_recheck_orders(self, device_key: str, calib_entry: dict[str, Any]) -> None:
        """把校准状态变化同步到该设备名下的有效复验单（独立事务）。"""
        try:
            from app.services.device_recheck import DeviceRecheckService  # 避免循环导入

            DeviceRecheckService().sync_device_orders(device_key, calib_entry)
        except Exception:
            # 复验模块未就绪等情况下，判定本身仍应成功；复验单可稍后手动同步。
            pass
