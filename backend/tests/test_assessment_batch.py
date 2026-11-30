"""考评批次批量确认、评分更正与进阶指导全链路测试。

场景：同一场木雕考核 WOOD-2026-01
- 甲（apprentice 6 / assessment 6）：93 分，批次开启前已确认；
- 乙（apprentice 7 / assessment 7）：监考席受理 81 分，待确认，随后更正为 91 分；
- 下一阶段只接收 90 分以上，待确认评分不能出现在可用于授徒处理的已确认结果里。
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.seed import SEED_ROWS
from app.store import store

client = TestClient(app)

WOOD_SESSION = "WOOD-2026-01"
JIA_ASSESSMENT = 6
YI_ASSESSMENT = 7
JIA_APPRENTICE = 6
YI_APPRENTICE = 7


@pytest.fixture(autouse=True)
def setup_db(monkeypatch):
    tmpdir = tempfile.mkdtemp()
    db_path = f"{tmpdir}/test_workbench.sqlite3"
    monkeypatch.setenv("WORKBENCH_DB", db_path)
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(p))
    db.execute("CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)")
    db.executemany(
        "INSERT OR IGNORE INTO modules VALUES (?,?)",
        [(name, json.dumps(rows, ensure_ascii=False)) for name, rows in SEED_ROWS.items()],
    )
    db.commit()
    db.close()
    store.path = p
    store.active.set(None)
    store.__init__()
    yield


def open_wood_batch():
    resp = client.post("/api/assessment/batches", json={
        "values": {"考核场次": WOOD_SESSION},
        "assessment_ids": [JIA_ASSESSMENT, YI_ASSESSMENT],
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    return data["batch"]


def receipt_by_assessment(receipts, assessment_id):
    return next(r for r in receipts if r["assessment_id"] == assessment_id)


# ==================== 1. 批量确认与逐条回执 ====================

def test_batch_open_snapshots_two_students_and_prior_confirmed_receipt():
    """T1: 同场多选两名学员，甲的已确认考评随批附回执，不重复生效。"""
    batch = open_wood_batch()
    assert len(batch["items"]) == 2

    receipts = client.get(f"/api/assessment/batches/{batch['id']}/receipts").json()["receipts"]
    jia = receipt_by_assessment(receipts, JIA_ASSESSMENT)
    yi = receipt_by_assessment(receipts, YI_ASSESSMENT)
    assert jia["receipt_state"] == "已确认"
    assert jia["确认分数"] == 93
    assert yi["receipt_state"] == "待确认"
    assert yi["送审原分"] == 81
    assert yi["确认分数"] is None

    # 待确认评分不得出现在已确认结果里。
    from app.services.assessment import AssessmentService
    confirmed = AssessmentService().confirmed_results(YI_APPRENTICE)
    assert confirmed == []


def test_batch_submit_returns_per_student_receipts_and_skips_confirmed():
    """T2: 一次提交两名学员，逐条回执；甲幂等跳过，乙被确认。"""
    batch = open_wood_batch()
    resp = client.post(f"/api/assessment/batches/{batch['id']}/submit", json={"selections": []})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True

    jia = receipt_by_assessment(data["receipts"], JIA_ASSESSMENT)
    yi = receipt_by_assessment(data["receipts"], YI_ASSESSMENT)
    assert jia["receipt_state"] == "already_confirmed"
    assert yi["receipt_state"] == "confirmed"
    assert yi["确认分数"] == 81

    # 甲的考评只保留一次确认，没有重复生效。
    jia_entry = store.find("assessment", JIA_ASSESSMENT)
    assert jia_entry["status"] == "已确认"
    assert jia_entry["确认分数"] == 93
    jia_item = next(i for i in store.find("assessment_batch", batch["id"])["items"]
                    if i["assessment_id"] == JIA_ASSESSMENT)
    assert len(jia_item["attempts"]) == 1
    assert jia_item["attempts"][0]["receipt_state"] == "already_confirmed"


def test_batch_closes_when_all_receipts_finished():
    """T3: 全部学员办结后批次置为已办结。"""
    batch = open_wood_batch()
    client.post(f"/api/assessment/batches/{batch['id']}/submit", json={"selections": []})
    latest = store.find("assessment_batch", batch["id"])
    assert latest["status"] == "已办结"
    assert latest["pending"] is False


# ==================== 2. 更正评分：保留原分、版本冲突、断开后续办 ====================

def test_correction_keeps_submitted_score_and_blocks_stale_inflight_confirmation():
    """T4: 乙的81分更正为91分，送审原分与实际确认分并存，旧在途确认被拒。"""
    batch = open_wood_batch()

    resp = client.post(f"/api/assessment/{YI_ASSESSMENT}/correction",
                       json={"new_score": 91, "reason": "监考席复核更正"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True

    yi = store.find("assessment", YI_ASSESSMENT)
    assert yi["送审原分"] == 91
    assert yi["确认分数"] is None
    assert yi["score_version"] == 2
    assert yi["status"] == "待确认"
    # 送审原分 81 必须保留在更正痕迹里。
    assert any(h["送审原分"] == 81 and h["version"] == 1 for h in yi["更正记录"])

    # 批次台账里乙的旧在途确认已标记作废。
    batch_row = store.find("assessment_batch", batch["id"])
    yi_item = next(i for i in batch_row["items"] if i["assessment_id"] == YI_ASSESSMENT)
    assert yi_item["score_version"] == 2
    assert any(a["receipt_state"] == "corrected" for a in yi_item["attempts"])

    # 携带旧版本 v1 的在途确认冲突，不产生确认结果。
    stale = client.post(f"/api/assessment/batches/{batch['id']}/submit", json={
        "selections": [{"assessment_id": YI_ASSESSMENT, "expected_version": 1}]
    })
    assert stale.status_code == 200
    stale_receipt = receipt_by_assessment(stale.json()["receipts"], YI_ASSESSMENT)
    assert stale_receipt["receipt_state"] == "conflict"
    assert store.find("assessment", YI_ASSESSMENT)["status"] == "待确认"
    assert store.find("assessment", YI_ASSESSMENT)["确认分数"] is None


def test_disconnect_after_receipt_then_retry_only_processes_unfinished():
    """T5: 在甲有回执后断开（只提交甲），重试只接着办乙，甲不重复生效。"""
    batch = open_wood_batch()

    # 第一阶段：只处理甲，模拟乙尚未办结时连接断开。
    first = client.post(f"/api/assessment/batches/{batch['id']}/submit", json={
        "selections": [{"assessment_id": JIA_ASSESSMENT}]
    })
    assert first.status_code == 200
    assert len(first.json()["receipts"]) == 1
    assert store.find("assessment_batch", batch["id"])["status"] == "待确认"

    # 乙此时更正为 91 分。
    client.post(f"/api/assessment/{YI_ASSESSMENT}/correction", json={"new_score": 91})

    # 重试：旧在途确认（v1, 81分）与 91 分更正同时进入批次。
    retry = client.post(f"/api/assessment/batches/{batch['id']}/retry", json={
        "selections": [
            {"assessment_id": YI_ASSESSMENT, "expected_version": 1},
            {"assessment_id": YI_ASSESSMENT, "expected_version": 2},
        ]
    })
    assert retry.status_code == 200
    receipts = retry.json()["receipts"]
    states = {r["receipt_state"] for r in receipts}
    assert "conflict" in states
    assert "confirmed" in states

    yi = store.find("assessment", YI_ASSESSMENT)
    assert yi["status"] == "已确认"
    assert yi["确认分数"] == 91
    assert any(h["送审原分"] == 81 for h in yi["更正记录"])

    latest_batch = store.find("assessment_batch", batch["id"])
    assert latest_batch["status"] == "已办结"
    jia_item = next(i for i in latest_batch["items"] if i["assessment_id"] == JIA_ASSESSMENT)
    # 重试批次里不再包含甲，甲始终只产生一次回执。
    assert all(r["assessment_id"] != JIA_ASSESSMENT for r in receipts)
    assert len(jia_item["attempts"]) == 1


def test_concurrent_stale_confirmation_and_correction_never_double_effect():
    """T6: 旧在途确认与91分更正同时提交，无论调度先后都不重复生效、最终只承认91分。"""
    open_wood_batch()
    barrier = threading.Barrier(2)
    outcomes: dict[str, dict] = {}

    def stale_confirm():
        barrier.wait()
        # 监考席手里的旧在途确认依据的是更正前的 v1（81分）。
        r = client.post(f"/api/assessment/{YI_ASSESSMENT}/actions",
                        json={"action": "确认考评", "expected_version": 1})
        outcomes["stale_confirm"] = r.json()

    def correction():
        barrier.wait()
        r = client.post(f"/api/assessment/{YI_ASSESSMENT}/correction",
                        json={"new_score": 91, "reason": "并发更正"})
        outcomes["correction"] = r.json()

    t1 = threading.Thread(target=stale_confirm)
    t2 = threading.Thread(target=correction)
    t1.start(); t2.start(); t1.join(); t2.join()

    # 存储层 BEGIN IMMEDIATE 串行化两个写事务，二者各只生效一次，不存在双重生效。
    assert outcomes["correction"]["ok"] is True
    yi = store.find("assessment", YI_ASSESSMENT)
    # 无论哪个请求先拿到写锁，最终都以 91 分更正收场，81 分留在更正痕迹里。
    assert yi["送审原分"] == 91
    assert yi["score_version"] == 2
    assert any(h["送审原分"] == 81 and h["version"] == 1 for h in yi["更正记录"])
    # 91 分尚未重新确认，确认分为空；81 分不会成为最终采用分。
    assert yi["status"] == "待确认"
    assert yi["确认分数"] is None

    if outcomes["stale_confirm"]["ok"] is False:
        # 更正先落账：携带 v1 的旧在途确认被版本校验拒绝。
        assert "旧在途确认" in outcomes["stale_confirm"]["message"]
    else:
        # 旧确认先拿到锁：81 分一度被确认，随后更正把记录重新打开为待确认，
        # 已确认的 81 分没有被静默改写，而是保留在更正痕迹中等待 91 分重新确认。
        assert any(h["送审原分"] == 81 for h in yi["更正记录"])


def test_single_record_stale_version_confirmation_is_deterministic_conflict():
    """T6b: 单条考评版本过期的确认被确定性拒绝，不依赖线程调度。"""
    open_wood_batch()
    client.post(f"/api/assessment/{YI_ASSESSMENT}/correction", json={"new_score": 91})

    stale = client.post(f"/api/assessment/{YI_ASSESSMENT}/actions",
                        json={"action": "确认考评", "expected_version": 1})
    assert stale.json()["ok"] is False
    assert "旧在途确认" in stale.json()["message"]
    assert store.find("assessment", YI_ASSESSMENT)["status"] == "待确认"

    fresh = client.post(f"/api/assessment/{YI_ASSESSMENT}/actions",
                        json={"action": "确认考评", "expected_version": 2})
    assert fresh.json()["ok"] is True
    yi = store.find("assessment", YI_ASSESSMENT)
    assert yi["status"] == "已确认"
    assert yi["确认分数"] == 91
    assert any(h["送审原分"] == 81 for h in yi["更正记录"])


def test_correction_on_confirmed_assessment_reopens_without_overwriting_score():
    """T7: 已确认考评的更正不覆盖确认分，而是留痕后重新打开，原93分可追溯。"""
    before = store.find("assessment", JIA_ASSESSMENT)
    assert before["status"] == "已确认"
    assert before["确认分数"] == 93

    resp = client.post(f"/api/assessment/{JIA_ASSESSMENT}/correction", json={"new_score": 99})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    after = store.find("assessment", JIA_ASSESSMENT)
    # 重新打开为待确认，99 分尚未确认，实际确认分为空。
    assert after["status"] == "待确认"
    assert after["确认分数"] is None
    assert after["送审原分"] == 99
    # 原确认分 93 完整保留在更正痕迹里，没有被静默覆盖。
    assert any(h.get("确认分数") == 93 and h["更正前状态"] == "已确认"
               for h in after["更正记录"])


def test_retry_on_finished_batch_is_idempotent_noop():
    """T8: 已办结批次的重试不处理任何学员、不重复生效。"""
    batch = open_wood_batch()
    client.post(f"/api/assessment/batches/{batch['id']}/submit", json={"selections": []})
    resp = client.post(f"/api/assessment/batches/{batch['id']}/retry", json={"selections": []})
    assert resp.status_code == 200
    data = resp.json()
    assert data["receipts"] == []
    assert "没有未办结学员" in data["message"]


# ==================== 3. 进阶指导：只承认已确认且达线 ====================

def test_advancement_blocked_while_assessment_pending_and_adopted_score_visible():
    """T9: 乙未确认前不能进阶；接口明确提示待确认评分不计入。"""
    open_wood_batch()
    resp = client.get(f"/api/apprentice/{YI_APPRENTICE}/advancement-eligibility")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["eligible"] is False
    assert data["basis"] is None
    assert "原考评场次续办" in data["message"]

    action = client.post(f"/api/apprentice/{YI_APPRENTICE}/actions",
                         json={"action": "确认进阶指导"})
    assert action.json()["ok"] is False


def test_advancement_after_correction_uses_confirmed_91_and_jia_needs_no_rework():
    """T10: 乙补办91分有效确认后可进阶，实际采用分可见；甲无需重新办理。"""
    batch = open_wood_batch()
    client.post(f"/api/assessment/{YI_ASSESSMENT}/correction", json={"new_score": 91})
    client.post(f"/api/assessment/batches/{batch['id']}/submit", json={
        "selections": [{"assessment_id": YI_ASSESSMENT, "expected_version": 2}]
    })

    eligibility = client.get(f"/api/apprentice/{YI_APPRENTICE}/advancement-eligibility").json()
    assert eligibility["eligible"] is True
    assert eligibility["basis"]["确认分数"] == 91
    assert eligibility["basis"]["考核场次"] == WOOD_SESSION

    action = client.post(f"/api/apprentice/{YI_APPRENTICE}/actions",
                         json={"action": "确认进阶指导"})
    assert action.status_code == 200
    assert action.json()["ok"] is True
    yi = store.find("apprentice", YI_APPRENTICE)
    assert "已确认进阶" in yi["进阶状态"]
    assert yi["进阶依据"][0]["确认分数"] == 91
    assert yi["进阶依据"][0]["送审原分"] == 91

    # 甲早已确认，直接可进阶且不需要重新办理考评。
    jia_eligibility = client.get(f"/api/apprentice/{JIA_APPRENTICE}/advancement-eligibility").json()
    assert jia_eligibility["eligible"] is True
    assert jia_eligibility["basis"]["确认分数"] == 93
    jia_action = client.post(f"/api/apprentice/{JIA_APPRENTICE}/actions",
                             json={"action": "确认进阶指导"})
    assert jia_action.json()["ok"] is True


def test_score_below_threshold_must_redo_at_original_session():
    """T11: 已确认但不足90分不能进阶，需回原场次补办有效确认。"""
    # 乙在另一场次只拿到一场 88 分的已确认考评（最高即 88）。
    created = client.post("/api/assessment", json={
        "values": {
            "考核项目": "木雕补测", "参评学员": "周木乙",
            "评分结果": "良好(88分)", "考评日期": "2026-03-09",
            "apprentice_id": YI_APPRENTICE, "考核场次": "WOOD-2026-02",
        }
    })
    new_id = created.json()["entry"]["id"]
    client.post(f"/api/assessment/{new_id}/actions", json={"action": "确认考评"})

    # 最高已确认考评 88 分，低于 90 分线。
    eligibility = client.get(f"/api/apprentice/{YI_APPRENTICE}/advancement-eligibility").json()
    assert eligibility["eligible"] is False
    assert eligibility["basis"]["确认分数"] == 88
    assert "90" in eligibility["message"]
    assert "WOOD-2026-02" in eligibility["message"]

    action = client.post(f"/api/apprentice/{YI_APPRENTICE}/actions",
                         json={"action": "确认进阶指导"})
    assert action.json()["ok"] is False


def test_batch_rejects_mixed_sessions_and_duplicate_open_batch():
    """T12: 批次只能收拢同一场考核；同场次在办批次不可重复开启。"""
    mixed = client.post("/api/assessment/batches", json={
        "values": {"考核场次": WOOD_SESSION},
        "assessment_ids": [YI_ASSESSMENT, 1],
    })
    assert mixed.json()["ok"] is False
    assert "场次" in mixed.json()["message"]

    open_wood_batch()
    duplicate = client.post("/api/assessment/batches", json={
        "values": {"考核场次": WOOD_SESSION},
        "assessment_ids": [YI_ASSESSMENT],
    })
    assert duplicate.json()["ok"] is False
    assert "在办批次" in duplicate.json()["message"]


def test_advancement_ignores_withdrawn_and_pending_assessments():
    """T13: 撤回与待确认考评都不能作为进阶依据。"""
    # 甲的93分考评撤回后，进阶依据立即失效。
    client.post(f"/api/assessment/{JIA_ASSESSMENT}/actions", json={"action": "撤回记录"})
    eligibility = client.get(f"/api/apprentice/{JIA_APPRENTICE}/advancement-eligibility").json()
    assert eligibility["eligible"] is False
    assert eligibility["basis"] is None
