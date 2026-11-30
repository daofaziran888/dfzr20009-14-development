"""考评批次领域服务：同场学员多选、一次提交、逐条回执。

一个批次对应一场考核（``考核场次``），每个参评学员在批次内持有一条回执台账：
- 批次提交按学员逐条处理，每条考评独立事务，前一条已落账的回执不会因后续冲突回滚；
- 已确认学员再次提交只回执 ``already_confirmed``，确认结果不重复生效；
- 批次重试只接着处理未办结学员，全部办结后批次置为「已办结」；
- 评分更正会抬升 ``score_version``，携带旧版本的在途确认回执为 ``conflict``。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.assessment import AssessmentService
from app.services.base import BaseModuleService
from app.store import store


class AssessmentBatchService(BaseModuleService):
    MODULE = "assessment_batch"
    ENTITY = "考评批次"
    OPERATION_TERM = "批量确认考评"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "批次编号", "考核场次", "考核项目", "考评日期", "负责人",
        "登记编号", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["考核场次", "考核项目"]
    # 批次自身状态：待确认（批次开启/有未办结学员）→ 已办结 / 已撤回
    STATUS_ORDER = ["待确认", "已办结", "已撤回"]
    ACTION_RULES = {"撤回批次": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回批次"]

    def __init__(self) -> None:
        self.assessments = AssessmentService()

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 批次必须通过多选同场学员的开批入口创建，禁止无回执台账的空批次。
        return None, ["考评批次须在考核评估页勾选同场学员后通过「开启批次并核对回执」建立"]

    # ------------------------------------------------------------------
    # 批次开启：多选同场学员，快照评分版本
    # ------------------------------------------------------------------
    def open_batch(
        self, values: dict[str, Any], assessment_ids: list[int]
    ) -> tuple[dict[str, Any] | None, list[str]]:
        if not assessment_ids:
            return None, ["请至少勾选一名同场学员"]
        session_no = str(values.get("考核场次") or "").strip()
        if not session_no:
            return None, ["缺少考核场次，无法成批"]

        rows = store.rows(self.MODULE)
        clash = next(
            (r for r in rows
             if r.get("考核场次") == session_no and r.get("status") == "待确认"),
            None,
        )
        if clash is not None:
            return None, [f"考核场次 {session_no} 已有在办批次 {clash.get('批次编号')}，请在原批次续办"]

        items: list[dict[str, Any]] = []
        project = ""
        assess_date = ""
        owner = values.get("负责人") or ""
        seen: set[int] = set()
        for raw_id in assessment_ids:
            aid = int(raw_id)
            if aid in seen:
                continue
            seen.add(aid)
            assessment = store.find("assessment", aid)
            if assessment is None:
                return None, [f"考核记录 {aid} 不存在，不能纳入批次"]
            if not assessment.get("考核场次"):
                return None, [f"考核记录 {aid} 缺少考核场次，不能并入批次 {session_no}"]
            if assessment["考核场次"] != session_no:
                return None, [
                    f"考核记录 {aid} 属于场次 {assessment['考核场次']}，与批次场次 {session_no} 不一致"
                ]
            apprentice = store.find("apprentice", assessment.get("apprentice_id"))
            if apprentice is None or apprentice.get("status") != "已确认":
                return None, [f"学员 {assessment.get('参评学员', '')} 学徒档案未确认，不能参评"]
            project = project or assessment.get("考核项目", "")
            assess_date = assess_date or assessment.get("考评日期", "")
            owner = owner or assessment.get("负责人", "")
            confirmed = assessment.get("status") == "已确认"
            items.append({
                "assessment_id": aid,
                "apprentice_id": assessment.get("apprentice_id"),
                "参评学员": assessment.get("参评学员", ""),
                "送审原分": assessment.get("送审原分"),
                "确认分数": assessment.get("确认分数"),
                "score_version": int(assessment.get("score_version", 1)),
                "receipt_state": "已确认" if confirmed else "待确认",
                "message": "开启批次前已确认，随批附回执" if confirmed else "待批量确认",
                "attempts": [],
            })

        with store.edit(self.MODULE):
            batch_rows = store.rows(self.MODULE)
            batch_id = max((int(r.get("id", 0)) for r in batch_rows), default=0) + 1
            batch = {
                "id": batch_id,
                "status": "待确认",
                "pending": True,
                "abnormal": False,
                "批次编号": values.get("批次编号") or f"BATCH-{session_no}",
                "考核场次": session_no,
                "考核项目": values.get("考核项目") or project,
                "考评日期": values.get("考评日期") or assess_date,
                "负责人": owner,
                "登记编号": values.get("登记编号") or f"ASB-{batch_id:04d}",
                "生效版本": values.get("生效版本") or "v1.0",
                "备注说明": values.get("备注说明") or "",
                "items": items,
            }
            batch_rows.append(batch)
        return batch, []

    # ------------------------------------------------------------------
    # 批量提交 / 重试
    # ------------------------------------------------------------------
    def submit_batch(
        self, batch_id: int, selections: list[dict[str, Any]] | None = None
    ) -> tuple[dict[str, Any] | None, str, list[dict[str, Any]], bool]:
        return self._process(batch_id, selections, allow_finished=True)

    def retry_batch(
        self, batch_id: int, selections: list[dict[str, Any]] | None = None
    ) -> tuple[dict[str, Any] | None, str, list[dict[str, Any]], bool]:
        # 重试语义：只接着处理没办结的学员。
        return self._process(batch_id, selections, allow_finished=False)

    def _process(
        self,
        batch_id: int,
        selections: list[dict[str, Any]] | None,
        *,
        allow_finished: bool,
    ) -> tuple[dict[str, Any] | None, str, list[dict[str, Any]], bool]:
        batch = store.find(self.MODULE, batch_id)
        if batch is None:
            return None, f"{self.ENTITY} {batch_id} 不存在或已归档", [], False
        if batch.get("status") == "已撤回":
            return None, f"{self.ENTITY} {batch_id} 已撤回，不能继续提交", [], False

        items_by_id = {int(item["assessment_id"]): item for item in batch["items"]}
        if selections:
            # 同一学员可携带多个版本的在途确认，逐条保留，不去重。
            targets: list[tuple[dict[str, Any], Any]] = []
            for sel in selections:
                aid = int(sel["assessment_id"])
                item = items_by_id.get(aid)
                if item is None:
                    return None, f"考核记录 {aid} 不属于批次 {batch.get('批次编号')}", [], False
                targets.append((item, sel.get("expected_version")))
        else:
            targets = [(item, None) for item in batch["items"]]
        if not targets:
            return batch, "本次没有勾选任何学员考评", [], True

        if batch.get("status") == "已办结" and not allow_finished:
            return batch, "批次已办结，重试只处理未办结学员；本批没有未办结学员", [], True

        receipts: list[dict[str, Any]] = []
        ok_overall = True
        for item, expected_version in targets:
            # 逐条独立事务：单个学员的回执落账后，不被后续学员的冲突回滚。
            receipt = self._process_item(batch_id, item, expected_version)
            receipts.append(receipt)
            if receipt["receipt_state"] == "conflict":
                ok_overall = False

        with store.edit(self.MODULE):
            latest = store.find(self.MODULE, batch_id)
            unfinished = [i for i in latest["items"] if i["receipt_state"] != "已确认"]
            if not unfinished:
                latest["status"] = "已办结"
                latest["pending"] = False
            else:
                latest["status"] = "待确认"
                latest["pending"] = True
            batch = latest

        if not receipts:
            return batch, "本次提交未产生回执", receipts, True
        confirmed = sum(1 for r in receipts if r["receipt_state"] == "confirmed")
        skipped = sum(1 for r in receipts if r["receipt_state"] == "already_confirmed")
        conflicts = sum(1 for r in receipts if r["receipt_state"] == "conflict")
        message = (
            f"批量提交完成：新确认 {confirmed} 条，幂等跳过已确认 {skipped} 条，"
            f"版本冲突 {conflicts} 条；逐条回执见 receipts"
        )
        return batch, message, receipts, ok_overall

    def _process_item(
        self, batch_id: int, item: dict[str, Any], expected_version: Any
    ) -> dict[str, Any]:
        assessment_id = int(item["assessment_id"])
        version = None if expected_version is None else int(expected_version)

        # 已办结学员：只补回执，不重复生效。
        if item.get("receipt_state") == "已确认":
            receipt = self._receipt(
                item, "already_confirmed",
                f"学员 {item['参评学员']} 的考评已确认，重复提交幂等跳过，未重复生效",
            )
        else:
            with store.edit("assessment"):
                _entry, msg, state = self.assessments.confirm_assessment(
                    assessment_id, expected_version=version
                )
            receipt = self._receipt(item, state, msg)

        with store.edit(self.MODULE):
            latest_batch = store.find(self.MODULE, batch_id)
            latest_item = next(
                i for i in latest_batch["items"] if i["assessment_id"] == assessment_id
            )
            latest_item["attempts"].append(receipt)
            if receipt["receipt_state"] == "confirmed":
                latest_item["receipt_state"] = "已确认"
                latest_item["确认分数"] = receipt["确认分数"]
            elif receipt["receipt_state"] == "conflict":
                latest_item["receipt_state"] = "冲突"
                latest = store.find("assessment", assessment_id)
                if latest is not None:
                    latest_item["score_version"] = int(latest.get("score_version", 1))
                    latest_item["送审原分"] = latest.get("送审原分")
            # already_confirmed / corrected 不改办结状态
        return receipt

    @staticmethod
    def _receipt(item: dict[str, Any], state: str, message: str) -> dict[str, Any]:
        assessment = store.find("assessment", item["assessment_id"])
        return {
            "assessment_id": item["assessment_id"],
            "apprentice_id": item.get("apprentice_id"),
            "参评学员": item.get("参评学员", ""),
            "考核场次": assessment.get("考核场次", "") if assessment else "",
            "receipt_state": state,
            "送审原分": assessment.get("送审原分") if assessment else item.get("送审原分"),
            "确认分数": assessment.get("确认分数") if assessment else item.get("确认分数"),
            "score_version": int(assessment.get("score_version", 1)) if assessment else item.get("score_version"),
            "message": message,
            "回执时间": datetime.now().isoformat(timespec="seconds"),
        }

    # ------------------------------------------------------------------
    # 评分更正在批次台账上的联动
    # ------------------------------------------------------------------
    def sync_correction(self, assessment_id: int, new_version: int, new_score: int) -> None:
        """考评评分更正后，把在办批次里该学员的旧在途确认标记作废。"""
        for batch in store.rows(self.MODULE):
            if batch.get("status") != "待确认":
                continue
            for item in batch.get("items", []):
                if item.get("assessment_id") != assessment_id or item.get("receipt_state") == "已确认":
                    continue
                item["score_version"] = new_version
                item["送审原分"] = new_score
                item["attempts"].append({
                    "assessment_id": assessment_id,
                    "apprentice_id": item.get("apprentice_id"),
                    "参评学员": item.get("参评学员", ""),
                    "receipt_state": "corrected",
                    "送审原分": new_score,
                    "确认分数": None,
                    "score_version": new_version,
                    "message": f"监考席更正评分为 {new_score} 分（v{new_version}），旧在途确认随即作废",
                    "回执时间": datetime.now().isoformat(timespec="seconds"),
                })

    def get_receipts(self, batch_id: int) -> list[dict[str, Any]]:
        batch = store.find(self.MODULE, batch_id)
        if batch is None:
            return []
        return [
            {
                "assessment_id": item.get("assessment_id"),
                "apprentice_id": item.get("apprentice_id"),
                "参评学员": item.get("参评学员"),
                "receipt_state": item.get("receipt_state"),
                "送审原分": item.get("送审原分"),
                "确认分数": item.get("确认分数"),
                "score_version": item.get("score_version"),
                "message": item.get("message"),
                "attempts": item.get("attempts", []),
            }
            for item in batch.get("items", [])
        ]

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["open_batches"] = sum(1 for r in rows if r.get("status") == "待确认")
        base["finished_batches"] = sum(1 for r in rows if r.get("status") == "已办结")
        return base
