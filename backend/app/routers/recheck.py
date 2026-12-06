"""设备复验单与水质录入联动的专用接口。

通用资源路由（``/api/{module}`` 与 ``/api/{module}/{id}/actions``）已经覆盖
复验单的登记和动作；本路由提供场景化的编排端点，路径在资源动态路由之前注册：

* ``POST /api/recheck/batch-initiate``  多设备统一发起、逐台分派；
* ``POST /api/device_recheck/{id}/claim|submit|complete|sync`` 办理流转；
* ``POST /api/water_quality/{id}/submit-sheet`` 原始检测单补报（复验感知）；
* ``GET  /api/water_quality/{id}/formal-evidence`` 水质页面三问核查；
* ``GET  /api/recheck/review`` 同一核查的复验视角；
* ``POST /api/recheck/scenario/bootstrap`` 幂等准备叙事场景数据。

所有端点同时保留中英文/别名路径，便于不同调用方接入。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException

from app.services import service_for
from app.services.device_recheck import DeviceRecheckService
from app.services.water_quality import WaterQualityService
from app.store import store

router = APIRouter(prefix="/api", tags=["设备复验联动"])

recheck_service: DeviceRecheckService = service_for("device_recheck")  # type: ignore[assignment]
water_service: WaterQualityService = WaterQualityService()


def _ok(payload: dict[str, Any], message: str | None = None) -> dict[str, Any]:
    payload = dict(payload)
    payload["ok"] = True
    if message:
        payload.setdefault("message", message)
    return payload


# ---------------------------------------------------------------------------
# 批量发起 / 逐台分派
# ---------------------------------------------------------------------------

@router.post("/recheck/batch-initiate")
@router.post("/recheck/initiate")
@router.post("/recheck/batch")
@router.post("/recheck/发起复验")
@router.post("/device_recheck/batch-initiate")
@router.post("/device_recheck/initiate")
@router.post("/recheck_order/batch-initiate")
@router.post("/recheck_order/initiate")
@router.post("/reinspection/initiate")
@router.post("/reinspection_order/initiate")
@router.post("/device_reinspection/initiate")
@router.post("/instrument_recheck/initiate")
@router.post("/reverify/initiate")
def batch_initiate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    devices = payload.get("devices") or payload.get("device_codes") or payload.get("device_keys") \
        or payload.get("设备列表") or payload.get("设备代号列表") or payload.get("items")
    result = recheck_service.initiate_batch(devices=devices, values=payload)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "复验发起失败"))
    return result


# ---------------------------------------------------------------------------
# 复验单办理流转（专用路径，等价于通用 actions 但支持结构化 values）
# ---------------------------------------------------------------------------

@router.post("/device_recheck/{order_id}/claim")
@router.post("/recheck/orders/{order_id}/claim")
@router.post("/recheck/{order_id}/claim")
def claim_handling(order_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    entry, message = recheck_service.claim_handling(order_id, payload)
    if entry is None:
        raise HTTPException(status_code=409, detail=message)
    return {"ok": True, "message": message, "entry": entry, "order": entry}


@router.post("/device_recheck/{order_id}/submit")
@router.post("/recheck/orders/{order_id}/submit")
def submit_handling(order_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    entry, message = recheck_service.submit_handling(order_id, payload)
    if entry is None:
        raise HTTPException(status_code=409, detail=message)
    return {"ok": True, "message": message, "entry": entry, "order": entry}


@router.post("/device_recheck/{order_id}/complete")
@router.post("/recheck/orders/{order_id}/complete")
def complete_order(order_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    entry, message = recheck_service.complete_order(order_id, payload)
    if entry is None:
        raise HTTPException(status_code=409, detail=message)
    return {"ok": True, "message": message, "entry": entry, "order": entry}


@router.post("/device_recheck/{order_id}/sync")
@router.post("/recheck/orders/{order_id}/sync")
def sync_order(order_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    entry, message = recheck_service.sync_order(order_id, payload)
    if entry is None:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": True, "message": message, "entry": entry, "order": entry}


@router.post("/device_recheck/{order_id}/handle")
@router.post("/recheck/orders/{order_id}/handle")
def handle_order(order_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """一次完成“申领办理号 + 提交当前复验办理”。"""
    claim_entry, claim_message = recheck_service.claim_handling(order_id, payload)
    if claim_entry is None:
        raise HTTPException(status_code=409, detail=claim_message)
    submit_entry, submit_message = recheck_service.submit_handling(order_id, payload)
    if submit_entry is None:
        raise HTTPException(status_code=409, detail=submit_message)
    return {
        "ok": True,
        "message": f"{claim_message}；{submit_message}",
        "claim": claim_entry,
        "entry": submit_entry,
        "order": submit_entry,
    }


# ---------------------------------------------------------------------------
# 水质原始检测单补报（复验感知录入）
# ---------------------------------------------------------------------------

@router.post("/water_quality/{sample_id}/submit-sheet")
@router.post("/water_quality/{sample_id}/original-sheet")
@router.post("/water_quality/{sample_id}/补报原始结果")
def submit_original_sheet(sample_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    entry, message = water_service.submit_original_sheet(entry_id=sample_id, values=payload)
    if entry is None:
        raise HTTPException(status_code=404, detail=message)
    decision = getattr(water_service, "last_decision", None)
    return {"ok": True, "message": message, "entry": entry, "decision": decision}


@router.post("/water_quality/entry")
@router.post("/water_quality/补报原始结果")
def water_entry(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """不依赖已知记录 id 的录入入口：按样品编号/瓶号定位或新建样品。"""
    sample_id = payload.get("sample_id") or payload.get("water_quality_id")
    sample_id = int(sample_id) if str(sample_id or "").isdigit() else None
    sample_key = payload.get("sample_no") or payload.get("样品编号") or payload.get("瓶号")
    entry, message = water_service.submit_original_sheet(
        entry_id=sample_id, values=payload, sample_key=sample_key,
    )
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    decision = getattr(water_service, "last_decision", None)
    return {"ok": True, "message": message, "entry": entry, "decision": decision}


# ---------------------------------------------------------------------------
# 水质页面三问核查：哪份合格期证据 / 哪个入口可继续 / 是否追加复验
# ---------------------------------------------------------------------------

@router.get("/water_quality/{sample_id}/formal-evidence")
@router.get("/water_quality/{sample_id}/formal-result")
@router.get("/water_quality/{sample_id}/entry-decision")
def water_formal_evidence(sample_id: int) -> dict[str, Any]:
    return water_service.formal_review(sample_id=sample_id)


@router.get("/recheck/review")
@router.get("/device_recheck/review")
@router.get("/recheck_order/review")
def recheck_review(
    sample_id: int | None = None,
    sample: str | None = None,
    order_id: int | None = None,
) -> dict[str, Any]:
    review = water_service.formal_review(
        sample_id=sample_id, sample_key=sample, order_id=order_id,
    )
    if not review.get("ok"):
        raise HTTPException(status_code=404, detail=review.get("message", "核查对象不存在"))
    if order_id is None and review.get("recheck_order"):
        order_id = review["recheck_order"].get("id")
    orders = store.rows("device_recheck")
    review["recheck_orders"] = orders
    review["order"] = next((o for o in orders if o.get("id") == order_id), review.get("recheck_order"))
    return review


@router.get("/recheck/orders")
def list_recheck_orders() -> dict[str, Any]:
    orders = store.rows("device_recheck")
    return {"ok": True, "items": orders, "total": len(orders)}


# ---------------------------------------------------------------------------
# 叙事场景一键就绪（幂等）
# ---------------------------------------------------------------------------

@router.post("/recheck/scenario/bootstrap")
@router.post("/recheck/scenario/setup")
def scenario_bootstrap() -> dict[str, Any]:
    return recheck_service.bootstrap_scenario()
