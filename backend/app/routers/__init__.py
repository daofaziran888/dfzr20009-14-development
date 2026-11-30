"""业务路由汇总：流程路由先行注册，通用资源路由兜底。"""
from __future__ import annotations

from app.routers import assessment_flow, resource

# assessment_flow 含 /api/assessment/batches 等固定路径，须在动态资源路由之前。
ROUTERS = [assessment_flow, resource]
