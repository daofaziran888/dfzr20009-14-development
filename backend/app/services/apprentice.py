"""授徒记录领域服务：学徒须关联谱系和技艺，考核通过后联动更新学徒状态。"""
from __future__ import annotations

from typing import Any

from app.services.assessment import ADVANCE_SCORE_THRESHOLD
from app.services.base import BaseModuleService
from app.store import store


class ApprenticeService(BaseModuleService):
    MODULE = "apprentice"
    ENTITY = "授徒档案"
    OPERATION_TERM = "登记学徒"
    ACTION_HOLD = None
    LIST_FIELDS = ["学员姓名", "入门时间", "所学技艺", "指导师傅", "登记编号", "负责人", "生效版本", "备注说明", "进阶状态"]
    REQUIRED_FIELDS = ["学员姓名", "入门时间", "所学技艺"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记学徒": "已确认", "提交确认": "待确认", "撤回记录": "已撤回", "确认进阶指导": "已确认"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 校验关联谱系必须存在且已确认
        lineage_id = values.get("lineage_id")
        if lineage_id is not None:
            lid = int(lineage_id) if not isinstance(lineage_id, int) else lineage_id
            lineage = store.find("lineage", lid)
            if lineage is None:
                return None, [f"关联谱系ID {lineage_id} 不存在"]
            if lineage.get("status") != "已确认":
                return None, [f"关联谱系 {lineage.get('师承关系', '')} 尚未确认，学徒须在已确认谱系下登记"]

        # 校验关联技艺必须存在且已确认
        technique_id = values.get("technique_id")
        if technique_id is not None:
            tid = int(technique_id) if not isinstance(technique_id, int) else technique_id
            technique = store.find("technique", tid)
            if technique is None:
                return None, [f"关联技艺ID {technique_id} 不存在"]
            if technique.get("status") != "已确认":
                return None, [f"关联技艺 {technique.get('工序名称', '')} 尚未确认，学徒须学习已确认技艺"]

        return super()._create_entry(values)

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "确认进阶指导":
            with store.edit(self.MODULE):
                return self._confirm_advancement(entry_id)
        with store.edit(self.MODULE):
            result = self._run_action(entry_id, action)
            if result[0] is None:
                return result
        # 撤回学徒时联动撤回关联考核和评级
        if action == "撤回记录":
            with store.edit("assessment"):
                assessments = store.cross_ref("assessment", "apprentice_id", entry_id)
                for assess in assessments:
                    if assess.get("status") == "已确认":
                        assess["status"] = "已撤回"
                        assess["pending"] = False
                        assess["abnormal"] = True
            with store.edit("review"):
                reviews = store.cross_ref("review", "apprentice_id", entry_id)
                for rev in reviews:
                    if rev.get("status") == "已确认":
                        rev["status"] = "已撤回"
                        rev["pending"] = False
                        rev["abnormal"] = True
        return result

    def _confirm_advancement(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        """老师依据批量学员考评回执确认进阶；只承认已确认且达线的考评。"""
        apprentice = store.find(self.MODULE, entry_id)
        if apprentice is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if apprentice.get("status") != "已确认":
            return None, f"学徒 {apprentice.get('学员姓名', '')} 状态为 {apprentice.get('status', '')}，须先确认学徒档案"

        eligibility = self.advancement_eligibility(entry_id)
        if not eligibility["eligible"]:
            return None, eligibility["message"]

        basis = eligibility["basis"]
        apprentice["进阶状态"] = (
            f"已确认进阶（依据场次 {basis.get('考核场次') or '—'}，实际采用 {basis['确认分数']} 分）"
        )
        apprentice.setdefault("进阶依据", []).append({
            "assessment_id": basis["id"],
            "考核场次": basis.get("考核场次", ""),
            "送审原分": basis.get("送审原分"),
            "确认分数": basis.get("确认分数"),
            "score_version": basis.get("score_version"),
        })
        return apprentice, (
            f"学徒 {apprentice['学员姓名']} 准予进入下一阶段："
            f"依据 {basis.get('考核场次') or '原考评场次'} 已确认考评，实际采用 {basis['确认分数']} 分"
        )

    def advancement_eligibility(self, entry_id: int) -> dict[str, Any]:
        """核对学徒能否进入下一阶段；待确认评分不参与，返回实际被采用的分数。"""
        apprentice = store.find(self.MODULE, entry_id)
        if apprentice is None:
            return {"eligible": False, "message": f"{self.ENTITY} {entry_id} 不存在或已归档", "basis": None}
        name = apprentice.get("学员姓名", "")

        from app.services.assessment import AssessmentService
        confirmed = AssessmentService().confirmed_results(entry_id)
        if not confirmed:
            return {
                "eligible": False,
                "message": (
                    f"学徒 {name} 没有可用于后续授徒处理的已确认考评结果，"
                    "待确认评分不计入；请补录后在原考评场次续办有效确认"
                ),
                "basis": None,
            }
        # 进阶依据取已确认考评中的最高分；待确认评分不在 confirmed 内。
        basis = max(confirmed, key=lambda row: row.get("确认分数") or -1)
        adopted = basis.get("确认分数")
        if adopted is None or adopted < ADVANCE_SCORE_THRESHOLD:
            return {
                "eligible": False,
                "message": (
                    f"学徒 {name} 最近已确认考评实际采用 {adopted} 分，"
                    f"未达下一阶段 {ADVANCE_SCORE_THRESHOLD} 分线；"
                    f"请在原考评场次 {basis.get('考核场次') or ''} 补办有效确认后续办"
                ),
                "basis": basis,
            }
        return {
            "eligible": True,
            "message": (
                f"学徒 {name} 已确认考评实际采用 {adopted} 分，"
                f"达到 {ADVANCE_SCORE_THRESHOLD} 分线，可进入下一阶段"
            ),
            "basis": basis,
        }

    def get_assessment_records(self, entry_id: int) -> list[dict[str, Any]]:
        """获取学徒的所有考核记录，供评级申报使用。"""
        return store.cross_ref("assessment", "apprentice_id", entry_id)

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["has_lineage"] = sum(1 for r in rows if r.get("lineage_id"))
        base["has_technique"] = sum(1 for r in rows if r.get("technique_id"))
        return base