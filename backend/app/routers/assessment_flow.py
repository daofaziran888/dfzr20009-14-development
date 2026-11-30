"""考评批次与进阶指导专用流程接口。

放在通用资源路由之前注册，避免被 ``/api/{module}/{entry_id}`` 动态路径抢先匹配。
路由层只做参数转发，全部业务判断位于 services。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.schemas import (
    ActionResult,
    BatchOpenPayload,
    BatchSubmitPayload,
    CorrectionPayload,
)
from app.services import service_for
from app.services.apprentice import ApprenticeService
from app.services.assessment import AssessmentService
from app.services.assessment_batch import AssessmentBatchService
from app.store import store

router = APIRouter(prefix="/api", tags=["考评批次与进阶指导"])


def batch_service() -> AssessmentBatchService:
    service = service_for("assessment_batch")
    assert isinstance(service, AssessmentBatchService)
    return service


def assessment_service() -> AssessmentService:
    service = service_for("assessment")
    assert isinstance(service, AssessmentService)
    return service


def apprentice_service() -> ApprenticeService:
    service = service_for("apprentice")
    assert isinstance(service, ApprenticeService)
    return service


# ----------------------------------------------------------------------
# 考评批次：多选同场学员、一次提交、逐条回执
# ----------------------------------------------------------------------
@router.post("/assessment/batches")
def open_batch(payload: BatchOpenPayload) -> dict[str, Any]:
    service = batch_service()
    batch, errors = service.open_batch(payload.values, payload.assessment_ids)
    if errors:
        return {"ok": False, "message": "；".join(errors), "batch": None, "receipts": []}
    return {"ok": True, "message": f"考评批次 {batch['批次编号']} 已开启，共 {len(batch['items'])} 名学员",
            "batch": batch, "receipts": service.get_receipts(batch["id"])}


@router.get("/assessment/batches/{batch_id}/receipts")
def get_batch_receipts(batch_id: int) -> dict[str, Any]:
    service = batch_service()
    batch = service.get_entry(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail=f"考评批次 {batch_id} 不存在或已归档")
    return {"ok": True, "batch_id": batch_id, "batch_status": batch.get("status"),
            "receipts": service.get_receipts(batch_id)}


@router.post("/assessment/batches/{batch_id}/submit")
def submit_batch(batch_id: int, payload: BatchSubmitPayload) -> dict[str, Any]:
    service = batch_service()
    selections = [item.model_dump() for item in payload.selections]
    batch, message, receipts, ok = service.submit_batch(batch_id, selections or None)
    if batch is None:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": ok, "message": message, "batch": batch, "receipts": receipts}


@router.post("/assessment/batches/{batch_id}/retry")
def retry_batch(batch_id: int, payload: BatchSubmitPayload) -> dict[str, Any]:
    service = batch_service()
    selections = [item.model_dump() for item in payload.selections]
    batch, message, receipts, ok = service.retry_batch(batch_id, selections or None)
    if batch is None:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": ok, "message": message, "batch": batch, "receipts": receipts}


# ----------------------------------------------------------------------
# 评分更正：保留送审原分，抬升版本，作废旧在途确认
# ----------------------------------------------------------------------
@router.post("/assessment/{entry_id}/correction", response_model=ActionResult)
def correct_score(entry_id: int, payload: CorrectionPayload) -> ActionResult:
    service = assessment_service()
    with store.edit("assessment"):
        entry, message = service.correct_score(entry_id, payload.new_score, reason=payload.reason or "")
    if entry is None:
        return ActionResult(ok=False, message=message)
    with store.edit("assessment_batch"):
        batch_service().sync_correction(
            entry_id, int(entry["score_version"]), int(entry["送审原分"])
        )
    return ActionResult(ok=True, message=message, entry=entry)


# ----------------------------------------------------------------------
# 授徒记录：老师确认进阶指导，只承认已确认且达线的考评
# ----------------------------------------------------------------------
@router.get("/apprentice/{entry_id}/advancement-eligibility")
def advancement_eligibility(entry_id: int) -> dict[str, Any]:
    service = apprentice_service()
    if service.get_entry(entry_id) is None:
        raise HTTPException(status_code=404, detail=f"授徒档案 {entry_id} 不存在或已归档")
    result = service.advancement_eligibility(entry_id)
    return {"ok": True, **result}
