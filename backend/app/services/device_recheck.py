"""设备复验单领域服务。

补齐“仪器校准缺少对多台设备统一发起的逐台复检处理单”这一能力：

* ``initiate_batch``：一次批量发起，按设备逐台生成复验单（共享批次号、
  独立复验单号），并立即按设备分派给复验组——即“按设备分派”；
* ``claim_handling``：水质检测员为“已领样但结果未录入”的样品申领当前
  复验办理号；同一样品只允许存在一个当前办理号，重复申领返回原号；
* ``submit_handling / complete_order``：复验组提交当前复验办理并办结，
  结论回写水质样品与合格期证据；
* ``sync_device_orders``：仪器校准判定变化后同步各设备复验单状态；
* ``attach_formal_result``：水质原始单补录后把正式结果证据回执到复验单。

复验单按设备独立成单，A 不合格的批次不会取消 B 的有效记录与上报。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services import recheck_common as rc
from app.store import store


class DeviceRecheckService(BaseModuleService):
    MODULE = "device_recheck"
    ENTITY = "复验单"
    OPERATION_TERM = "统一发起复验"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "批次号", "复验单号", "设备代号", "仪器名称", "仪器编号",
        "发起单位", "发起时间", "分派对象", "分派时间",
        "设备检定状态", "设备最新判定时间", "检定证据号", "检定有效期至",
        "样品键", "样品编号", "关联水质记录", "办理号", "申领人", "申领时间",
        "办理记录", "办理结论", "处置方式",
        "复测设备代号", "复测设备编号", "复测接续记录",
        "继续入口", "正式结果依据", "需追加复验",
        "提交时间", "办结时间", "同步时间", "状态沿革", "备注说明",
    ]
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER = ["待分派", "已分派", "办理中", "已提交", "已办结", "已取消"]
    ACTION_RULES = {
        "按设备分派": "已分派",
        "分派": "已分派",
        "同步状态": "已分派",
        "状态同步": "已分派",
        "申领办理号": "办理中",
        "申领办理": "办理中",
        "申领": "办理中",
        "提交复验办理": "已提交",
        "提交办理": "已提交",
        "提交复验": "已提交",
        "复验办结": "已办结",
        "办结": "已办结",
        "取消复验": "已取消",
        "取消": "已取消",
    }
    NEGATIVE_ACTIONS = ["取消复验", "取消"]

    # ------------------------------------------------------------------
    # 通用登记：自动编号 + 别名归一
    # ------------------------------------------------------------------
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        normalized = rc.normalize_payload(values)
        rows = store.rows(self.MODULE)
        now = datetime.now()
        date_compact = now.strftime("%Y%m%d")
        entry: dict[str, Any] = {"id": max((int(r.get("id", 0)) for r in rows), default=0) + 1}
        for field in self.LIST_FIELDS:
            entry[field] = ""
        entry["批次号"] = normalized.get("batch_no") or f"PC-{date_compact}-{entry['id']:03d}"
        code = str(normalized.get("device_code") or normalized.get("instrument_no") or "DEV").strip()
        entry["复验单号"] = normalized.get("order_no") or f"FY-{date_compact}-{code}-{entry['id']:02d}"
        entry["设备代号"] = str(normalized.get("device_code") or "")
        entry["仪器名称"] = str(normalized.get("instrument_name") or values.get("仪器名称") or "")
        entry["仪器编号"] = str(normalized.get("instrument_no") or values.get("仪器编号") or "")
        entry["分派对象"] = str(normalized.get("assignee") or "水质复验组")
        entry["发起单位"] = str(normalized.get("initiator") or "仪器校准管理")
        entry["发起时间"] = str(normalized.get("initiated_at") or now.strftime("%Y-%m-%d %H:%M"))
        entry["分派时间"] = entry["发起时间"]
        entry["办理记录"] = []
        entry["状态沿革"] = [{"时间": entry["发起时间"], "动作": "登记复验单", "status": "已分派"}]
        entry["备注说明"] = str(normalized.get("remark") or values.get("备注说明") or "")
        entry["status"] = "已分派"
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    # ------------------------------------------------------------------
    # 通用动作入口：把带 values 的中文动作分派到富领域方法
    # ------------------------------------------------------------------
    def run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None):
        values = rc.normalize_payload(values or {})
        action = action.strip()
        if action in ("申领办理号", "申领办理", "申领", "claim"):
            return self.claim_handling(entry_id, values)
        if action in ("提交复验办理", "提交办理", "提交复验", "submit"):
            return self.submit_handling(entry_id, values)
        if action in ("复验办结", "办结", "complete"):
            return self.complete_order(entry_id, values)
        if action in ("同步状态", "状态同步", "sync"):
            return self.sync_order(entry_id, values)
        if action in ("按设备分派", "分派", "dispatch"):
            with store.edit(self.MODULE):
                order = store.find(self.MODULE, entry_id)
                if order is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                order["status"] = "已分派"
                order["分派时间"] = values.get("dispatched_at") or datetime.now().strftime("%Y-%m-%d %H:%M")
                if values.get("assignee"):
                    order["分派对象"] = values["assignee"]
                self._append_history(order, "按设备分派", "已分派")
                return order, f"复验单 {order.get('复验单号')} 已按设备分派给 {order.get('分派对象')}"
        if action in ("取消复验", "取消"):
            with store.edit(self.MODULE):
                order = store.find(self.MODULE, entry_id)
                if order is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                order["status"] = "已取消"
                order["pending"] = False
                self._append_history(order, "取消复验", "已取消", values.get("remark", ""))
                return order, f"复验单 {order.get('复验单号')} 已取消"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        with store.edit(self.MODULE):
            order = store.find(self.MODULE, entry_id)
            if order is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            order["status"] = target
            order["pending"] = target not in ("已办结",)
            order["abnormal"] = action in self.NEGATIVE_ACTIONS
            self._append_history(order, action, target)
            return order, f"{self.ENTITY}已{action}"

    # ------------------------------------------------------------------
    # 批量统一发起 → 逐台分派
    # ------------------------------------------------------------------
    def initiate_batch(
        self,
        devices: list[Any] | None = None,
        *,
        values: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        values = rc.normalize_payload(values or {})
        device_keys = self._extract_device_keys(devices, values)
        if not device_keys:
            return {"ok": False, "message": "未指定需要发起复验的设备（devices/设备列表）", "orders": []}

        now_raw = values.get("initiated_at") or values.get("now") or datetime.now().strftime("%Y-%m-%d %H:%M")
        now_dt = rc.parse_dt(now_raw) or datetime.now()
        date_compact = now_dt.strftime("%Y%m%d")
        batch_no = str(values.get("batch_no") or f"PC-{date_compact}-{now_dt.strftime('%H%M%S')}")
        assignee = str(values.get("assignee") or "水质复验组")
        initiator = str(values.get("initiator") or "仪器校准管理")

        orders: list[dict[str, Any]] = []
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            calib_rows = store.rows("instrument_calib")
            for index, key in enumerate(device_keys, start=1):
                calib_matches = rc.find_device_rows(calib_rows, key)
                calib_row = max(calib_matches, key=lambda r: int(r.get("id", 0) or 0)) if calib_matches else None
                code = self._device_code(key, calib_row)
                next_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
                order_no = f"FY-{date_compact}-{code}-{index:02d}"
                # 同批次重复发起时保证单号唯一
                suffix = 1
                base_no = order_no
                while any(o.get("复验单号") == order_no for o in rows):
                    suffix += 1
                    order_no = f"{base_no}-{suffix}"

                latest_ev = rc.evidence_from_calib(calib_row) if calib_row else None
                order = {
                    "id": next_id,
                    "status": "已分派",
                    "pending": True,
                    "abnormal": bool(latest_ev and latest_ev["status"] in rc.CALIB_STATUS_FAILED),
                    "批次号": batch_no,
                    "复验单号": order_no,
                    "设备代号": code,
                    "仪器名称": (calib_row or {}).get("仪器名称") or (str(key) if not isinstance(key, dict) else ""),
                    "仪器编号": (calib_row or {}).get("仪器编号") or (
                        key.get("instrument_no") if isinstance(key, dict) else ""
                    ) or code,
                    "发起单位": initiator,
                    "发起时间": str(now_raw),
                    "分派对象": assignee,
                    "分派时间": str(now_raw),
                    "设备检定状态": (latest_ev or {}).get("status") or values.get("device_status") or "待核验",
                    "设备最新判定时间": (latest_ev or {}).get("judged_at", "") if latest_ev else "",
                    "检定证据号": (latest_ev or {}).get("evidence_no", "") if latest_ev else "",
                    "检定有效期至": (latest_ev or {}).get("valid_until", "") if latest_ev else "",
                    "样品键": "", "样品编号": "", "关联水质记录": "",
                    "办理号": "", "申领人": "", "申领时间": "",
                    "办理记录": [],
                    "办理结论": "", "处置方式": "",
                    "复测设备代号": "", "复测设备编号": "", "复测接续记录": "",
                    "继续入口": "", "正式结果依据": "", "需追加复验": "",
                    "提交时间": "", "办结时间": "", "同步时间": str(now_raw),
                    "状态沿革": [
                        {"时间": str(now_raw), "动作": "统一发起复验", "status": "已发起",
                         "说明": f"批次 {batch_no} 对 {len(device_keys)} 台设备统一发起"},
                        {"时间": str(now_raw), "动作": "按设备分派", "status": "已分派",
                         "说明": f"逐台分派至 {assignee}"},
                    ],
                    "备注说明": str(values.get("remark") or ""),
                }
                # 允许调用方在发起时直接携带样品线索
                sample_hint = None
                if isinstance(key, dict):
                    sample_hint = key.get("sample") or key.get("样品") or key.get("sample_no")
                if sample_hint not in (None, ""):
                    order["样品编号"] = str(sample_hint)
                    order["样品键"] = str(sample_hint)
                rows.append(order)
                orders.append(order)

        return {
            "ok": True,
            "message": f"复验批次 {batch_no} 已统一发起，{len(orders)} 台设备逐台生成复验单并分派至{assignee}",
            "batch_no": batch_no,
            "count": len(orders),
            "orders": orders,
        }

    def _extract_device_keys(self, devices: Any, values: dict[str, Any]) -> list[Any]:
        if devices is None:
            for key in ("devices", "device_codes", "device_keys", "设备列表", "设备代号列表", "items"):
                if values.get(key):
                    devices = values[key]
                    break
        if devices is None:
            single = values.get("device_code") or values.get("device") or values.get("设备代号")
            devices = [single] if single else []
        if isinstance(devices, (str, int)):
            devices = [devices]
        if isinstance(devices, dict):
            # {"A": {...}, "B": {...}} 形式
            return list(devices.keys())
        result: list[Any] = []
        for item in devices:
            if isinstance(item, dict):
                key = (item.get("设备代号") or item.get("device_code") or item.get("仪器编号")
                       or item.get("instrument_no") or item.get("id") or item.get("设备编号"))
                result.append(item if key is None else key)
            else:
                result.append(item)
        # 去重保序
        seen: set[str] = set()
        unique: list[Any] = []
        for item in result:
            marker = str(item)
            if marker not in seen:
                seen.add(marker)
                unique.append(item)
        return unique

    def _device_code(self, key: Any, calib_row: dict[str, Any] | None) -> str:
        if calib_row is not None:
            code = calib_row.get("设备代号") or calib_row.get("仪器编号")
            if code:
                return str(code)
        if isinstance(key, dict):
            return str(key.get("设备代号") or key.get("device_code") or key.get("仪器编号") or "DEV")
        return str(key)

    # ------------------------------------------------------------------
    # 申领当前复验办理号（同一样品唯一）
    # ------------------------------------------------------------------
    def claim_handling(self, order_id: int, values: dict[str, Any] | None = None):
        values = rc.normalize_payload(values or {})
        with store.edit(self.MODULE):
            order = store.find(self.MODULE, order_id)
            if order is None:
                return None, f"{self.ENTITY} {order_id} 不存在或已归档"
            if order.get("status") == "已取消":
                return None, f"复验单 {order.get('复验单号')} 已取消，不能申领办理号"
            wq_rows = store.rows("water_quality")
            sample = self._resolve_sample(order, values, wq_rows)
            sample_key = self._sample_key(sample, values, order)
            sample_label = rc.sample_display(sample) if sample else str(
                values.get("sample_no") or order.get("样品编号") or f"复验单{order.get('复验单号')}设备级办理"
            )

            existing = self._find_current_claim(store.rows(self.MODULE), sample_key, sample, order)
            now_raw = values.get("claimed_at") or values.get("now") or datetime.now().strftime("%Y-%m-%d %H:%M")
            handler = str(values.get("handler") or values.get("申领人") or order.get("分派对象") or "复验组")

            if existing is not None and existing["id"] != order["id"]:
                # 同一样品已有当前办理号：只可领一个 → 幂等返回原号。
                self._append_history(
                    order, "申领办理号(重复申领拦截)", order.get("status", ""),
                    f"样品 {sample_label} 已有当前办理号 {existing.get('办理号')}，复用原号",
                )
                return existing, (
                    f"样品「{sample_label}」已领取当前复验办理号 {existing.get('办理号')}；"
                    "同一未填写结果的样品只可领取一个当前复验办理号"
                )

            handling_no = order.get("办理号") or self._generate_handling_no(order, sample_key)
            order["办理号"] = handling_no
            order["样品键"] = sample_key
            order["样品编号"] = sample_label
            if sample is not None:
                order["关联水质记录"] = sample.get("id")
            order["申领人"] = handler
            order["申领时间"] = str(now_raw)
            if order["status"] in ("待分派", "已分派"):
                order["status"] = "办理中"
                order["pending"] = True
            records = order.setdefault("办理记录", [])
            if not isinstance(records, list):
                records = []
                order["办理记录"] = records
            if not any(r.get("办理号") == handling_no for r in records if isinstance(r, dict)):
                records.append({
                    "办理号": handling_no, "样品": sample_label, "样品键": sample_key,
                    "申领人": handler, "申领时间": str(now_raw), "动作": "申领当前复验办理号",
                })
            self._append_history(order, "申领办理号", "办理中", f"{handling_no} → {sample_label}（{handler}）")
            claimed_order = order
            sample_id = sample.get("id") if sample else None
        # 事务提交后把办理号回写水质样品（独立事务）。
        if sample_id is not None:
            self._link_water_sample(sample_id, {
                "复验单号": claimed_order.get("复验单号"),
                "复验办理号": claimed_order.get("办理号"),
            })
        return claimed_order, (
            f"已为样品「{sample_label}」领取当前复验办理号 {claimed_order.get('办理号')}，"
            f"复验单 {claimed_order.get('复验单号')} 进入办理中"
        )

    def _find_current_claim(
        self,
        orders: list[dict[str, Any]],
        sample_key: str,
        sample: dict[str, Any] | None,
        current_order: dict[str, Any],
    ) -> dict[str, Any] | None:
        for other in orders:
            if other.get("status") == "已取消" or not other.get("办理号"):
                continue
            if other.get("办理状态") == "已释放":
                continue
            if sample_key and other.get("样品键") and other["样品键"] == sample_key:
                return other
            if sample is not None:
                if other.get("关联水质记录") in (sample.get("id"), str(sample.get("id"))):
                    return other
                if other.get("样品编号") and str(other["样品编号"]) == rc.sample_display(sample):
                    return other
            if other["id"] == current_order["id"] and current_order.get("办理号"):
                return other
        return None

    def _resolve_sample(
        self,
        order: dict[str, Any],
        values: dict[str, Any],
        wq_rows: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        ref = rc.first_nonempty(
            values.get("sample_ref"), values.get("sample_key"), values.get("sample_no"),
            values.get("样品编号"), values.get("瓶号"), values.get("sample_id"),
            values.get("water_quality_id"),
        )
        if ref not in (None, ""):
            matches = rc.find_sample_rows(wq_rows, ref)
            if matches:
                return max(matches, key=lambda r: int(r.get("id", 0) or 0))
        if order.get("关联水质记录"):
            matches = rc.find_sample_rows(wq_rows, order["关联水质记录"])
            if matches:
                return matches[0]
        if order.get("样品编号"):
            matches = rc.find_sample_rows(wq_rows, order["样品编号"])
            if matches:
                return max(matches, key=lambda r: int(r.get("id", 0) or 0))
        # 自动接续：该设备名下“已领样但结果未录入”的样品（如 A 的第二瓶）。
        device_key = order.get("设备代号") or order.get("仪器编号")
        candidates = [
            q for q in wq_rows
            if rc.match_device_row(q, device_key) and not rc.sample_has_result(q)
        ]
        if candidates:
            return max(candidates, key=lambda r: (str(r.get("检测时间", "")), int(r.get("id", 0) or 0)))
        return None

    def _sample_key(self, sample: dict[str, Any] | None, values: dict[str, Any], order: dict[str, Any]) -> str:
        explicit = values.get("sample_key")
        if explicit:
            return str(explicit)
        if sample is not None:
            return f"WQ#{sample.get('id')}"
        return str(order.get("样品键") or order.get("样品编号") or f"ORDER#{order.get('id')}")

    def _generate_handling_no(self, order: dict[str, Any], sample_key: str) -> str:
        rows = store.rows(self.MODULE)
        date_part = datetime.now().strftime("%Y%m%d")
        device = str(order.get("设备代号") or "DEV")
        prefix = f"BL-{date_part}-{device}"
        seq = rc.next_seq((o.get("办理号", "") for o in rows), prefix)
        # 样品维度序号：同一设备同一样品不重复发号（调用方已先查当前办理号）。
        return f"{prefix}-{seq:02d}"

    def _link_water_sample(self, sample_id: int, fields: dict[str, Any]) -> None:
        try:
            with store.edit("water_quality"):
                sample = store.find("water_quality", sample_id)
                if sample is None:
                    return
                for key, value in fields.items():
                    if value not in (None, ""):
                        sample[key] = value
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 提交当前复验办理
    # ------------------------------------------------------------------
    def submit_handling(self, order_id: int, values: dict[str, Any] | None = None):
        values = rc.normalize_payload(values or {})
        with store.edit(self.MODULE):
            order = store.find(self.MODULE, order_id)
            if order is None:
                return None, f"{self.ENTITY} {order_id} 不存在或已归档"
            if order.get("status") == "已取消":
                return None, f"复验单 {order.get('复验单号')} 已取消"

            wq_rows = store.rows("water_quality")
            calib_rows = store.rows("instrument_calib")
            sample = self._resolve_sample(order, values, wq_rows)

            # 若尚未申领，提交时补领当前办理号（同样受唯一性约束）。
            if not order.get("办理号"):
                sample_key = self._sample_key(sample, values, order)
                existing = self._find_current_claim(store.rows(self.MODULE), sample_key, sample, order)
                if existing is not None and existing["id"] != order["id"]:
                    order["办理号"] = existing.get("办理号", "")
                    order["样品键"] = sample_key
                    order["样品编号"] = rc.sample_display(sample) if sample else order.get("样品编号", "")
                else:
                    order["办理号"] = self._generate_handling_no(order, sample_key)
                    order["样品键"] = sample_key
                    order["样品编号"] = rc.sample_display(sample) if sample else order.get("样品编号", "")
                    order["申领人"] = str(values.get("handler") or order.get("分派对象") or "复验组")
                    order["申领时间"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                    order.setdefault("办理记录", []).append({
                        "办理号": order["办理号"], "动作": "提交时补领",
                        "申领人": order["申领人"], "申领时间": order["申领时间"],
                    })
            if sample is not None and not order.get("关联水质记录"):
                order["关联水质记录"] = sample.get("id")

            now_raw = values.get("now") or datetime.now().strftime("%Y-%m-%d %H:%M")
            # 结论/处置方式：显式传入优先；否则按样品上的录入决策与合格期证据推导。
            wq_decision = sample.get("录入决策") if sample else ""
            disposition = str(values.get("disposition") or self._disposition_from_sample(sample, order))
            conclusion = str(values.get("conclusion") or self._default_conclusion(sample, order, disposition))
            order["处置方式"] = disposition
            order["办理结论"] = conclusion
            order["提交时间"] = str(now_raw)
            order["status"] = "已提交"
            order["pending"] = True
            order["需追加复验"] = str(values.get("need_additional") or (
                "是" if "复测" in disposition and "继续" not in disposition else "否"
            ))
            # 回写证据/入口摘要（优先取水质样品已认定的留痕）
            if sample:
                order["继续入口"] = sample.get("继续入口") or order.get("继续入口", "")
                order["正式结果依据"] = sample.get("正式结果依据") or order.get("正式结果依据", "")
                order["检定证据号"] = sample.get("检定证据号") or order.get("检定证据号", "")
                order["检定有效期至"] = sample.get("检定有效期至") or order.get("检定有效期至", "")
                if sample.get("复测接续记录"):
                    order["复测接续记录"] = sample["复测接续记录"]
                if sample.get("复测设备代号"):
                    order["复测设备代号"] = sample["复测设备代号"]
                    order["复测设备编号"] = sample.get("复测设备编号", "")
            if not order.get("继续入口"):
                order["继续入口"] = "水质监测页面 → 检测录入" if "继续" in disposition else "复验单 → 合格设备复测"
            self._append_history(order, "提交复验办理", "已提交", conclusion)
            submitted = order
            sample_id = sample.get("id") if sample else None

        if sample_id is not None:
            self._link_water_sample(sample_id, {
                "复验单号": submitted.get("复验单号"),
                "复验办理号": submitted.get("办理号"),
            })
        return submitted, f"复验单 {submitted.get('复验单号')} 的当前复验办理已提交：{conclusion}"

    def _disposition_from_sample(self, sample: dict[str, Any] | None, order: dict[str, Any]) -> str:
        if sample and sample.get("录入决策") == "需改用合格设备复测":
            return "改用合格设备复测"
        if sample and sample.get("录入决策") == "可继续录入":
            return "原单合格期内有效，接续水质原入口补录"
        if order.get("设备检定状态") in rc.CALIB_STATUS_FAILED:
            return "待核验：按检测时刻合格期证据判定"
        return "原单核验后继续录入"

    def _default_conclusion(self, sample: dict[str, Any] | None, order: dict[str, Any], disposition: str) -> str:
        if sample and sample.get("正式结果依据"):
            return sample["正式结果依据"]
        if "继续" in disposition:
            return (
                f"经核，样品检测时刻处于设备 {order.get('设备代号')} 原检定合格有效期"
                f"（至 {order.get('检定有效期至') or '未登记'}）内，原始检测单有效，"
                "同意接续水质监测原入口补录正式结果，无需追加复验"
            )
        if "复测" in disposition:
            return "原设备检测时刻合格期证据不足，改用当前合格设备复测并记录接续"
        return "复验办理完成，结论已同步水质监测"

    # ------------------------------------------------------------------
    # 办结
    # ------------------------------------------------------------------
    def complete_order(self, order_id: int, values: dict[str, Any] | None = None):
        values = rc.normalize_payload(values or {})
        with store.edit(self.MODULE):
            order = store.find(self.MODULE, order_id)
            if order is None:
                return None, f"{self.ENTITY} {order_id} 不存在或已归档"
            if order.get("status") == "已取消":
                return None, f"复验单 {order.get('复验单号')} 已取消"
            if order.get("status") != "已提交":
                # 允许直接办结（申领后即办结的简易流程），补一条提交留痕。
                self._append_history(order, "提交复验办理", "已提交", order.get("办理结论", "随办结一并提交"))
            now_raw = values.get("now") or datetime.now().strftime("%Y-%m-%d %H:%M")
            order["status"] = "已办结"
            order["pending"] = False
            order["办结时间"] = str(now_raw)
            if values.get("conclusion"):
                order["办理结论"] = values["conclusion"]
            self._append_history(order, "复验办结", "已办结", order.get("办理结论", ""))
            completed = order
            sample_id = rc.int_or_none(order.get("关联水质记录"))
        if sample_id is not None:
            self._link_water_sample(sample_id, {"复验单号": completed.get("复验单号"), "复验办理号": completed.get("办理号")})
        return completed, f"复验单 {completed.get('复验单号')} 已办结，状态已同步"

    # ------------------------------------------------------------------
    # 手动/自动同步设备状态
    # ------------------------------------------------------------------
    def sync_order(self, order_id: int, values: dict[str, Any] | None = None):
        with store.edit(self.MODULE):
            order = store.find(self.MODULE, order_id)
            if order is None:
                return None, f"{self.ENTITY} {order_id} 不存在或已归档"
            self._sync_one_locked(order, store.rows("instrument_calib"))
            return order, f"复验单 {order.get('复验单号')} 已同步设备 {order.get('设备代号')} 最新检定状态：{order.get('设备检定状态')}"

    def sync_device_orders(self, device_key: str, calib_entry: dict[str, Any] | None = None) -> int:
        """校准判定提交后调用：把该设备所有未取消复验单的状态同步过来。"""
        changed = 0
        with store.edit(self.MODULE):
            orders = store.rows(self.MODULE)
            calib_rows = store.rows("instrument_calib")
            for order in orders:
                if order.get("status") == "已取消":
                    continue
                if not rc.match_device_row(order, device_key):
                    continue
                before = order.get("设备检定状态")
                self._sync_one_locked(order, calib_rows, calib_entry=calib_entry)
                if before != order.get("设备检定状态"):
                    changed += 1
        return changed

    def _sync_one_locked(
        self,
        order: dict[str, Any],
        calib_rows: list[dict[str, Any]],
        *,
        calib_entry: dict[str, Any] | None = None,
    ) -> None:
        key = order.get("设备代号") or order.get("仪器编号")
        target = calib_entry
        if target is None:
            matches = rc.find_device_rows(calib_rows, key)
            target = max(matches, key=lambda r: int(r.get("id", 0) or 0)) if matches else None
        ev = rc.evidence_from_calib(target) if target else None
        now_text = datetime.now().strftime("%Y-%m-%d %H:%M")
        order["同步时间"] = now_text
        if ev:
            order["设备检定状态"] = ev["status"]
            order["设备最新判定时间"] = ev.get("judged_at", "")
            if ev.get("evidence_no") and not order.get("检定证据号"):
                order["检定证据号"] = ev["evidence_no"]
            if ev.get("valid_until") and not order.get("检定有效期至"):
                order["检定有效期至"] = ev["valid_until"]
        order["abnormal"] = order.get("设备检定状态") in rc.CALIB_STATUS_FAILED and order.get("status") != "已办结"
        self._append_history(order, "同步设备状态", order.get("status", ""),
                             f"设备检定状态同步为 {order.get('设备检定状态')}")

    # ------------------------------------------------------------------
    # 水质正式结果补录后的回执
    # ------------------------------------------------------------------
    def attach_formal_result(self, sample_id: int, decision: dict[str, Any]) -> None:
        with store.edit(self.MODULE):
            for order in store.rows(self.MODULE):
                linked = order.get("关联水质记录") in (sample_id, str(sample_id))
                same_sample = False
                if not linked and decision.get("sample_no") and order.get("样品编号"):
                    same_sample = str(order["样品编号"]) == str(decision["sample_no"])
                if not linked and not same_sample and decision.get("device_key"):
                    # 仅当办理号/样品键匹配或该单就是该设备的当前单时回执
                    if decision.get("handling_no") and order.get("办理号") == decision["handling_no"]:
                        linked = True
                if not (linked or same_sample):
                    continue
                order["继续入口"] = decision.get("continue_entry_text") or order.get("继续入口", "")
                order["正式结果依据"] = (decision.get("evidence") or {}).get("evidence_no") and (
                    f"正式结果采用合格期证据 {decision['evidence']['evidence_no']}"
                ) or order.get("正式结果依据", "")
                if decision.get("evidence"):
                    ev = decision["evidence"]
                    order["检定证据号"] = ev.get("evidence_no", order.get("检定证据号", ""))
                    order["检定有效期至"] = ev.get("valid_until", order.get("检定有效期至", ""))
                order["需追加复验"] = "是" if decision.get("need_additional_recheck") else "否"
                if decision.get("admission") == "switch_qualified_device" and decision.get("retest"):
                    retest = decision["retest"]
                    order["处置方式"] = "改用合格设备复测"
                    order["复测设备代号"] = retest.get("retest_device") or order.get("复测设备代号", "")
                    order["复测接续记录"] = f"已创建复测水质记录 #{retest.get('retest_sample_id')}"
                elif decision.get("admission") == "continue_original":
                    order["处置方式"] = order.get("处置方式") or "原单合格期内有效，接续水质原入口补录"
                self._append_history(order, "水质正式结果回执", order.get("status", ""), decision.get("message", ""))

    # ------------------------------------------------------------------
    # 场景一键就绪（幂等）：A/B 两台设备 + 第一瓶(09:40已录) + 第二瓶(09:55有单未录值)
    # ------------------------------------------------------------------
    def bootstrap_scenario(self) -> dict[str, Any]:
        created: dict[str, list[dict[str, Any]]] = {"instrument_calib": [], "water_quality": [], "device_recheck": []}

        def ensure(module: str, predicate, builder) -> dict[str, Any]:
            with store.edit(module):
                rows = store.rows(module)
                existing = next((r for r in rows if predicate(r)), None)
                if existing is not None:
                    return existing
                row = builder(max((int(r.get("id", 0)) for r in rows), default=0) + 1)
                rows.append(row)
                created[module].append(row)
                return row

        calib_a = ensure(
            "instrument_calib",
            lambda r: r.get("检定单号") == "JD-WQA-20261206" or (
                r.get("设备代号") == "A" and r.get("status") == "合格"),
            lambda rid: {
                "id": rid, "status": "合格", "pending": False, "abnormal": False,
                "仪器名称": "多参数水质分析仪（A机）", "仪器编号": "WQ-A", "设备代号": "A",
                "检定单号": "JD-WQA-20261206", "校准参数": "pH/溶解氧/氨氮多参数检定",
                "校准结果": "检定合格，示值误差符合要求", "校准单位": "省水文计量中心",
                "校准人": "周计量", "校准日期": "2026-12-06",
                "检定时间": "2026-12-06 08:30",
                "检定有效期起": "2026-12-06 08:30", "检定有效期至": "2026-12-06 10:00",
                "判定时间": "2026-12-06 08:40", "状态沿革": [],
                "备注说明": "A机原检定合格，有效期到当日10:00；第一瓶09:40、第二瓶09:55检测均在有效期内",
            },
        )
        calib_b = ensure(
            "instrument_calib",
            lambda r: r.get("检定单号") == "JD-WQB-20261206" or (
                r.get("设备代号") == "B" and r.get("status") == "合格"),
            lambda rid: {
                "id": rid, "status": "合格", "pending": False, "abnormal": False,
                "仪器名称": "多参数水质分析仪（B机）", "仪器编号": "WQ-B", "设备代号": "B",
                "检定单号": "JD-WQB-20261206", "校准参数": "pH/溶解氧/氨氮多参数检定",
                "校准结果": "检定合格", "校准单位": "省水文计量中心",
                "校准人": "周计量", "校准日期": "2026-12-01",
                "检定时间": "2026-12-01 09:00",
                "检定有效期起": "2026-12-01 09:00", "检定有效期至": "2027-12-01 09:00",
                "判定时间": "2026-12-01 09:10", "状态沿革": [],
                "备注说明": "B机检定合格且长期有效，作为同批对照与合格复测设备；其独立记录不受A判不合格影响",
            },
        )
        bottle1 = ensure(
            "water_quality",
            lambda r: r.get("原始检测单号") == "YS-20261206-01" or r.get("样品编号") == "第一瓶",
            lambda rid: {
                "id": rid, "status": "达标", "pending": False, "abnormal": False,
                "采样断面": "水质应急监测断面", "采样深度": "0.5m", "水温": "16.4℃",
                "pH值": "7.5", "溶解氧": "7.9mg/L", "氨氮": "0.12mg/L", "采样人": "杨水质",
                "样品编号": "第一瓶", "瓶号": "1",
                "采样设备代号": "A", "采样设备编号": "WQ-A", "采样设备名称": "多参数水质分析仪（A机）",
                "检测时间": "2026-12-06 09:40", "原始检测单号": "YS-20261206-01",
                "检定证据号": "JD-WQA-20261206", "检定有效期至": "2026-12-06 10:00",
                "检测时检定状态": "合格（检测时刻在检定有效期内）",
                "录入决策": "可继续录入", "继续入口": "水质监测页面 → 检测录入",
                "复验单号": "", "复验办理号": "",
                "复测设备代号": "", "复测设备编号": "", "复测接续记录": "无需换设备复测",
                "正式结果依据": "第一瓶09:40结果采用A机合格期证据 JD-WQA-20261206（有效期至10:00）",
                "需追加复验": "否", "结果性质": "第一次结果（09:40已录入）",
                "录入时间": "2026-12-06 09:50", "状态沿革": [],
                "备注说明": "第一瓶09:40已完成检测并录入，结果当时有效",
            },
        )
        bottle2 = ensure(
            "water_quality",
            lambda r: r.get("原始检测单号") == "YS-20261206-02" or r.get("样品编号") == "第二瓶",
            lambda rid: {
                "id": rid, "status": "已检测", "pending": True, "abnormal": False,
                "采样断面": "水质应急监测断面", "采样深度": "0.5m", "水温": "16.1℃",
                "pH值": "", "溶解氧": "", "氨氮": "", "采样人": "周监测",
                "样品编号": "第二瓶", "瓶号": "2",
                "采样设备代号": "A", "采样设备编号": "WQ-A", "采样设备名称": "多参数水质分析仪（A机）",
                "检测时间": "2026-12-06 09:55", "原始检测单号": "YS-20261206-02",
                "检定证据号": "JD-WQA-20261206", "检定有效期至": "2026-12-06 10:00",
                "检测时检定状态": "合格（检测时刻在检定有效期内）",
                "录入决策": "", "继续入口": "", "复验单号": "", "复验办理号": "",
                "复测设备代号": "", "复测设备编号": "", "复测接续记录": "",
                "正式结果依据": "", "需追加复验": "",
                "结果性质": "第一次结果（09:55原始检测单待补录）",
                "录入时间": "", "状态沿革": [],
                "备注说明": "第二瓶09:55检测已完成，有原始检测单YS-20261206-02但值尚未填进系统；10:10 A新判不合格",
            },
        )
        return {
            "ok": True,
            "message": "叙事场景已就绪：A（检定合格至10:00，10:10新判不合格）、B（持续合格）、第一瓶09:40已录、第二瓶09:55有单未录值",
            "entities": {
                "device_A": {"id": calib_a.get("id"), "检定单号": calib_a.get("检定单号"), "status": calib_a.get("status")},
                "device_B": {"id": calib_b.get("id"), "检定单号": calib_b.get("检定单号"), "status": calib_b.get("status")},
                "bottle_1": {"id": bottle1.get("id"), "样品编号": bottle1.get("样品编号"), "检测时间": bottle1.get("检测时间")},
                "bottle_2": {"id": bottle2.get("id"), "样品编号": bottle2.get("样品编号"), "检测时间": bottle2.get("检测时间"),
                             "原始检测单号": bottle2.get("原始检测单号")},
            },
            "created": {k: [r.get("id") for r in v] for k, v in created.items()},
        }

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    @staticmethod
    def _append_history(order: dict[str, Any], action: str, status: str, note: str = "") -> None:
        history = order.setdefault("状态沿革", [])
        if not isinstance(history, list):
            history = []
            order["状态沿革"] = history
        history.append({
            "时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "动作": action, "status": status, "说明": note,
        })
