"""编排入口：意图 → 检索 → 门禁 → 构建 → prose → 落库。"""

import json
from collections import Counter

from sqlalchemy import select

from app.admin.reindex import indexer_default_embedder
from app.db.models import ChatMessage, ChatSession, Case, QaLog
from app.rag import builders, gate, intent as intent_mod, llm as llm_mod
from app.rag.schemas import Answer, ChatRequest, ChatResponse
from app.search import retriever

_KINDS = {
    intent_mod.Intent.syndrome: {"framework", "case", "evidence", "formula"},
    intent_mod.Intent.formula: {"formula", "evidence"},
    intent_mod.Intent.herb: {"herb"},
    intent_mod.Intent.acupoint: {"acupoint", "framework"},
    intent_mod.Intent.composite: {"formula", "herb", "acupoint", "framework", "case", "evidence"},
}
_ENTITY_KIND = {intent_mod.Intent.formula: "formula", intent_mod.Intent.herb: "herb"}

INTAKE_HEADLINE = "信息还不够，先按十问补充："


def _as_intake(answer: Answer, question: str) -> Answer:
    """把「有证据但定不出方」的回答改写成问诊轮：载荷保留，正文不吐（spec §4.1）。"""
    answer.status = "needs_more_info"
    answer.headline = INTAKE_HEADLINE
    answer.followup = builders.build_followup(question) or list(builders.DEFAULT_FOLLOWUP)
    return answer


def _refusal(hits, *, question: str = "", kind: intent_mod.Intent | None = None) -> Answer:
    answer = Answer(intent="", status="refused", headline=gate.REFUSAL_HEADLINE,
                    candidates=[builders.citation_from_hit(h) for h in hits[:3]],
                    disclaimer=gate.DISCLAIMER,
                    top_score=max((h.score for h in hits), default=None))
    # 拒答卡上的「补充问诊再查」入口只在 A/F 可用：实体类问句补问也救不回来。
    if kind in (intent_mod.Intent.syndrome, intent_mod.Intent.composite):
        answer.followup = builders.build_followup(question) or list(builders.DEFAULT_FOLLOWUP)
    return answer


def _case_by_number(session, question: str):
    no = intent_mod.case_no(question)
    if no is None:
        return None
    return session.scalar(select(Case).where(Case.no == no))


def _answer_struct(session, question: str, kind: intent_mod.Intent, embedder,
                   *, intake: bool = False) -> Answer:
    if kind == intent_mod.Intent.case:
        case = _case_by_number(session, question)
        if case is None:
            hits = retriever.search(session, question, kinds={"case"}, top=3,
                                    embedder=embedder).hits
            return _refusal(hits, question=question, kind=kind)
        return builders.build_case(session, case.id)

    if kind == intent_mod.Intent.syndrome and not intake:
        followup = builders.build_followup(question)
        if followup:
            return Answer(intent=kind.value, status="needs_more_info",
                          headline=INTAKE_HEADLINE, followup=followup,
                          disclaimer=gate.DISCLAIMER)

    found = intent_mod.mentions(session, question)
    kinds = _KINDS[kind]
    hits = retriever.search(session, question, kinds=kinds, top=10,
                            embedder=embedder).hits
    if kind == intent_mod.Intent.syndrome:
        case_hits = retriever.search(session, question, kinds={"case"}, top=3,
                                     embedder=embedder).hits
        decision = gate.decide(kind, hits + case_hits)
        if decision.refused:
            return _refusal(decision.candidates or case_hits, question=question, kind=kind)
        answer = builders.build_syndrome(session, question, hits, case_hits)
        # 门禁放行但 builder 定不出结构化经方 → 进问诊，不把语义近邻当辨证结论端出去。
        if answer.formula_resolved is False and not intake:
            return _as_intake(answer, question)
        return answer

    decision = gate.decide(kind, hits, entity_found=_ENTITY_KIND.get(kind) in found)
    if decision.refused:
        return _refusal(decision.candidates, question=question, kind=kind)
    if kind == intent_mod.Intent.formula:
        answer = builders.build_formula(session, found["formula"][0])
        answer.top_score = max((h.score for h in hits), default=None)
        return answer
    if kind == intent_mod.Intent.herb:
        answer = builders.build_herb(session, found["herb"][0])
        answer.top_score = max((h.score for h in hits), default=None)
        return answer
    if kind == intent_mod.Intent.acupoint:
        return builders.build_acupoints(session, builders.clean_symptom_query(question), hits)
    case_hits = retriever.search(session, question, kinds={"case"}, top=3,
                                 embedder=embedder).hits
    answer = builders.build_composite(session, question, hits, case_hits, found=found)
    if answer.formula_resolved is False and not intake:
        return _as_intake(answer, question)
    return answer


def _last_user_text(session, chat_id: int) -> str | None:
    return session.scalar(
        select(ChatMessage.content["text"].as_string())
        .where(ChatMessage.session_id == chat_id, ChatMessage.role == "user")
        .order_by(ChatMessage.id.desc()).limit(1))


def build_retrieval_text(prior: str | None, question: str) -> str:
    """intake 轮：原始主诉 + 问诊摘要 → 检索句。落库的仍是摘要，拼接只用于本轮。

    纯函数、不查库：prior 由调用方查一次，检索句与回答标题共用（同一轮只读一次库）。
    Task 4 起调用点包成 client.rewrite_query(build_retrieval_text(prior, question))，
    签名保持可包裹形状、不回流查库职责。
    """
    return f"{prior}\n{question}" if prior else question


def answer_question(session, question: str, *, session_id: int | None = None,
                    llm=None, intake: bool = False) -> ChatResponse:
    client = llm or llm_mod.get_llm()
    chat = session.get(ChatSession, session_id) if session_id else None
    if chat is None:
        chat = ChatSession()
        session.add(chat)
        session.flush()

    # spec §5.2：拼接只用于意图分类与检索；落库的用户消息与 QaLog.query 仍是摘要原文。
    # prior 只查一次库，检索句与回答标题共用。
    # Task 4（spec §6.2）：intake 轮在拼接句上再包一层润色；FakeLlm 恒等返回，
    # 无 key 时行为与纯拼接完全一致，build_retrieval_text 保持不查库的纯函数签名。
    prior = _last_user_text(session, chat.id) if intake else None
    text = client.rewrite_query(build_retrieval_text(prior, question)) if intake else question
    kind = intent_mod.classify(session, text)
    answer = _answer_struct(session, text, kind, indexer_default_embedder(), intake=intake)
    answer.intent = answer.intent or kind.value
    # builders（A:275 / F:313）把喂进去的 query 原样写成 headline——intake 轮即拼接句，
    # 会随 model_dump 落进 ChatMessage 被当前端回答标题渲染。intake 轮标题回到原始主诉；
    # 拒答轮保持 REFUSAL_HEADLINE 固定文案，needs_more_info 在 intake 下不会出现。
    if intake and answer.status != "refused":
        answer.headline = prior or question
    # 问诊轮不吐 prose：正文会在「跳过」路径里重复播报追问（spec §4.1）。
    if answer.status != "needs_more_info":
        answer.prose = client.compose(answer)
    else:
        answer.prose = ""

    # spec §6.3：灰框只在「问诊轮 + 仍定不出方/仍拒答」时出现，冷拒答不生成，
    # 避免把零证据问句变成模型自由回答。内容只进 general_note，不进 sections/citations。
    if intake and (answer.status == "refused" or answer.formula_resolved is False):
        answer.general_note = client.general_note(text, answer)

    session.add(ChatMessage(session_id=chat.id, role="user", content={"text": question}))
    msg = ChatMessage(session_id=chat.id, role="assistant", content=answer.model_dump())
    session.add(msg)
    session.add(QaLog(session_id=chat.id, query=question, intent=kind.value,
                      refused=answer.status == "refused",
                      top_score=answer.top_score, hit_count=len(answer.citations)))
    session.flush()
    return ChatResponse(session_id=chat.id, message_id=msg.id, answer=answer)


def _stream_error(exc: Exception) -> dict:
    if isinstance(exc, retriever.IndexNotReady):
        return {"code": "index_not_ready", "message": "索引尚未构建，请先调用 /api/admin/reindex"}
    if isinstance(exc, retriever.EmbeddingMismatch):
        return {"code": "embedding_mismatch", "message": str(exc)}
    if isinstance(exc, ValueError):
        return {"code": "bad_request", "message": str(exc)}
    return {"code": "internal_error", "message": "生成失败"}


def stream_events(session, question: str, *, session_id: int | None = None,
                  llm=None, chunk_size: int = 20, intake: bool = False):
    try:
        resp = answer_question(session, question, session_id=session_id, llm=llm,
                               intake=intake)
        # 先提交：客户端中断时该轮仍可在历史中回放
        session.commit()
        answer = resp.answer
        yield (f"event: meta\ndata: "
               f"{json.dumps({'session_id': resp.session_id, 'intent': answer.intent, 'status': answer.status}, ensure_ascii=False)}\n\n")
        counts = Counter(c.ref_type for c in answer.citations)
        yield (f"event: progress\ndata: "
               f"{json.dumps({'total': len(answer.citations), 'by_type': dict(counts)}, ensure_ascii=False)}\n\n")
        for citation in answer.citations:
            yield f"event: citation\ndata: {citation.model_dump_json()}\n\n"
        for start in range(0, len(answer.prose), chunk_size):
            yield (f"event: token\ndata: "
                   f"{json.dumps({'text': answer.prose[start:start + chunk_size]}, ensure_ascii=False)}\n\n")
        yield f"event: done\ndata: {resp.model_dump_json()}\n\n"
    except Exception as exc:  # GeneratorExit 不继承 Exception，中断不会误报
        payload = _stream_error(exc)
        yield f"event: error\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
