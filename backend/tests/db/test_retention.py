"""E2-②：问答原文保留期（默认 30 天）——到期只清空自由文本，保留统计字段。"""

from datetime import datetime, timedelta, timezone

import pytest

from app.db.models import AnswerLog, QaLog
from app.db.retention import purge_expired_queries


def _old(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def test_purge_clears_only_free_text_and_keeps_stats(db_session):
    old_q = QaLog(query="桂枝汤", intent="B", refused=False, top_score=0.9, hit_count=3,
                  created_at=_old(40))
    old_qa = QaLog(query="十年老问题", intent="F", refused=True, top_score=0.2, hit_count=0,
                   created_at=_old(30) - timedelta(seconds=1))
    new_q = QaLog(query="今早的问题", intent="B", refused=False, top_score=0.8, hit_count=2,
                  created_at=_old(1))
    old_a = AnswerLog(message_id=None, session_id=None, query="桂枝汤", intent_class="B",
                      evidence_refs=[{"ref_type": "formula", "ref_id": 3}], refused=False,
                      vote="down", reason="剂量不对", created_at=_old(40))
    new_a = AnswerLog(message_id=None, session_id=None, query="今早的问题", intent_class="B",
                      evidence_refs=[], refused=False, vote="up", reason="清楚",
                      created_at=_old(1))
    db_session.add_all([old_q, old_qa, new_q, old_a, new_a])
    db_session.commit()

    report = purge_expired_queries(db_session, retention_days=30)
    db_session.commit()
    assert report["answer_log_cleared"] == 1 and report["qa_log_cleared"] == 2

    db_session.refresh(old_q); db_session.refresh(old_qa); db_session.refresh(new_q)
    db_session.refresh(old_a); db_session.refresh(new_a)
    assert old_q.query == "" and old_q.intent == "B" and old_q.hit_count == 3
    assert old_qa.query == "" and old_qa.refused is True and old_qa.top_score == pytest.approx(0.2)
    assert new_q.query == "今早的问题"
    assert old_a.query == "" and old_a.reason is None
    assert old_a.vote == "down" and old_a.intent_class == "B"
    assert old_a.evidence_refs == [{"ref_type": "formula", "ref_id": 3}]
    assert new_a.query == "今早的问题" and new_a.reason == "清楚"

    again = purge_expired_queries(db_session, retention_days=30)
    assert again["answer_log_cleared"] == 0 and again["qa_log_cleared"] == 0


def test_purge_can_be_disabled_and_respects_injected_now(db_session):
    row = QaLog(query="旧问题", intent="B", refused=False, top_score=0.5, hit_count=1,
                created_at=_old(10))
    db_session.add(row)
    db_session.commit()
    disabled = purge_expired_queries(db_session, retention_days=0)
    assert disabled["disabled"] is True
    db_session.refresh(row); assert row.query == "旧问题"
    # 注入 now：从 20 天后看，10 天前的记录已超 5 天保留期
    report = purge_expired_queries(db_session, retention_days=5,
                                   now=datetime.now(timezone.utc) + timedelta(days=20))
    assert report["qa_log_cleared"] == 1
    db_session.refresh(row); assert row.query == ""



def test_cleared_queries_hidden_from_refusal_ranking(admin_client, db_session):
    old = QaLog(query="过期拒答", intent="F", refused=True, top_score=0.2, hit_count=0,
                created_at=_old(40))
    fresh = QaLog(query="近期拒答", intent="F", refused=True, top_score=0.3, hit_count=0,
                  created_at=_old(1))
    db_session.add_all([old, fresh])
    db_session.commit()
    purge_expired_queries(db_session, retention_days=30)
    db_session.commit()

    items = admin_client.get("/api/admin/logs/refusals?window_days=365").json()["items"]
    queries = [i["query"] for i in items]
    assert "近期拒答" in queries
    assert "过期拒答" not in queries and "" not in queries
    logs = admin_client.get("/api/admin/logs?limit=200").json()["items"]
    old_row = next(i for i in logs if i["id"] == old.id)
    assert old_row["query"] == "" and old_row["intent"] == "F" and old_row["refused"] is True
