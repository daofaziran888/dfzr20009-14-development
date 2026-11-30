"""考核评估领域服务。

支持同一场考核下的逐条考评回执：
- 考评记录带「考核场次」与评分版本 ``score_version``；
- 确认考评幂等，已确认结果不会重复生效；
- 更正评分保留送审原分并抬升版本；若记录已确认，则留痕后重新打开为待确认，
  新评分须重新确认才会成为实际确认分，绝不静默覆盖已确认结果；
- 已确认结果是后续授徒进阶处理唯一可用的依据，待确认评分不会外泄为有效结果。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 进入下一阶段（进阶指导）的分数线，仅统计已确认考评。
ADVANCE_SCORE_THRESHOLD = 90
# 考评通过线，用于 result 字段联动。
PASS_SCORE_THRESHOLD = 60


def _coerce_score(value: Any) -> int | None:
    """从数字或「优秀(93分)」一类文本中解析分数。"""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value)
    digits = "".join(ch for ch in text if ch.isdigit())
    return int(digits) if digits else None


class AssessmentService(BaseModuleService):
    MODULE = "assessment"
    ENTITY = "考核记录"
    OPERATION_TERM = "确认考评"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "考核项目", "参评学员", "评分结果", "考评日期", "登记编号", "负责人",
        "生效版本", "备注说明", "考核场次", "送审原分", "确认分数",
    ]
    REQUIRED_FIELDS = ["考核项目", "参评学员", "评分结果"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认考评": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 校验参评学员是否存在且已确认
        apprentice_id = values.get("apprentice_id")
        if apprentice_id is not None:
            aid = int(apprentice_id) if not isinstance(apprentice_id, int) else apprentice_id
            apprentice = store.find("apprentice", aid)
            if apprentice is None:
                return None, [f"参评学员ID {apprentice_id} 不存在"]
            if apprentice.get("status") != "已确认":
                return None, [f"参评学员 {apprentice.get('学员姓名', '')} 状态为 {apprentice.get('status', '')}，须先确认学徒"]
            # 自动填充学员姓名
            values["参评学员"] = apprentice.get("学员姓名", values.get("参评学员", ""))

        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        # 评分版本与送审原分：同场次更正时版本递增，原分始终保留。
        score = _coerce_score(entry.get("评分结果"))
        entry["送审原分"] = score
        entry["确认分数"] = None
        entry["score_version"] = 1
        entry.setdefault("考核场次", "")
        entry.setdefault("更正记录", [])
        return entry, []

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "确认考评":
            entry, message, _state = self.confirm_assessment(entry_id)
            return entry, message
        return super()._run_action(entry_id, action)

    # ------------------------------------------------------------------
    # 确认与更正
    # ------------------------------------------------------------------
    def confirm_assessment(
        self, entry_id: int, *, expected_version: int | None = None
    ) -> tuple[dict[str, Any] | None, str, str]:
        """确认单条考评，返回 (记录, 说明, 回执状态)。

        回执状态：``confirmed`` 本次生效；``already_confirmed`` 幂等跳过；
        ``conflict`` 版本过期或记录不可确认；``not_found`` 记录不存在。
        """
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档", "not_found"

        # 已确认结果不可重复生效，重复提交只回执不改动。
        if entry.get("status") == "已确认":
            return entry, f"{self.ENTITY} {entry_id} 已确认，幂等跳过，未重复生效", "already_confirmed"
        if entry.get("status") == "已撤回":
            return None, f"{self.ENTITY} {entry_id} 已撤回，不能确认", "conflict"

        current_version = int(entry.get("score_version", 1))
        if expected_version is not None and int(expected_version) != current_version:
            return (
                None,
                f"{self.ENTITY} {entry_id} 评分已更正（当前版本v{current_version}），"
                f"提交依据的v{expected_version}为旧在途确认，请按最新评分重新提交",
                "conflict",
            )

        score = _coerce_score(entry.get("评分结果"))
        entry["确认分数"] = score
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["result"] = "pass" if (score is not None and score >= PASS_SCORE_THRESHOLD) else "fail"
        return entry, f"{self.ENTITY} {entry_id} 已确认考评，实际确认分 {score} 分", "confirmed"

    def correct_score(
        self, entry_id: int, new_score: Any, *, reason: str = ""
    ) -> tuple[dict[str, Any] | None, str]:
        """更正考评评分。

        - 待确认记录：直接抬升版本，旧在途确认随即失效；
        - 已确认记录：不静默改写确认分，而是把原确认分完整留痕后重新打开为待确认，
          新评分须重新走确认才会成为「实际确认分」，从而保证已确认结果不会被覆盖式二次生效。
        送审原分始终保留在 ``更正记录`` 中。
        """
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") == "已撤回":
            return None, f"{self.ENTITY} {entry_id} 已撤回，不能更正评分"
        score = _coerce_score(new_score)
        if score is None:
            return None, "更正评分缺少有效分数"

        old_version = int(entry.get("score_version", 1))
        was_confirmed = entry.get("status") == "已确认"
        history = entry.setdefault("更正记录", [])
        history.append({
            "version": old_version,
            "评分结果": entry.get("评分结果"),
            "送审原分": entry.get("送审原分"),
            "确认分数": entry.get("确认分数"),
            "更正原因": reason,
            "更正前状态": entry.get("status"),
        })
        entry["score_version"] = old_version + 1
        entry["评分结果"] = f"更正({score}分)"
        entry["送审原分"] = score
        # 重新打开：新评分未重新确认前，实际确认分必须为空，不能沿用旧确认分。
        entry["确认分数"] = None
        entry["status"] = "待确认"
        entry["pending"] = True
        entry["abnormal"] = False
        entry["result"] = "pending"
        note = "原确认分已留痕并重新打开，须重新确认" if was_confirmed else "待重新确认"
        return entry, (
            f"{self.ENTITY} {entry_id} 评分已更正为 {score} 分（v{entry['score_version']}），"
            f"送审原分已留存，{note}"
        )

    # ------------------------------------------------------------------
    # 下游读取
    # ------------------------------------------------------------------
    def confirmed_results(self, apprentice_id: int) -> list[dict[str, Any]]:
        """返回学徒可用于后续授徒处理的已确认考评；待确认评分不会出现。"""
        return [
            row for row in store.cross_ref(self.MODULE, "apprentice_id", apprentice_id)
            if row.get("status") == "已确认"
        ]

    def latest_confirmed(self, apprentice_id: int) -> dict[str, Any] | None:
        rows = self.confirmed_results(apprentice_id)
        return rows[-1] if rows else None

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["passed"] = sum(1 for r in rows if r.get("result") == "pass")
        base["failed"] = sum(1 for r in rows if r.get("result") == "fail")
        return base
