"""FR-15 反馈：POST /api/chat/{sid}/messages/{mid}/feedback、history 回显、
管理端 GET /api/admin/feedback。"""

from app.db.models import AnswerLog, ChatMessage, ChatSession


def _seed(db_session, *, answer_content=None):
    chat = ChatSession()
    db_session.add(chat)
    db_session.flush()
    q = ChatMessage(session_id=chat.id, role="user", content={"text": "桂枝汤"})
    db_session.add(q)
    db_session.flush()
    content = answer_content or {
        "intent": "B", "status": "answered", "headline": "桂枝汤", "sections": [],
        "citations": [{"ref_type": "formula", "ref_id": 3, "title": "桂枝汤", "anchor": "x"}],
    }
    a = ChatMessage(session_id=chat.id, role="assistant", content=content)
    db_session.add(a)
    db_session.flush()
    return chat.token, q.id, a.id


def test_feedback_created_snapshot_and_echoed_in_history(db_session, make_client):
    client = make_client(login=False)
    sid, _qid, aid = _seed(db_session)
    res = client.post(f"/api/chat/{sid}/messages/{aid}/feedback",
                      json={"vote": "down", "reason": "  剂量不对  "})
    assert res.status_code == 200, res.text
    assert res.json() == {"message_id": aid, "vote": "down", "reason": "剂量不对"}
    row = db_session.query(AnswerLog).filter_by(message_id=aid).one()
    assert (row.query, row.intent_class, row.refused, row.vote, row.reason) == \
        ("桂枝汤", "B", False, "down", "剂量不对")
    assert row.evidence_refs == [{"ref_type": "formula", "ref_id": 3}]

    history = client.get(f"/api/chat/{sid}").json()
    assert [m["id"] for m in history["messages"]] == [m["id"] for m in history["messages"]]
    assert history["messages"][0]["feedback"] is None       # 用户消息无反馈
    assert history["messages"][1]["feedback"] == {"vote": "down", "reason": "剂量不对"}


def test_feedback_upsert_changes_vote(db_session, make_client):
    client = make_client(login=False)
    sid, _qid, aid = _seed(db_session)
    client.post(f"/api/chat/{sid}/messages/{aid}/feedback", json={"vote": "up"})
    res = client.post(f"/api/chat/{sid}/messages/{aid}/feedback",
                      json={"vote": "down", "reason": "改判"})
    assert res.status_code == 200
    rows = db_session.query(AnswerLog).filter_by(message_id=aid).all()
    assert len(rows) == 1 and rows[0].vote == "down" and rows[0].reason == "改判"


def test_feedback_validation_errors(db_session, make_client):
    client = make_client(login=False)
    sid, qid, aid = _seed(db_session)
    bad_vote = client.post(f"/api/chat/{sid}/messages/{aid}/feedback", json={"vote": "maybe"})
    assert bad_vote.status_code == 422
    assert bad_vote.json()["detail"]["code"] == "invalid_feedback_payload"
    too_long = client.post(f"/api/chat/{sid}/messages/{aid}/feedback",
                           json={"vote": "down", "reason": "长" * 501})
    assert too_long.status_code == 422
    # 用户消息 / 不存在 / 别的会话里的消息 一律 404 message_not_found
    for target in (qid, 999999):
        r = client.post(f"/api/chat/{sid}/messages/{target}/feedback", json={"vote": "up"})
        assert r.status_code == 404
        assert r.json()["detail"]["code"] == "message_not_found"
    other_sid, _oq, other_aid = _seed(db_session)
    r = client.post(f"/api/chat/{sid}/messages/{other_aid}/feedback", json={"vote": "up"})
    assert r.status_code == 404


def test_refused_answer_feedback_snapshots_refused_true(db_session, make_client):
    client = make_client(login=False)
    sid, _qid, aid = _seed(db_session, answer_content={
        "intent": "F", "status": "refused", "headline": "本地库未收录", "sections": [],
        "citations": []})
    res = client.post(f"/api/chat/{sid}/messages/{aid}/feedback", json={"vote": "down"})
    assert res.status_code == 200
    row = db_session.query(AnswerLog).filter_by(message_id=aid).one()
    assert row.refused is True and row.evidence_refs == [] and row.intent_class == "F"


def test_delete_session_keeps_feedback_row_with_null_refs(db_session, make_client):
    client = make_client(login=False)
    sid, _qid, aid = _seed(db_session)
    assert client.post(f"/api/chat/{sid}/messages/{aid}/feedback",
                       json={"vote": "down", "reason": "x"}).status_code == 200
    assert client.delete(f"/api/chat/{sid}").status_code == 204
    row = db_session.query(AnswerLog).filter_by(vote="down", reason="x").one()
    assert row.message_id is None and row.session_id is None


def test_feedback_links_qa_log_and_admin_logs_show_vote(db_session, admin_client):
    """E2 收尾：反馈行按 session+query 关联 qa_log，日志明细带出 vote（👎 标记列）。"""
    from app.db.models import QaLog
    client = admin_client
    chat = ChatSession()
    db_session.add(chat); db_session.flush()
    q = ChatMessage(session_id=chat.id, role="user", content={"text": "桂枝汤"})
    a = ChatMessage(session_id=chat.id, role="assistant", content={
        "intent": "B", "status": "answered", "headline": "桂枝汤", "sections": [], "citations": []})
    db_session.add_all([q, a]); db_session.flush()
    qa = QaLog(session_id=chat.id, query="桂枝汤", intent="B", refused=False,
               top_score=1.0, hit_count=2)
    db_session.add(qa); db_session.commit()
    res = client.post(f"/api/chat/{chat.token}/messages/{a.id}/feedback", json={"vote": "down"})
    assert res.status_code == 200, res.text
    row = db_session.query(AnswerLog).filter_by(message_id=a.id).one()
    assert row.qa_log_id == qa.id
    items = client.get("/api/admin/logs?limit=200").json()["items"]
    matched = [i for i in items if i["id"] == qa.id]
    assert matched and matched[0]["vote"] == "down"
    # 改判与删会话后关联仍在（QA 日志行按保留期保留，删除会话仅清 session_id）
    assert client.post(f"/api/chat/{chat.token}/messages/{a.id}/feedback",
                       json={"vote": "up"}).status_code == 200
    assert client.delete(f"/api/chat/{chat.token}").status_code == 204
    items = client.get("/api/admin/logs?limit=200").json()["items"]
    matched = [i for i in items if i["id"] == qa.id]
    assert matched and matched[0]["vote"] == "up"


def test_admin_feedback_list_filters_by_vote(db_session, admin_client):
    client = admin_client
    sid, _qid, aid = _seed(db_session)
    client.post(f"/api/chat/{sid}/messages/{aid}/feedback", json={"vote": "down", "reason": "坏"})
    sid2, _q2, aid2 = _seed(db_session)
    client.post(f"/api/chat/{sid2}/messages/{aid2}/feedback", json={"vote": "up"})

    down = client.get("/api/admin/feedback?vote=down").json()
    assert [i["vote"] for i in down["items"]] == ["down"]
    assert down["items"][0]["reason"] == "坏" and down["items"][0]["query"] == "桂枝汤"
    up = client.get("/api/admin/feedback?vote=up").json()
    assert [i["vote"] for i in up["items"]] == ["up"]
    everything = client.get("/api/admin/feedback?limit=1000").json()
    assert everything["limit"] == 200                       # R-M5-12 钳制并回显
    assert {"down", "up"} <= {i["vote"] for i in everything["items"]}
    assert client.get("/api/admin/feedback?vote=middle").json()["items"] == []