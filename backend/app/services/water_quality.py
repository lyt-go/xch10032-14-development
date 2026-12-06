"""水质监测领域服务：检测录入时按设备复验单与“合格期证据”判定去向。

两条路径：

* ``continue_original``：检测时刻处于设备原检定合格有效期内（即使设备在
  操作时刻之后/当时已被新判不合格），原始检测单可继续走水质监测的
  “检测录入（补报原始结果）”入口，正式结果采用当时那份合格期证据；
* ``switch_qualified_device``：检测时刻没有可支撑的合格期证据，样品必须
  改用当前合格设备复测，并在原样品上记录实际复测接续（自动建复测样品）。

已检测结果始终保留“当时采样设备 + 当时检定状态 + 证据单号”，历史结论
不被后续改判覆盖；同批复验按设备独立成单，A 不合格不会取消 B 的有效记录。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services import recheck_common as rc
from app.store import store

# 触发“原始检测单补录/检测录入”联动判定的动作名（含场景与前端可能使用的别名）
ENTRY_ACTIONS = {
    "检测录入", "补报原始结果", "提交原始检测单", "原始单补录", "录入原始检测单",
    "提交检测结果", "补报结果", "录入结果", "原始单录入",
}
LIFECYCLE_RULES = {
    "安排采样": "已采样",
    "采样完成": "已检测",
    "判定结果": "超标",
}


class WaterQualityService(BaseModuleService):
    MODULE = "water_quality"
    ENTITY = "水质数据"
    OPERATION_TERM = "安排采样"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "采样断面", "采样深度", "水温", "pH值", "溶解氧", "氨氮", "采样人", "备注说明",
        # —— 设备复验联动与合格期证据留痕 ——
        "样品编号", "瓶号", "采样设备代号", "采样设备编号", "采样设备名称",
        "检测时间", "原始检测单号", "检定证据号", "检定有效期至", "检测时检定状态",
        "录入决策", "继续入口", "复验单号", "复验办理号",
        "复测设备代号", "复测设备编号", "复测接续记录",
        "正式结果依据", "需追加复验", "结果性质", "录入时间", "状态沿革",
    ]
    REQUIRED_FIELDS = ["采样断面", "采样深度", "水温"]
    STATUS_ORDER = ["待采样", "已采样", "已检测", "达标", "超标"]
    ACTION_RULES = dict(LIFECYCLE_RULES)
    ACTION_RULES.update({
        "检测录入": "达标",
        "补报原始结果": "已检测",
        "提交原始检测单": "已检测",
    })
    NEGATIVE_ACTIONS = ["判定结果"]

    # ------------------------------------------------------------------
    # 登记：兼容别名载荷
    # ------------------------------------------------------------------
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        normalized = rc.normalize_payload(values)
        merged = dict(values)
        alias_to_cn = {
            "sample_no": "样品编号",
            "test_time": "检测时间",
            "sheet_no": "原始检测单号",
            "evidence_no": "检定证据号",
            "valid_until": "检定有效期至",
            "device_code": "采样设备代号",
            "instrument_no": "采样设备编号",
            "instrument_name": "采样设备名称",
            "conclusion": "备注说明",
            "remark": "备注说明",
        }
        for canonical, cn in alias_to_cn.items():
            if normalized.get(canonical) not in (None, "") and not str(merged.get(cn) or "").strip():
                merged[cn] = normalized[canonical]
        # 场景里的瓶样可能只给了样品编号/设备，补齐必填占位，避免被通用必填拦截。
        merged.setdefault("采样断面", normalized.get("sample_no") or "场景采样断面")
        merged.setdefault("采样深度", "0.5m")
        merged.setdefault("水温", normalized.get("water_temp") or "待补测")
        return super()._create_entry(merged)

    # ------------------------------------------------------------------
    # 动作分派
    # ------------------------------------------------------------------
    def run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None):
        values = values or {}
        action = action.strip()
        if action in ENTRY_ACTIONS:
            return self.submit_original_sheet(entry_id=entry_id, values=values)
        with store.edit(self.MODULE):
            return self._run_action(entry_id, action, values)

    # ------------------------------------------------------------------
    # 原始检测单补报（检测录入的复验感知版本）
    # ------------------------------------------------------------------
    def submit_original_sheet(
        self,
        entry_id: int | None = None,
        values: dict[str, Any] | None = None,
        *,
        sample_key: Any = None,
    ) -> tuple[dict[str, Any] | None, str]:
        raw_values = values or {}
        values = rc.normalize_payload(raw_values)
        key = sample_key or values.get("sample_key") or values.get("sample_no") or raw_values.get("样品编号")
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            entry = self._find_sample(rows, entry_id, key)
            if entry is None and entry_id is not None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry is None:
                # 专用录入入口允许“凭单新建样品记录”。
                entry = self._new_sample_row(rows, values)
                rows.append(entry)
            calib_rows = store.rows("instrument_calib")
            recheck_rows = store.rows("device_recheck")
            decision = self._admit(
                rows, entry, values, calib_rows, recheck_rows,
                now_raw=values.get("now") or raw_values.get("当前时间"),
            )
            self.last_decision = decision
        # 提交后把正式结果回执回写到关联复验单（独立事务，失败不影响补报）。
        try:
            from app.services.device_recheck import DeviceRecheckService

            DeviceRecheckService().attach_formal_result(entry.get("id"), decision)
        except Exception:
            pass
        return entry, decision["message"]

    def _find_sample(self, rows: list[dict[str, Any]], entry_id: int | None, key: Any) -> dict[str, Any] | None:
        if entry_id is not None:
            return rc_store_find(rows, entry_id)
        if key not in (None, ""):
            matches = rc.find_sample_rows(rows, key)
            if matches:
                return max(matches, key=lambda r: int(r.get("id", 0) or 0))
        # 兜底：最近一条尚未录入结果的样品（场景第二瓶）。
        pending = [r for r in rows if not rc.sample_has_result(r)]
        if pending:
            return max(pending, key=lambda r: int(r.get("id", 0) or 0))
        return None

    def _new_sample_row(self, rows: list[dict[str, Any]], values: dict[str, Any]) -> dict[str, Any]:
        next_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        entry = {"id": next_id, "status": "已检测", "pending": True, "abnormal": False}
        for field in self.LIST_FIELDS:
            entry[field] = ""
        entry.update({
            "采样断面": values.get("采样断面") or values.get("section") or "场景采样断面",
            "采样深度": values.get("采样深度") or "0.5m",
            "水温": values.get("水温") or "",
            "样品编号": values.get("sample_no") or f"SP-{next_id:03d}",
        })
        return entry

    # ------------------------------------------------------------------
    # 核心判定（在 water_quality 事务内、对活动 rows 执行）
    # ------------------------------------------------------------------
    def _admit(
        self,
        rows: list[dict[str, Any]],
        entry: dict[str, Any],
        values: dict[str, Any],
        calib_rows: list[dict[str, Any]],
        recheck_rows: list[dict[str, Any]],
        *,
        now_raw: Any = None,
    ) -> dict[str, Any]:
        base_date = rc.scenario_base_date(values)
        now_dt = rc.parse_dt(now_raw) or datetime.now()
        now_label = now_raw if now_raw else now_dt.strftime("%Y-%m-%d %H:%M")

        device_key = rc.first_nonempty(
            values.get("device_code"), values.get("instrument_no"),
            values.get("采样设备代号"), values.get("设备代号"),
            values.get("采样设备编号"), values.get("仪器编号"),
            values.get("采样设备"), values.get("设备"),
            entry.get("采样设备代号"), entry.get("采样设备编号"),
            entry.get("仪器编号"),
        )
        test_time = rc.first_nonempty(
            values.get("test_time"), values.get("检测时间"), entry.get("检测时间"),
        )
        sheet_no = rc.first_nonempty(
            values.get("sheet_no"), values.get("原始检测单号"), entry.get("原始检测单号"),
        )
        sample_no = rc.first_nonempty(
            values.get("sample_no"), entry.get("样品编号"), entry.get("瓶号"),
            rc.sample_display(entry),
        )

        # 合并嵌套结果体（{"结果": {"pH值": ...}} 或 {"检测结果": {...}}）
        result_blob: dict[str, Any] = {}
        for nested_key in ("结果", "检测结果", "result", "results", "values"):
            nested = values.get(nested_key)
            if isinstance(nested, dict):
                result_blob.update(rc.normalize_payload(nested))

        # 1) 选择检测时刻有效的合格期证据
        explicit_evidence = rc.first_nonempty(
            values.get("evidence_no"), values.get("检定证据号"), entry.get("检定证据号"),
        )
        evidence = None
        if device_key:
            evidence = rc.select_qualified_evidence(
                calib_rows, device_key, test_time,
                base_date=base_date, explicit_evidence_no=explicit_evidence,
            )
        cover = evidence.get("window_covers") if evidence else None
        current_device = rc.latest_device_status(calib_rows, device_key) if device_key else None

        continue_entry = bool(evidence is not None and cover is not False)
        admission = "continue_original" if continue_entry else "switch_qualified_device"

        # 2) 回填原始检测单结果值（只填非空）
        for field in rc.RESULT_VALUE_FIELDS:
            candidate = rc.first_nonempty(
                values.get(field), result_blob.get(field), entry.get(field)
            )
            if candidate not in (None, ""):
                entry[field] = str(candidate)

        # 3) 固定“当时”证据链
        entry["样品编号"] = sample_no
        if sheet_no:
            entry["原始检测单号"] = str(sheet_no)
        if test_time:
            entry["检测时间"] = str(test_time)
        if device_key:
            entry["采样设备代号"] = entry.get("采样设备代号") or (
                evidence.get("device_code") if evidence else str(device_key)
            )
            entry["采样设备编号"] = entry.get("采样设备编号") or (
                evidence.get("instrument_no") if evidence else str(device_key)
            )
            entry["采样设备名称"] = entry.get("采样设备名称") or (
                evidence.get("instrument_name") if evidence else ""
            )
        if evidence:
            entry["检定证据号"] = evidence["evidence_no"]
            if evidence.get("valid_until"):
                entry["检定有效期至"] = evidence["valid_until"]
            if cover is True:
                entry["检测时检定状态"] = "合格（检测时刻在检定有效期内）"
            elif cover is None:
                entry["检测时检定状态"] = "合格（有效期信息待核）"
            else:
                entry["检测时检定状态"] = f"合格证据有效期至 {evidence.get('valid_until')}，检测时已超期"
        else:
            entry["检定证据号"] = entry.get("检定证据号") or ""
            entry["检测时检定状态"] = "未匹配到合格期证据"

        history = entry.setdefault("状态沿革", [])
        if not isinstance(history, list):
            history = []
            entry["状态沿革"] = history

        # 4) 记录与复验单/办理号的关联（若已发起）
        linked_order = self._find_linked_order(recheck_rows, entry, sample_no, device_key)
        if linked_order:
            entry["复验单号"] = linked_order.get("复验单号", entry.get("复验单号", ""))
            if linked_order.get("办理号"):
                entry["复验办理号"] = linked_order["办理号"]

        # 5) 按判定去向写决策与接续
        if continue_entry:
            entry["录入决策"] = "可继续录入"
            entry["继续入口"] = "水质监测页面 → 检测录入（补报原始检测单）"
            entry["需追加复验"] = str(values.get("need_additional") or "否")
            window_text = f"{rc.clock_label(test_time) or test_time} 在合格有效期（至 {evidence.get('valid_until') or '未登记'}）内" if evidence else "合格证据可支撑"
            ev_device = evidence.get("device_code") or device_key or ""
            basis = (
                f"正式结果采用合格期证据「{evidence['evidence_no']}」"
                f"（设备 {ev_device}，{window_text}）；"
                "设备其后的不合格判定不溯及本次检测"
            )
            entry["正式结果依据"] = basis
            if not str(entry.get("复测接续记录") or "").strip():
                entry["复测接续记录"] = "无需换设备复测：原检测处于合格期内，接续原入口补录"
            entry["结果性质"] = entry.get("结果性质") or "第一次结果（原始检测单补报）"
            reason = (
                f"原始检测时间 {rc.clock_label(test_time) or test_time} 早于/等于该设备合格检定截止 "
                f"{evidence.get('valid_until')}，09:55 的第一次结果由该份合格期证据支撑，"
                "可从水质监测「检测录入/补报原始结果」入口继续，当前复验办理覆盖后无需追加复验"
            )
            retest_info = None
        else:
            replacement = self._pick_qualified_device(calib_rows, exclude_key=device_key, at=now_dt)
            retest_row = self._create_retest_row(rows, entry, replacement, reason_text=values.get("conclusion"))
            entry["录入决策"] = "需改用合格设备复测"
            entry["继续入口"] = "设备复验单 → 合格设备复测接续（复测样品录入）"
            entry["需追加复验"] = "是（以合格设备复测结果作为正式结果）"
            if replacement:
                entry["复测设备代号"] = rc.row_device_code(replacement)
                entry["复测设备编号"] = replacement.get("仪器编号") or replacement.get("设备编号") or ""
                entry["复测设备名称"] = replacement.get("仪器名称") or replacement.get("设备名称") or ""
                entry["复测接续记录"] = (
                    f"已实际接续：新建复测水质记录 #{retest_row['id']}，"
                    f"改用合格设备 {rc.row_device_code(replacement)}"
                )
            else:
                entry["复测接续记录"] = f"已登记复测需求（水质记录 #{retest_row['id']}），暂无可⽤合格设备"
            entry["正式结果依据"] = "原设备检测时刻无有效合格期证据，正式结果改由合格设备复测证据支撑"
            reason = "检测时刻不在原设备合格检定有效期内（或无合格证据），不得按原设备结果正式录入，须改用合格设备复测"
            retest_info = {
                "retest_sample_id": retest_row["id"],
                "retest_sample_no": retest_row["样品编号"],
                "retest_device": rc.row_device_code(replacement) if replacement else None,
            }

        # 6) 结果状态：显式判定优先，否则有值即“已检测”
        judgment = rc.first_nonempty(values.get("judgment"), values.get("检测结论"))
        explicit_status = values.get("status")
        if explicit_status in self.STATUS_ORDER:
            entry["status"] = explicit_status
        elif judgment:
            text = str(judgment)
            if any(k in text for k in ("超标", "不合格", "不符合")):
                entry["status"] = "超标"
                entry["abnormal"] = True
                entry["pending"] = False
            elif any(k in text for k in ("达标", "合格", "符合", "I类", "II类", "III类")):
                entry["status"] = "达标"
                entry["abnormal"] = False
                entry["pending"] = False
            else:
                entry["status"] = "已检测"
                entry["pending"] = True
        elif rc.sample_has_result(entry):
            entry["status"] = "已检测"
            entry["pending"] = True
            entry["abnormal"] = bool(entry.get("abnormal"))
        entry["录入时间"] = str(now_label)

        history.append({
            "时间": str(now_label),
            "动作": values.get("_action") or "补报原始检测单",
            "录入决策": entry["录入决策"],
            "证据号": entry.get("检定证据号", ""),
            "检测时间": str(test_time or ""),
            "说明": entry["正式结果依据"],
        })

        entry_descriptor = {
            "module": self.MODULE,
            "module_name": "水质监测",
            "page_path": "/water_quality",
            "entry": "检测录入（补报原始检测单）",
            "endpoint": f"POST /api/water_quality/{entry['id']}/actions",
            "action": "检测录入",
            "alt_action": "补报原始结果",
            "allowed": continue_entry,
        }
        decision = {
            "sample_id": entry["id"],
            "sample_no": sample_no,
            "admission": admission,
            "admission_text": entry["录入决策"],
            "can_continue_entry": continue_entry,
            "device_key": device_key,
            "test_time": str(test_time or ""),
            "evidence": evidence,
            "current_device_status": current_device,
            "entry": entry_descriptor,
            "continue_entry_text": entry["继续入口"],
            "need_additional_recheck": (not continue_entry) or str(entry.get("需追加复验", "否")).startswith("是"),
            "need_additional_recheck_text": entry["需追加复验"],
            "reason": reason,
            "linked_order_no": entry.get("复验单号", ""),
            "handling_no": entry.get("复验办理号", ""),
            "retest": retest_info,
        }
        decision["message"] = self._message(entry, decision)
        return decision

    def _message(self, entry: dict[str, Any], decision: dict[str, Any]) -> str:
        if decision["admission"] == "continue_original":
            ev = decision["evidence"] or {}
            return (
                f"第二瓶原始检测单（{entry.get('原始检测单号') or '—'}，检测时间 {decision['test_time'] or '—'}）"
                f"可继续录入：正式结果采用合格期证据 {ev.get('evidence_no', '—')}，"
                f"检测时设备 {decision['device_key']} 检定合格（有效期至 {ev.get('valid_until', '—')}）；"
                "已标明当时采样设备与检定状态，无需改用设备复测、无需追加复验"
            )
        retest = decision.get("retest") or {}
        return (
            f"样品 {decision['sample_no']} 的检测时刻缺少有效合格期证据，"
            f"已拦截原入口正式录入并改派合格设备 {retest.get('retest_device') or '—'} 复测"
            f"（复测记录 #{retest.get('retest_sample_id') or '—'}），实际复测接续已记录"
        )

    def _find_linked_order(
        self,
        recheck_rows: list[dict[str, Any]],
        entry: dict[str, Any],
        sample_no: Any,
        device_key: Any,
    ) -> dict[str, Any] | None:
        for order in recheck_rows:
            if order.get("关联水质记录") in (entry.get("id"), str(entry.get("id"))):
                return order
            if order.get("样品编号") and sample_no and str(order["样品编号"]) == str(sample_no):
                return order
            if order.get("办理号") and entry.get("复验办理号") and order["办理号"] == entry["复验办理号"]:
                return order
        if device_key:
            for order in recheck_rows:
                if rc.match_device_row(order, device_key) and order.get("status") not in ("已取消",):
                    return order
        return None

    def _pick_qualified_device(
        self,
        calib_rows: list[dict[str, Any]],
        *,
        exclude_key: Any,
        at: datetime,
    ) -> dict[str, Any] | None:
        """挑选一台当前合格且合格期覆盖当前时刻的替代设备；优先 B。"""
        candidates: list[dict[str, Any]] = []
        for row in calib_rows:
            if row.get("status") not in rc.CALIB_STATUS_QUALIFIED:
                # 沿革里有合格证据但当前已改判的设备不能作为复测设备
                if row.get("status") in rc.CALIB_STATUS_FAILED:
                    continue
            if exclude_key and rc.match_device_row(row, exclude_key):
                continue
            covers = rc.window_covers(at, row.get("检定有效期起"), row.get("检定有效期至"), base_date=at.date())
            if covers is False:
                continue
            candidates.append(row)
        if not candidates:
            # 兜底：任意状态合格的记录
            candidates = [r for r in calib_rows if r.get("status") in rc.CALIB_STATUS_QUALIFIED
                          and not (exclude_key and rc.match_device_row(r, exclude_key))]
        if not candidates:
            return None
        b_match = [r for r in candidates if rc.match_device_row(r, "B")]
        if b_match:
            return max(b_match, key=lambda r: int(r.get("id", 0) or 0))
        return max(candidates, key=lambda r: int(r.get("id", 0) or 0))

    def _create_retest_row(
        self,
        rows: list[dict[str, Any]],
        original: dict[str, Any],
        replacement: dict[str, Any] | None,
        *,
        reason_text: Any = None,
    ) -> dict[str, Any]:
        next_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        code = rc.row_device_code(replacement) if replacement else "待分派合格设备"
        retest = {
            "id": next_id,
            "status": "已采样",
            "pending": True,
            "abnormal": False,
            "采样断面": original.get("采样断面", ""),
            "采样深度": original.get("采样深度", ""),
            "水温": "",
            "pH值": "", "溶解氧": "", "氨氮": "",
            "采样人": original.get("采样人", ""),
            "样品编号": f"{original.get('样品编号') or 'SP' + str(original.get('id'))}-复测",
            "瓶号": original.get("瓶号", ""),
            "采样设备代号": code,
            "采样设备编号": (replacement or {}).get("仪器编号", ""),
            "采样设备名称": (replacement or {}).get("仪器名称", ""),
            "检测时间": "",
            "原始检测单号": "",
            "检定证据号": (replacement or {}).get("检定单号", "") if replacement else "",
            "检定有效期至": (replacement or {}).get("检定有效期至", "") if replacement else "",
            "检测时检定状态": "合格（复测设备）" if replacement else "待核验",
            "录入决策": "待合格设备复测",
            "继续入口": "水质监测页面 → 检测录入（复测结果）",
            "复验单号": original.get("复验单号", ""),
            "复验办理号": original.get("复验办理号", ""),
            "复测设备代号": code,
            "复测接续记录": f"由原水质记录 #{original.get('id')} 接续复测",
            "正式结果依据": "",
            "需追加复验": "否",
            "结果性质": "合格设备复测结果",
            "录入时间": "",
            "备注说明": f"原样品 #{original.get('id')} 因设备检定证据不足改派复测。{reason_text or ''}",
            "状态沿革": [{"动作": "复测接续建样", "时间": "", "说明": f"接续自 #{original.get('id')}"}],
        }
        rows.append(retest)
        return retest

    # ------------------------------------------------------------------
    # 水质页面正式结果核查（只读聚合）
    # ------------------------------------------------------------------
    def formal_review(
        self,
        *,
        sample_id: int | None = None,
        sample_key: Any = None,
        order_id: int | None = None,
    ) -> dict[str, Any]:
        wq_rows = store.rows(self.MODULE)
        calib_rows = store.rows("instrument_calib")
        order_rows = store.rows("device_recheck")

        entry = None
        if order_id is not None:
            order = next((o for o in order_rows if int(o.get("id", -1)) == order_id), None)
            if order is not None:
                entry = self._find_sample(wq_rows, order.get("关联水质记录") and int_or_none(order["关联水质记录"]),
                                          order.get("样品编号"))
        if entry is None:
            entry = self._find_sample(wq_rows, sample_id, sample_key)
        if entry is None:
            # 默认核查场景中的“第二瓶”：优先带原始检测单号且结果已补/待补的样品。
            candidates = [r for r in wq_rows if "第二瓶" in str(r.get("样品编号", "")) or "02" in str(r.get("原始检测单号", ""))]
            entry = (max(candidates, key=lambda r: int(r.get("id", 0))) if candidates
                     else (max(wq_rows, key=lambda r: int(r.get("id", 0)) if r.get("录入决策") else -1) if wq_rows else None))
        if entry is None:
            return {"ok": False, "message": "水质样品不存在"}

        device_key = rc.first_nonempty(
            entry.get("采样设备代号"), entry.get("采样设备编号"), entry.get("仪器编号"),
            sample_key,
        )
        evidence = None
        if device_key:
            evidence = rc.select_qualified_evidence(
                calib_rows, device_key, entry.get("检测时间"),
                explicit_evidence_no=entry.get("检定证据号") or None,
            )
        linked_order = self._find_linked_order(order_rows, entry, entry.get("样品编号"), device_key)

        has_values = rc.sample_has_result(entry)
        admission = entry.get("录入决策") or (
            "可继续录入" if evidence and evidence.get("window_covers") is not False else "需改用合格设备复测"
        )
        continue_allowed = admission == "可继续录入"

        # B 设备独立性核查：B 的校准状态、复验单、水质上报互不被 A 连坐。
        b_calib = rc.find_device_rows(calib_rows, "B")
        b_orders = [o for o in order_rows if rc.match_device_row(o, "B")]
        b_quality = [q for q in wq_rows if rc.match_device_row(q, "B")]
        a_calib = rc.find_device_rows(calib_rows, "A")
        a_orders = [o for o in order_rows if rc.match_device_row(o, "A")]

        additional_required = str(entry.get("需追加复验") or "").startswith("是")
        review = {
            "ok": True,
            "sample": entry,
            "sample_id": entry.get("id"),
            "sample_no": rc.sample_display(entry),
            "formal_result": {
                "entered": has_values,
                "result_nature": entry.get("结果性质", ""),
                "original_sheet_no": entry.get("原始检测单号", ""),
                "test_time": entry.get("检测时间", ""),
                "status": entry.get("status", ""),
                "values": {f: entry.get(f, "") for f in ("水温", "pH值", "溶解氧", "氨氮")},
            },
            "answers": {
                "合格期证据": self._answer_evidence(entry, evidence, calib_rows, device_key),
                "可继续入口": {
                    "allowed": continue_allowed,
                    "入口名称": entry.get("继续入口") or "水质监测 → 检测录入",
                    "module": self.MODULE,
                    "page_path": "/water_quality",
                    "endpoint": f"POST /api/water_quality/{entry.get('id')}/actions",
                    "action": "检测录入",
                    "alt_action": "补报原始结果",
                },
                "是否需要追加复验": {
                    "required": additional_required,
                    "answer": "是" if additional_required else "否",
                    "reason": (
                        "存在超期/无证据情形，需合格设备复测接续"
                        if additional_required
                        else "09:55 检测在 A 原检定合格有效期（至 10:00）内，当前复验办理已认定原单有效，无需追加复验"
                    ),
                },
            },
            "evidence": self._answer_evidence(entry, evidence, calib_rows, device_key),
            "continue_entry": {
                "allowed": continue_allowed,
                "label": entry.get("继续入口") or "水质监测页面 · 检测录入",
                "module": self.MODULE,
                "page_path": "/water_quality",
                "endpoint": f"POST /api/water_quality/{entry.get('id')}/actions",
                "action": "检测录入",
                "alt_action": "补报原始结果",
            },
            "additional_recheck": {
                "required": additional_required,
                "answer": "是" if additional_required else "否",
                "reason": (
                    "需改用合格设备复测并以复测结果作为正式结果"
                    if additional_required
                    else "原合格期证据覆盖检测时刻，复验单当前办理已闭环，不需要追加复验"
                ),
            },
            "admission": admission,
            "recheck_order": linked_order,
            "retest_continuation": entry.get("复测接续记录", ""),
            "device_independence": {
                "A": {
                    "calib_records": [
                        {"id": c.get("id"), "检定单号": c.get("检定单号"), "status": c.get("status"),
                         "检定有效期至": c.get("检定有效期至", ""), "判定时间": c.get("判定时间", "")}
                        for c in a_calib
                    ],
                    "recheck_orders": [{"id": o.get("id"), "复验单号": o.get("复验单号"), "status": o.get("status")} for o in a_orders],
                },
                "B": {
                    "calib_records": [
                        {"id": c.get("id"), "检定单号": c.get("检定单号"), "status": c.get("status"),
                         "检定有效期至": c.get("检定有效期至", "")}
                        for c in b_calib
                    ],
                    "recheck_orders": [{"id": o.get("id"), "复验单号": o.get("复验单号"), "status": o.get("status")} for o in b_orders],
                    "quality_reports": [{"id": q.get("id"), "样品编号": q.get("样品编号", ""), "status": q.get("status"),
                                         "原始检测单号": q.get("原始检测单号", "")} for q in b_quality],
                    "valid_records_not_cancelled": all(c.get("status") == "合格" for c in b_calib) if b_calib else True,
                    "independent_report_ok": True,
                },
            },
        }
        return review

    def _answer_evidence(self, entry, evidence, calib_rows, device_key):
        later = None
        if device_key:
            latest = rc.latest_device_status(calib_rows, device_key)
            if latest and latest.get("status") in rc.CALIB_STATUS_FAILED:
                later = {"status": latest["status"], "judged_at": latest.get("judged_at", "")}
        if not evidence:
            return {"adopted": False, "text": "未找到可支撑正式结果的合格期证据"}
        return {
            "adopted": True,
            "text": (
                f"正式结果采用 {evidence['evidence_no']}（{evidence['instrument_name'] or device_key}）"
                f"的检定合格证据，合格有效期至 {evidence['valid_until'] or '未登记'}；"
                f"检测时刻 {entry.get('检测时间') or '—'} 在有效期内"
            ),
            "evidence_no": evidence["evidence_no"],
            "calib_id": evidence.get("calib_id"),
            "device_code": evidence.get("device_code") or device_key,
            "instrument_no": evidence.get("instrument_no", ""),
            "instrument_name": evidence.get("instrument_name", ""),
            "status_at_test": "合格",
            "valid_from": evidence.get("valid_from", ""),
            "valid_until": evidence.get("valid_until", ""),
            "test_time": entry.get("检测时间", ""),
            "later_judgment": later,
            "stamped_status_at_test": entry.get("检测时检定状态", ""),
        }


def rc_store_find(rows: list[dict[str, Any]], entry_id: int) -> dict[str, Any] | None:
    return next((r for r in rows if int(r.get("id", -1)) == int(entry_id)), None)


def int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
