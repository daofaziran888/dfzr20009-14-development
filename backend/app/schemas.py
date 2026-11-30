"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    expected_version: int | None = None


class BatchOpenPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    assessment_ids: list[int] = Field(default_factory=list)


class BatchSelection(BaseModel):
    assessment_id: int
    expected_version: int | None = None


class BatchSubmitPayload(BaseModel):
    # 空 selections 表示处理批次内全部学员；否则只处理勾选学员。
    selections: list[BatchSelection] = Field(default_factory=list)


class CorrectionPayload(BaseModel):
    new_score: Any
    reason: str | None = None
