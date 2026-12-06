"""设备复验 ↔ 水质录入联动的共享领域工具。

集中处理四件事，避免路由层出现业务判断：

1. 场景时间（``HH:MM`` / 完整日期时间）解析与“合格期窗口”判定；
2. 设备代号（A/B 或 WQ-A 等）在仪器校准记录中的模糊/精确识别；
3. 样品（第一瓶/第二瓶、样品编号）识别；
4. 跨模块字段别名归一，兼容不同调用方提交的命名。

所有函数都是纯函数或只读取传入的行集合，便于在事务内复用。
"""
from __future__ import annotations

import re
from datetime import datetime, date, time
from typing import Any, Iterable

# ---------------------------------------------------------------------------
# 时间解析与合格期窗口
# ---------------------------------------------------------------------------

_CLOCK_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*$")
_DT_RE = re.compile(
    r"^\s*(\d{4})[-/](\d{1,2})[-/](\d{1,2})[T\s]+"
    r"(\d{1,2}):(\d{2})(?::(\d{2}))?\s*$"
)
_DATE_RE = re.compile(r"^\s*(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s*$")


def parse_clock(value: Any) -> time | None:
    """解析 ``09:55`` / ``09:55:30`` 形式的时刻。"""
    if value is None:
        return None
    if isinstance(value, time):
        return value
    if isinstance(value, datetime):
        return value.time()
    text = str(value).strip()
    match = _CLOCK_RE.match(text)
    if not match:
        return None
    hour, minute, second = (int(match.group(i)) for i in (1, 2, 3))
    try:
        return time(hour, minute, second or 0)
    except ValueError:
        return None


def parse_dt(value: Any, *, base_date: date | None = None, end_of_day: bool = False) -> datetime | None:
    """把多种时间写法归一为 datetime。

    - 纯时刻（``09:55``）挂到 ``base_date``（默认今天）；
    - 纯日期默认取当日 00:00，``end_of_day=True`` 时取 23:59:59；
    - 完整日期时间按字面值解析。
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time(23, 59, 59) if end_of_day else time(0, 0))
    text = str(value).strip()
    if not text or text in {"--", "待定", "待确认"}:
        return None
    match = _DT_RE.match(text)
    if match:
        y = int(match.group(1))
        mo = int(match.group(2))
        d = int(match.group(3))
        h = int(match.group(4))
        mi = int(match.group(5))
        s = int(match.group(6) or 0)
        try:
            return datetime(y, mo, d, h, mi, s)
        except ValueError:
            return None
    match = _DATE_RE.match(text)
    if match:
        y, mo, d = int(match.group(1)), int(match.group(2)), int(match.group(3))
        try:
            return datetime(y, mo, d, 23, 59, 59) if end_of_day else datetime(y, mo, d)
        except ValueError:
            return None
    clock = parse_clock(text)
    if clock is not None:
        day = base_date or date.today()
        return datetime.combine(day, clock)
    # 最后兜底：交给 fromisoformat（支持 2026-12-06T09:55:00 等）
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def clock_label(value: Any) -> str:
    """返回 ``HH:MM`` 标签，无法解析时原样返回字符串。"""
    clock = parse_clock(value)
    if clock is not None:
        return f"{clock.hour:02d}:{clock.minute:02d}"
    dt = parse_dt(value)
    if dt is not None:
        return dt.strftime("%H:%M")
    return str(value or "")


def scenario_base_date(values: dict[str, Any] | None = None, raw: dict[str, Any] | None = None) -> date:
    """从载荷里的场景日期字段推断基准日，缺省用系统当天。"""
    for source in (values or {}, raw or {}):
        for key in ("场景日期", "业务日期", "基准日期", "date", "scene_date", "base_date"):
            candidate = source.get(key)
            dt = parse_dt(candidate)
            if dt is not None:
                return dt.date()
        now = source.get("now") or source.get("当前时间") or source.get("操作时间")
        dt = parse_dt(now)
        if dt is not None:
            return dt.date()
    return date.today()


def window_covers(
    test_time: Any,
    valid_from: Any = None,
    valid_until: Any = None,
    *,
    base_date: date | None = None,
) -> bool | None:
    """判断检测时刻是否落在合格期窗口内。

    返回 ``True/False``；若时间信息不足以判断，返回 ``None``（调用方走兜底）。
    纯时刻与完整时间混用时，以窗口起始日作为纯时刻的日期。
    """
    base = base_date or date.today()
    test_dt = parse_dt(test_time, base_date=base)
    start_dt = parse_dt(valid_from, base_date=base) if valid_from else None
    end_dt = parse_dt(valid_until, base_date=base, end_of_day=True) if valid_until else None

    # 纯时刻检测 + 完整窗口：把检测时刻挂到窗口起始日（没有起始则挂截止日）
    if test_dt is not None and parse_clock(test_time) is not None:
        anchor = (start_dt or end_dt).date() if (start_dt or end_dt) else base
        test_dt = datetime.combine(anchor, test_dt.time())
    if end_dt is not None and parse_clock(valid_until) is not None:
        end_dt = datetime.combine(test_dt.date() if test_dt else base, end_dt.time())
    if start_dt is not None and parse_clock(valid_from) is not None:
        start_dt = datetime.combine(test_dt.date() if test_dt else base, start_dt.time())

    if test_dt is None:
        return None
    if start_dt is not None and test_dt < start_dt:
        return False
    if end_dt is not None and test_dt > end_dt:
        return False
    return True


# ---------------------------------------------------------------------------
# 字段别名归一
# ---------------------------------------------------------------------------

# 规范键 -> 可能出现的别名（全部按小写/去空格比较）
FIELD_ALIASES: dict[str, list[str]] = {
    "batch_no": ["批次号", "复验批次号", "统一发起批次", "batch_no", "batch"],
    "order_no": ["复验单号", "复验单编号", "复检单号", "复检单编号", "recheck_no", "order_no", "recheck_order_no"],
    "device_code": ["设备代号", "设备标识", "设备简称", "设备码", "代号", "device_code", "code", "deviceKey"],
    "instrument_name": ["仪器名称", "设备名称", "instrument_name", "device_name"],
    "instrument_no": ["仪器编号", "设备编号", "仪器编码", "设备编码", "instrument_no", "device_id", "device_no"],
    "assignee": ["分派对象", "分派给", "承办组", "复验组", "复检组", "办理组", "assignee", "dispatch_to", "team"],
    "initiator": ["发起单位", "发起部门", "发起人", "发起方", "initiator", "created_by"],
    "initiated_at": ["发起时间", "发起时刻", "申请时间", "initiated_at", "created_at"],
    "dispatched_at": ["分派时间", "派单时间", "dispatched_at"],
    "device_status": ["设备检定状态", "设备状态", "检定状态", "当前检定状态", "device_status", "calib_status"],
    "evidence_no": ["检定证据号", "合格期证据号", "证据单号", "检定单号", "校准证书号", "证书编号", "evidence_no", "cert_no"],
    "valid_until": ["检定有效期至", "有效期至", "合格期至", "有效截止时间", "有效期截止", "检定截止时间", "valid_until", "expires_at", "valid_to"],
    "valid_from": ["检定有效期起", "有效期起", "合格期起", "检定生效时间", "valid_from", "valid_from_at"],
    "sample_key": ["样品键", "样品标识", "sample_key"],
    "sample_no": ["样品编号", "样品号", "瓶号", "样品瓶号", "bottle_no", "sample_no", "sample_code"],
    "sample_ref": ["关联水质记录", "关联水质id", "水质记录id", "water_quality_id", "sample_id", "quality_id"],
    "handling_no": ["办理号", "当前复验办理号", "复验办理号", "办理编号", "handling_no", "claim_no"],
    "handler": ["申领人", "办理人", "经办人", "申领组", "handler", "claimed_by", "operator"],
    "claimed_at": ["申领时间", "领取时间", "办理时间", "claimed_at", "claimed_at"],
    "conclusion": ["办理结论", "复验结论", "复检结论", "结论", "conclusion", "result_conclusion"],
    "disposition": ["处置方式", "处理方式", "接续方式", "disposition", "action_plan"],
    "retest_device_code": ["复测设备代号", "复测设备", "替代设备代号", "合格设备代号", "retest_device_code"],
    "retest_device_no": ["复测设备编号", "复测仪器编号", "retest_device_no"],
    "retest_continuation": ["复测接续记录", "复测接续", "实际复测接续", "retest_continuation"],
    "continue_entry": ["继续入口", "可继续入口", "录入入口", "continue_entry", "entry"],
    "formal_basis": ["正式结果依据", "正式结果采用证据", "合格期证据说明", "formal_basis"],
    "need_additional": ["需追加复验", "是否追加复验", "是否需要追加复验", "need_additional_recheck", "additional_recheck"],
    "synced_at": ["同步时间", "状态同步时间", "synced_at", "synced_at"],
    "sheet_no": ["原始检测单号", "原始检测单编号", "原始单号", "检测单号", "原始检测单", "sheet_no", "original_sheet_no"],
    "test_time": ["检测时间", "检测时刻", "测试时间", "采样检测时间", "化验时间", "test_time", "tested_at"],
    "calib_judged_at": ["判定时间", "新判时间", "不合格判定时间", "judged_at", "judgment_time"],
    "calib_result": ["校准结果", "检定结果", "判定结果", "calib_result"],
    "judgment": ["检测结论", "结果判定", "判定", "水质判定", "conclusion_quality"],
    "remark": ["备注说明", "备注", "remark", "note"],
}

# 反向索引：别名（小写） -> 规范键
_ALIAS_INDEX: dict[str, str] = {}
for _canonical, _aliases in FIELD_ALIASES.items():
    for _alias in _aliases:
        _ALIAS_INDEX[_alias.strip().casefold()] = _canonical


def normalize_payload(values: dict[str, Any] | None) -> dict[str, Any]:
    """把任意别名键的载荷归一为规范键；未识别的键原样保留。"""
    normalized: dict[str, Any] = {}
    if not values:
        return normalized
    for key, value in values.items():
        if key is None:
            continue
        canonical = _ALIAS_INDEX.get(str(key).strip().casefold())
        if canonical is not None:
            # 规范键已有非空值时不覆盖
            if normalized.get(canonical) in (None, "") and value not in (None, ""):
                normalized[canonical] = value
        else:
            normalized[str(key)] = value
    return normalized


def first_nonempty(*values: Any) -> Any:
    for value in values:
        if value is not None and str(value).strip() != "":
            return value
    return None


# ---------------------------------------------------------------------------
# 设备识别
# ---------------------------------------------------------------------------

DEVICE_ID_FIELDS = (
    "设备代号", "设备标识", "仪器编号", "设备编号", "仪器编码",
    # 水质样品上的“当时采样设备”留痕字段
    "采样设备代号", "采样设备编号",
)
DEVICE_NAME_FIELDS = ("仪器名称", "设备名称", "采样设备名称")
CALIB_STATUS_QUALIFIED = {"合格", "已合格", "检定合格", "校准合格", "合格（有效期内）", "合格(有效期内)"}
CALIB_STATUS_FAILED = {"不合格", "检定不合格", "校准不合格"}


def _row_identity_values(row: dict[str, Any], fields: Iterable[str]) -> list[str]:
    out: list[str] = []
    for field in fields:
        value = row.get(field)
        if value not in (None, ""):
            out.append(str(value).strip())
    return out


def match_device_row(row: dict[str, Any], key: Any) -> bool:
    """判断一条仪器校准记录是否指向 A/B 等设备标识。

    单字母代号（A/B）使用词边界与“X机/设备X/（X）”等模式，
    避免把 ``ADCP`` 这类名称误判成设备 A。
    """
    if key is None:
        return False
    needle = str(key).strip()
    if not needle:
        return False
    needle_cf = needle.casefold()

    for value in _row_identity_values(row, DEVICE_ID_FIELDS + DEVICE_NAME_FIELDS):
        if value.casefold() == needle_cf:
            return True

    if re.fullmatch(r"[A-Za-z0-9]{1,4}", needle):
        # 编号中的独立 token：WQ-A / INST-A01 / A-1 / A01
        token_pattern = re.compile(
            rf"(?:^|[-_/\s]){re.escape(needle)}(?=[-_/\s\d]|$)", re.IGNORECASE
        )
        for value in _row_identity_values(row, DEVICE_ID_FIELDS):
            if token_pattern.search(value):
                return True
        # 名称中的 A机 / 设备A / A设备 / （A） / (A)
        name_patterns = [
            re.compile(rf"{re.escape(needle)}\s*机", re.IGNORECASE),
            re.compile(rf"设备\s*{re.escape(needle)}", re.IGNORECASE),
            re.compile(rf"{re.escape(needle)}\s*设备", re.IGNORECASE),
            re.compile(rf"[（(]\s*{re.escape(needle)}\s*[）)]", re.IGNORECASE),
            re.compile(rf"^{re.escape(needle)}\s*[、,，:：]", re.IGNORECASE),
        ]
        for value in _row_identity_values(row, DEVICE_NAME_FIELDS):
            if any(pattern.search(value) for pattern in name_patterns):
                return True
    else:
        for value in _row_identity_values(row, DEVICE_ID_FIELDS + DEVICE_NAME_FIELDS):
            if needle_cf in value.casefold():
                return True
    return False


def find_device_rows(calib_rows: list[dict[str, Any]], key: Any) -> list[dict[str, Any]]:
    """返回匹配设备的校准记录，按 id 升序（调用方可自行取最新）。"""
    if isinstance(key, dict):
        key = (
            key.get("设备代号") or key.get("device_code") or key.get("仪器编号")
            or key.get("device_id") or key.get("id") or key.get("仪器名称")
        )
    if isinstance(key, int):
        direct = next((r for r in calib_rows if int(r.get("id", -1)) == key), None)
        return [direct] if direct else []
    return [r for r in calib_rows if match_device_row(r, key)]


def row_device_code(row: dict[str, Any]) -> str:
    return str(
        row.get("设备代号") or row.get("仪器编号") or row.get("设备编号")
        or row.get("仪器名称") or f"CALIB-{row.get('id')}"
    ).strip()


# ---------------------------------------------------------------------------
# 合格期证据
# ---------------------------------------------------------------------------

def evidence_from_calib(row: dict[str, Any], *, history: bool = False) -> dict[str, Any]:
    """从一条校准记录（或其状态沿革快照）提取合格期证据结构。"""
    status = str(row.get("status") or row.get("设备检定状态") or "").strip()
    return {
        "evidence_no": str(
            row.get("检定单号") or row.get("校准证书号") or row.get("证书编号")
            or (f"CALIB-{row.get('id')}" if row.get("id") is not None else "")
        ).strip(),
        "calib_id": row.get("id"),
        "device_code": row.get("设备代号") or row.get("仪器编号") or row.get("设备编号") or "",
        "instrument_no": row.get("仪器编号") or row.get("设备编号") or "",
        "instrument_name": row.get("仪器名称") or row.get("设备名称") or "",
        "status": status,
        "qualified": status in CALIB_STATUS_QUALIFIED,
        "valid_from": row.get("检定有效期起") or row.get("有效期起") or "",
        "valid_until": row.get("检定有效期至") or row.get("有效期至") or row.get("有效截止时间") or "",
        "judged_at": row.get("判定时间") or row.get("检定时间") or row.get("校准日期") or row.get("发起时间") or "",
        "source": "状态沿革快照" if history else "仪器校准记录",
    }


def iter_evidence(calib_row: dict[str, Any]) -> list[dict[str, Any]]:
    """一条校准记录可能当前已改判，但 ``状态沿革`` 里保留了历史合格证据。"""
    evidences = [evidence_from_calib(calib_row)]
    history = calib_row.get("状态沿革") or calib_row.get("证据沿革") or []
    if isinstance(history, list):
        for snap in history:
            if isinstance(snap, dict):
                merged = dict(snap)
                merged.setdefault("id", calib_row.get("id"))
                evidences.append(evidence_from_calib(merged, history=True))
    return evidences


def select_qualified_evidence(
    calib_rows: list[dict[str, Any]],
    device_key: Any,
    test_time: Any = None,
    *,
    base_date: date | None = None,
    explicit_evidence_no: str | None = None,
) -> dict[str, Any] | None:
    """为某次检测选择“当时有效的合格期证据”。

    选择优先级：
    1. 显式指定的证据单号（且属于该设备）；
    2. 合格状态且时间窗覆盖检测时刻的证据（优先检测时间更晚/记录更新者）；
    3. 该设备最新一条合格证据（时间信息缺失时的兜底）。
    """
    matches = find_device_rows(calib_rows, device_key)
    candidates: list[dict[str, Any]] = []
    for row in matches:
        for ev in iter_evidence(row):
            if not ev["qualified"]:
                continue
            covers = window_covers(
                test_time, ev["valid_from"], ev["valid_until"], base_date=base_date
            ) if test_time not in (None, "") else None
            ev["_covers"] = covers
            ev["_row_id"] = int(row.get("id", 0) or 0)
            if explicit_evidence_no and str(explicit_evidence_no) != "":
                if ev["evidence_no"] == str(explicit_evidence_no):
                    ev["window_covers"] = covers
                    return {k: v for k, v in ev.items() if not k.startswith("_")}
            candidates.append(ev)

    if not candidates:
        # 显式证据号可能在任意记录的沿革里
        if explicit_evidence_no:
            for row in calib_rows:
                for ev in iter_evidence(row):
                    if ev["evidence_no"] == str(explicit_evidence_no):
                        covers = window_covers(
                            test_time, ev["valid_from"], ev["valid_until"], base_date=base_date
                        ) if test_time not in (None, "") else None
                        ev["window_covers"] = covers
                        return ev
        return None

    covering = [ev for ev in candidates if ev["_covers"] is True]
    if covering:
        covering.sort(key=lambda ev: (str(ev["judged_at"]), ev["_row_id"]), reverse=True)
        chosen = dict(covering[0])
        chosen["window_covers"] = True
        return {k: v for k, v in chosen.items() if not k.startswith("_")}

    # 时间窗不覆盖（或无法判定）：若检测时间晚于截止时间，说明该证据不能支撑本次检测
    judged = [ev for ev in candidates if ev["_covers"] is not False]
    pool = judged or candidates
    pool.sort(key=lambda ev: (str(ev["valid_until"]), str(ev["judged_at"]), ev["_row_id"]), reverse=True)
    chosen = dict(pool[0])
    chosen["window_covers"] = chosen.get("_covers")
    chosen["_window_uncertain"] = any(ev["_covers"] is None for ev in candidates)
    return {k: v for k, v in chosen.items() if not k.startswith("_")}


def latest_device_status(calib_rows: list[dict[str, Any]], device_key: Any) -> dict[str, Any] | None:
    """返回设备最新一条校准记录（按 id）的状态快照。"""
    matches = find_device_rows(calib_rows, device_key)
    if not matches:
        return None
    row = max(matches, key=lambda r: int(r.get("id", 0) or 0))
    return evidence_from_calib(row)


# ---------------------------------------------------------------------------
# 样品（瓶）识别
# ---------------------------------------------------------------------------

BOTTLE_CN = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
SAMPLE_KEY_FIELDS = ("样品编号", "样品号", "瓶号", "样品瓶号", "样品标识", "采样编号")
RESULT_VALUE_FIELDS = ("pH值", "溶解氧", "氨氮", "水温", "浊度", "高锰酸盐指数", "总磷", "总氮")


def bottle_variants(key: Any) -> set[str]:
    """把“第二瓶 / 2 / 瓶2 / BOTTLE-02”归一为一组可匹配文本。"""
    if key is None:
        return set()
    text = str(key).strip()
    if not text:
        return set()
    variants = {text, text.casefold()}
    match = re.search(r"第?\s*([0-9]+|[一二两三四五六七八九十])\s*瓶?", text)
    if match:
        token = match.group(1)
        number = int(token) if token.isdigit() else BOTTLE_CN.get(token)
        if number is not None:
            variants.update({
                f"第{number}瓶", f"第{_cn(number)}瓶", str(number), f"瓶{number}",
                f"瓶 {number}", f"BOTTLE-{number:02d}", f"BOTTLE-{number}",
                f"SP-{number:02d}", f"SP-{number}", f"SAMPLE-{number:02d}",
                f"第二瓶" if number == 2 else f"第{_cn(number)}瓶",
            })
    return variants


def _cn(number: int) -> str:
    digits = "零一二三四五六七八九十"
    if number <= 10:
        return digits[number]
    if number < 20:
        return "十" + (digits[number - 10] if number > 10 else "")
    tens, ones = divmod(number, 10)
    return digits[tens] + "十" + (digits[ones] if ones else "")


def match_sample_row(row: dict[str, Any], key: Any) -> bool:
    if key is None or str(key).strip() == "":
        return False
    if isinstance(key, int) and int(row.get("id", -1)) == key:
        return True
    variants = bottle_variants(key)
    raw = str(key).strip().casefold()
    if raw and int_or_none(row.get("id")) == int_or_none(key):
        return True
    for field in SAMPLE_KEY_FIELDS + ("备注说明",):
        value = row.get(field)
        if value in (None, ""):
            continue
        text = str(value)
        if text.strip().casefold() in {v.casefold() for v in variants}:
            return True
        for variant in variants:
            if len(variant) >= 2 and variant in text:
                return True
    return False


def int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def find_sample_rows(wq_rows: list[dict[str, Any]], key: Any) -> list[dict[str, Any]]:
    if isinstance(key, dict):
        key = (
            key.get("sample_id") or key.get("water_quality_id") or key.get("id")
            or key.get("样品编号") or key.get("sample_no") or key.get("瓶号")
        )
    if isinstance(key, int):
        direct = next((r for r in wq_rows if int(r.get("id", -1)) == key), None)
        return [direct] if direct else []
    direct_id = int_or_none(key)
    if direct_id is not None:
        direct = next((r for r in wq_rows if int(r.get("id", -1)) == direct_id), None)
        if direct:
            return [direct]
    return [r for r in wq_rows if match_sample_row(r, key)]


def sample_has_result(row: dict[str, Any]) -> bool:
    """样品是否已录入检测结果值（任一指标非空即视为已填）。"""
    return any(str(row.get(field) or "").strip() for field in RESULT_VALUE_FIELDS)


def sample_display(row: dict[str, Any]) -> str:
    return str(
        row.get("样品编号") or row.get("瓶号") or row.get("采样断面")
        or f"水质记录#{row.get('id')}"
    ).strip()


# ---------------------------------------------------------------------------
# 编号生成
# ---------------------------------------------------------------------------

def compact_now(value: Any = None) -> str:
    dt = parse_dt(value) if value else None
    dt = dt or datetime.now()
    return dt.strftime("%Y%m%d%H%M%S")


def next_seq(existing: Iterable[str], prefix: str) -> int:
    """从已有编号里解析 ``prefix-数字`` 的最大序号。"""
    pattern = re.compile(re.escape(prefix) + r"[-_]?(\d+)$")
    best = 0
    for code in existing:
        if not code:
            continue
        match = pattern.search(str(code))
        if match:
            best = max(best, int(match.group(1)))
    return best + 1
