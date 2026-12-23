from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import AnswerLog, ChatMessage, ChatSession, QaLog
from app.db.retention import maybe_purge_expired_queries
from app.db.session import get_session
from app.rag.schemas import ChatRequest, ChatResponse
from app.rag.service import answer_question, stream_events
from app.search import retriever

router = APIRouter(prefix="/api/chat", tags=["chat"])


class FeedbackOut(BaseModel):
    vote: str          # up | down
    reason: str | None = None


class MessageOut(BaseModel):
    id: int
    role: str
    content: dict
    created_at: datetime
    # 该 assistant 消息的 👍/👎 反馈（重开会话时回显已投的票）；无反馈/用户消息为 None
    feedback: FeedbackOut | None = None


class ChatHistory(BaseModel):
    session_id: str
    messages: list[MessageOut]


class SessionItem(BaseModel):
    id: str              # 对外会话 token（capability URL），不是数据库自增 id
    title: str
    last_activity_at: datetime
    message_count: int


class SessionListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[SessionItem]


def _session_title(session: Session, session_id: int) -> str:
    content = session.scalar(
        select(ChatMessage.content)
        .where(ChatMessage.session_id == session_id, ChatMessage.role == "user")
        .order_by(ChatMessage.id).limit(1))
    text = (content or {}).get("text", "")
    if not text:
        return "新会话"
    return text[:30] + ("…" if len(text) > 30 else "")


def _resolve_session(session: Session, token: str) -> ChatSession:
    """路径/请求体里的会话标识一律是随机 token；数字 id 不再对外暴露。"""
    chat = session.scalar(select(ChatSession).where(ChatSession.token == token))
    if chat is None:
        raise HTTPException(404, detail={"code": "session_not_found",
                                         "message": "会话不存在或链接已失效"})
    return chat


# 必须放在 `@router.get("/{session_id}")` 之前
@router.get("/sessions", response_model=SessionListResponse)
def list_sessions(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
):
    total = session.scalar(select(func.count()).select_from(ChatSession)) or 0
    rows = session.execute(
        select(
            ChatSession.id,
            ChatSession.token,
            func.max(ChatMessage.id).label("last_msg_id"),
            func.max(ChatMessage.created_at).label("last_at"),
            func.count(ChatMessage.id).label("cnt"),
        )
        .outerjoin(ChatMessage, ChatMessage.session_id == ChatSession.id)
        .group_by(ChatSession.id, ChatSession.token)
        .order_by(func.coalesce(func.max(ChatMessage.id), 0).desc(),
                  ChatSession.id.desc())
        .limit(limit).offset(offset)).all()

    items = []
    for sid, token, _last_msg_id, last_at, cnt in rows:
        chat = session.get(ChatSession, sid)
        items.append(SessionItem(
            id=token, title=_session_title(session, sid),
            last_activity_at=last_at or chat.created_at, message_count=cnt))
    return SessionListResponse(total=total, limit=limit, offset=offset, items=items)


@router.delete("/{session_id}", status_code=204)
def delete_session(session_id: str, session: Session = Depends(get_session)):
    chat = _resolve_session(session, session_id)
    sid = chat.id
    session.execute(update(QaLog).where(QaLog.session_id == sid).values(session_id=None))
    # 反馈行保留（bad case 不因删会话而丢），只解除外键引用
    session.execute(update(AnswerLog).where(AnswerLog.session_id == sid)
                    .values(session_id=None, message_id=None))
    session.execute(delete(ChatMessage).where(ChatMessage.session_id == sid))
    session.delete(chat)
    session.commit()
    return Response(status_code=204)


@router.post("", response_model=ChatResponse)
def chat(payload: ChatRequest, session: Session = Depends(get_session)):
    maybe_purge_expired_queries(session)
    sid = _resolve_session(session, payload.session_id).id if payload.session_id else None
    try:
        resp = answer_question(session, payload.question, session_id=sid,
                               intake=payload.intake)
    except retriever.IndexNotReady:
        raise HTTPException(409, detail={"code": "index_not_ready",
                                         "message": "索引尚未构建，请先调用 /api/admin/reindex"})
    except retriever.EmbeddingMismatch as exc:
        raise HTTPException(503, detail={"code": "embedding_mismatch", "message": str(exc)})
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "bad_request", "message": str(exc)})
    session.commit()
    return resp


@router.get("/{session_id}", response_model=ChatHistory)
def history(session_id: str, session: Session = Depends(get_session)):
    chat = _resolve_session(session, session_id)
    rows = list(session.scalars(
        select(ChatMessage).where(ChatMessage.session_id == chat.id)
        .order_by(ChatMessage.id)))
    feedback_by_msg = {row.message_id: row for row in session.scalars(
        select(AnswerLog).where(AnswerLog.message_id.in_([m.id for m in rows])))}
    return ChatHistory(session_id=chat.token, messages=[
        MessageOut(id=m.id, role=m.role, content=m.content, created_at=m.created_at,
                   feedback=(FeedbackOut(vote=feedback_by_msg[m.id].vote,
                                         reason=feedback_by_msg[m.id].reason)
                             if m.id in feedback_by_msg else None))
        for m in rows])


# —— FR-15 / PRD §6.2.5：每条 assistant 回答的 👍/👎（+可选一句话原因）写 answer_log ——
FEEDBACK_VOTES = ("up", "down")
FEEDBACK_REASON_MAX = 500


class FeedbackBody(BaseModel):
    vote: str = ""
    reason: str | None = None


@router.post("/{session_id}/messages/{message_id}/feedback")
def submit_feedback(
    session_id: str,
    message_id: int,
    body: FeedbackBody,
    session: Session = Depends(get_session),
) -> dict:
    """提交/改判一条答案的反馈。同一条消息唯一一行（message_id 唯一，upsert 覆盖 vote/reason）。

    反馈是匿名公开接口（与对话同源），不做登录；`query/intent/evidence_refs/refused`
    在提交时从 chat_message 快照，管理端看板直接按表读，不再联表还原。
    """
    vote = (body.vote or "").strip()
    if vote not in FEEDBACK_VOTES:
        raise HTTPException(422, detail={"code": "invalid_feedback_payload",
                                         "message": "vote 只能是 up 或 down"})
    reason = (body.reason or "").strip() or None
    if reason is not None and len(reason) > FEEDBACK_REASON_MAX:
        raise HTTPException(422, detail={"code": "invalid_feedback_payload",
                                         "message": f"原因最多 {FEEDBACK_REASON_MAX} 字"})
    chat = _resolve_session(session, session_id)
    sid = chat.id
    msg = session.get(ChatMessage, message_id)
    if msg is None or msg.session_id != sid or msg.role != "assistant":
        raise HTTPException(404, detail={"code": "message_not_found",
                                         "message": "该回答消息不存在"})
    question = session.scalars(
        select(ChatMessage.content)
        .where(ChatMessage.session_id == sid, ChatMessage.role == "user",
               ChatMessage.id < message_id)
        .order_by(ChatMessage.id.desc()).limit(1)).first()
    query = (question or {}).get("text", "") if isinstance(question, dict) else ""
    content = msg.content or {}
    refs = [{"ref_type": c.get("ref_type"), "ref_id": c.get("ref_id")}
            for c in (content.get("citations") or []) if isinstance(c, dict)]
    # 同一会话中找该回答对应的问答日志行（同 query、时间不晚于 assistant 消息，取最近一条）。
    qa_row = session.scalars(
        select(QaLog).where(QaLog.session_id == sid, QaLog.query == query,
                            QaLog.created_at <= msg.created_at)
        .order_by(QaLog.id.desc()).limit(1)).first()
    values = {
        "message_id": message_id, "qa_log_id": qa_row.id if qa_row else None,
        "session_id": sid, "query": query,
        "intent_class": content.get("intent") or "",
        "evidence_refs": refs, "refused": content.get("status") == "refused",
        "vote": vote, "reason": reason,
    }
    stmt = pg_insert(AnswerLog).values(**values).on_conflict_do_update(
        index_elements=["message_id"],
        set_={"vote": vote, "reason": reason, "qa_log_id": values["qa_log_id"]})
    session.execute(stmt)
    session.commit()
    return {"message_id": message_id, "vote": vote, "reason": reason}


@router.post("/stream")
def chat_stream(payload: ChatRequest, session: Session = Depends(get_session)):
    if maybe_purge_expired_queries(session) is not None:
        session.commit()
    sid = _resolve_session(session, payload.session_id).id if payload.session_id else None

    def gen():
        yield from stream_events(session, payload.question,
                                 session_id=sid, intake=payload.intake)

    return StreamingResponse(gen(), media_type="text/event-stream")
