"""M6 spec §4：A/F 门禁通过但无定方 → 自动问诊；冷拒答仍拒答，但带上问诊入口文案。"""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db.models import ChatMessage, ChatSession, QaLog
from app.rag import builders, service
from app.rag.gate import GateDecision
from app.rag.intent import Intent
from app.rag.llm import FakeLlm
from app.rag.schemas import Answer, Citation, Section


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr("app.rag.llm.get_llm", lambda: FakeLlm())
    monkeypatch.setattr("app.rag.service.retriever.search",
                        lambda *a, **k: SimpleNamespace(hits=[]))


def _answer(resolved: bool | None) -> Answer:
    return Answer(
        intent="A",
        headline="常年喝牛奶 小腿肿痛",
        formula_resolved=resolved,
        sections=[Section(title=builders.RELATED_TITLE, lines=["问99：小腿肿痛"]),
                  Section(title="定方", lines=builders.NO_FORMULA_LINES)],
        citations=[Citation(ref_type="case", ref_id=99, title="问99",
                            anchor="06-医案/临床问答对.md#问99", snippet="小腿肿痛")],
        top_score=0.62)


def _wire(monkeypatch, *, decision, built):
    monkeypatch.setattr("app.rag.service.gate.decide", lambda *a, **k: decision)
    monkeypatch.setattr("app.rag.service.builders.build_syndrome", lambda *a, **k: built)
    monkeypatch.setattr("app.rag.service.intent_mod.classify", lambda *a, **k: Intent.syndrome)


def _session_with(db_session, prior: str) -> ChatSession:
    chat = ChatSession()
    db_session.add(chat)
    db_session.flush()
    db_session.add(ChatMessage(session_id=chat.id, role="user", content={"text": prior}))
    db_session.flush()
    return chat


def test_missing_formula_turns_into_intake(db_session, monkeypatch):
    _wire(monkeypatch, decision=GateDecision(False), built=_answer(False))
    resp = service.answer_question(db_session, "常年喝牛奶 小腿肿痛", llm=FakeLlm())
    ans = resp.answer
    assert ans.status == "needs_more_info"
    assert ans.headline == service.INTAKE_HEADLINE
    assert ans.followup == builders.DEFAULT_FOLLOWUP
    assert ans.prose == ""                      # 问诊轮不吐正文
    assert ans.sections                         # 保留给「跳过」路径
    assert ans.citations

    # spec §8：needs_more_info 不是拒答，日志口径必须是 refused=False
    log = list(db_session.scalars(select(QaLog)))[0]
    assert log.refused is False and log.top_score == 0.62


def test_resolved_formula_stays_answered(db_session, monkeypatch):
    _wire(monkeypatch, decision=GateDecision(False), built=_answer(True))
    ans = service.answer_question(db_session, "咳嗽气喘痰白不能平躺", llm=FakeLlm()).answer
    assert ans.status == "answered"
    assert ans.prose                            # compose 照常


def test_cold_refusal_keeps_refused_but_offers_intake(db_session, monkeypatch):
    _wire(monkeypatch, decision=GateDecision(True, "below_threshold", []), built=_answer(False))
    ans = service.answer_question(db_session, "乳腺癌靶向药有哪些", llm=FakeLlm()).answer
    assert ans.status == "refused"
    assert ans.sections == []                   # FR-3：拒答不编造正文
    assert ans.followup == builders.DEFAULT_FOLLOWUP   # 拒答卡的「补充问诊再查」入口


def test_entity_refusal_gets_no_followup(db_session, monkeypatch):
    monkeypatch.setattr("app.rag.service.gate.decide",
                        lambda *a, **k: GateDecision(True, "no_exact_entity", []))
    monkeypatch.setattr("app.rag.service.intent_mod.classify", lambda *a, **k: Intent.formula)
    monkeypatch.setattr("app.rag.service.intent_mod.mentions",
                        lambda *a, **k: {})
    ans = service.answer_question(db_session, "桂枝汤", llm=FakeLlm()).answer
    assert ans.status == "refused" and ans.followup == []


def test_intake_round_never_asks_again(db_session, monkeypatch):
    _wire(monkeypatch, decision=GateDecision(False), built=_answer(False))
    chat = _session_with(db_session, "常年喝牛奶 小腿肿痛")
    ans = service.answer_question(db_session, "主诉补充（问诊卡）：脉=异常（脉沉）",
                                  session_id=chat.id, llm=FakeLlm(), intake=True).answer
    assert ans.status == "answered"
    assert ans.formula_resolved is False
