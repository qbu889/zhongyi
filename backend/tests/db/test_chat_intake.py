"""M6 spec §4：A/F 门禁通过但无定方 → 自动问诊；冷拒答仍拒答，但带上问诊入口文案。"""

import json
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
    # 钉住前提：该摘要本身不触发「泛泛主诉早退」分支（build_followup 为空，
    # 问诊卡带具体症状词），所以本用例真实守的是 _as_intake 的 formula_resolved 门；
    # 泛泛分支的 `not intake` 门由 test_intake_round_vague_summary_pins_vague_gate 钉住。
    # 若未来 build_followup 对该摘要变为非空，此断言会炸响而非静默退化。
    assert builders.build_followup("主诉补充（问诊卡）：脉=异常（脉沉）") == []
    ans = service.answer_question(db_session, "主诉补充（问诊卡）：脉=异常（脉沉）",
                                  session_id=chat.id, llm=FakeLlm(), intake=True).answer
    assert ans.status == "answered"
    assert ans.formula_resolved is False


# ---- Task 3：intake 契约与检索上下文拼接（spec §5.2） ----

def test_intake_query_carries_original_complaint(db_session, monkeypatch):
    captured: list[str] = []
    _wire(monkeypatch, decision=GateDecision(False), built=_answer(True))
    monkeypatch.setattr("app.rag.service.retriever.search",
                        lambda _s, q, **k: captured.append(q) or SimpleNamespace(hits=[]))
    chat = ChatSession()
    db_session.add(chat)
    db_session.flush()
    db_session.add(ChatMessage(session_id=chat.id, role="user",
                               content={"text": "常年喝牛奶 小腿肿痛"}))
    db_session.flush()

    service.answer_question(db_session, "主诉补充（问诊卡）：大便=异常（便溏）",
                            session_id=chat.id, llm=FakeLlm(), intake=True)
    assert captured, "intake 轮必须检索"
    assert "常年喝牛奶 小腿肿痛" in captured[0]
    assert "大便=异常（便溏）" in captured[0]


def test_stored_message_and_log_use_the_raw_summary(db_session, monkeypatch):
    _wire(monkeypatch, decision=GateDecision(False), built=_answer(True))
    chat = ChatSession()
    db_session.add(chat)
    db_session.flush()
    summary = "主诉补充（问诊卡）：脉=异常（脉沉）"
    service.answer_question(db_session, summary, session_id=chat.id, llm=FakeLlm(), intake=True)

    # brief 原文漏了 role 过滤：assistant 行的 content 是 Answer 载荷、无 text 键，
    # as_string() 恒为 None 会污染断言；意图是断言「落库的用户消息」，补 role 条件。
    # 评审 Minor 3：显式 order_by，别让 texts[-1] 依赖物理行序。
    texts = list(db_session.scalars(select(ChatMessage.content["text"].as_string())
                                    .where(ChatMessage.session_id == chat.id,
                                           ChatMessage.role == "user")
                                    .order_by(ChatMessage.id)))
    assert texts[-1] == summary
    assert [row.query for row in db_session.scalars(select(QaLog))] == [summary]


def test_assistant_payload_does_not_leak_stitched_retrieval_text(db_session, monkeypatch):
    """评审 Important（修复轮 1）：拼接句不得经 headline 落库、在前端可见（spec §5.2）。

    照抄 builders.py:275/313 的契约——A/F 回答标题就是 service 喂进去的 query
    （headline=query）。`_answer` 桩自带标题恰是原始主诉，不这样仿写就复现不出
    service 编排层的泄漏；桩只钉边界件，断言全部落在 service 的落库行为上。
    """
    def build_syndrome_with_query_headline(_session, query, *_args, **_kwargs):
        answer = _answer(True)
        answer.headline = query
        return answer

    _wire(monkeypatch, decision=GateDecision(False), built=_answer(True))
    monkeypatch.setattr("app.rag.service.builders.build_syndrome",
                        build_syndrome_with_query_headline)

    chat = _session_with(db_session, "常年喝牛奶 小腿肿痛")
    summary = "主诉补充（问诊卡）：大便=异常（便溏）"
    stitched = "常年喝牛奶 小腿肿痛\n" + summary
    resp = service.answer_question(db_session, summary, session_id=chat.id,
                                   llm=FakeLlm(), intake=True)

    assistant = db_session.get(ChatMessage, resp.message_id)
    assert assistant.role == "assistant"
    # json.dumps 会把换行转义成反斜杠+n，故用与载荷一致的转义形态比对整段字符串。
    payload = json.dumps(assistant.content, ensure_ascii=False)
    assert json.dumps(stitched, ensure_ascii=False)[1:-1] not in payload
    assert assistant.content["headline"] == "常年喝牛奶 小腿肿痛"


# ---- Task 2 评审遗留：F 类两条新行为 + _as_intake 真实 build_followup 分支 ----

def _wire_composite(monkeypatch, *, decision, built=None):
    """F 类不依赖真实语料的方名命中：classify 钉成 composite、mentions 打桩为 {}。"""
    monkeypatch.setattr("app.rag.service.intent_mod.classify",
                        lambda *a, **k: Intent.composite)
    monkeypatch.setattr("app.rag.service.intent_mod.mentions", lambda *a, **k: {})
    monkeypatch.setattr("app.rag.service.gate.decide", lambda *a, **k: decision)
    if built is not None:
        built.intent = "F"
        monkeypatch.setattr("app.rag.service.builders.build_composite",
                            lambda *a, **k: built)


def test_composite_refusal_stays_refused_with_followup(db_session, monkeypatch):
    _wire_composite(monkeypatch, decision=GateDecision(True, "below_threshold", []))
    ans = service.answer_question(db_session, "咳嗽气喘以及乏力", llm=FakeLlm()).answer
    assert ans.status == "refused" and ans.intent == "F"
    assert ans.sections == []             # FR-3：拒答不编造正文
    assert ans.followup                   # 拒答卡必须带「补充问诊再查」入口
    assert ans.followup == builders.DEFAULT_FOLLOWUP


def test_composite_missing_formula_turns_into_intake(db_session, monkeypatch):
    _wire_composite(monkeypatch, decision=GateDecision(False), built=_answer(False))
    ans = service.answer_question(db_session, "咳嗽气喘以及乏力", llm=FakeLlm()).answer
    assert ans.status == "needs_more_info"
    assert ans.headline == service.INTAKE_HEADLINE
    assert ans.formula_resolved is False
    assert ans.sections and ans.prose == ""
    assert list(db_session.scalars(select(QaLog)))[0].refused is False   # spec §8


def test_as_intake_uses_nonempty_build_followup_and_keeps_sections(db_session, monkeypatch):
    # 泛泛主诉走 composite（syndrome 会被早退分支截住，到不了 _as_intake）：
    # 前提钉住——build_followup("我不舒服") 非空，本用例验的是首个操作数，不是回落。
    assert builders.build_followup("我不舒服")
    _wire_composite(monkeypatch, decision=GateDecision(False), built=_answer(False))
    ans = service.answer_question(db_session, "我不舒服", llm=FakeLlm()).answer
    assert ans.status == "needs_more_info"
    assert ans.followup == builders.DEFAULT_FOLLOWUP
    assert ans.sections                   # 「跳过」路径要能复用载荷


def test_intake_round_vague_summary_pins_vague_gate(db_session, monkeypatch):
    # 无历史可拼 → 检索句即摘要本身；摘要触发「泛泛主诉早退」分支
    # （build_followup 非空），真实钉住 kind==syndrome and not intake 的 `not intake` 门。
    assert builders.build_followup("我不舒服")
    _wire(monkeypatch, decision=GateDecision(False), built=_answer(False))
    ans = service.answer_question(db_session, "我不舒服", llm=FakeLlm(), intake=True).answer
    assert ans.status == "answered"
    assert ans.formula_resolved is False  # 前提：无门则必进 needs_more_info

    # 对照组：同一句不带 intake → 早退分支生效，needs_more_info 且无 sections
    control = service.answer_question(db_session, "我不舒服", llm=FakeLlm()).answer
    assert control.status == "needs_more_info" and control.sections == []


# ---- Task 4：检索句润色与 general_note 灰框触发（spec §6.3） ----

class _NoteLlm(FakeLlm):
    def __init__(self):
        self.note_calls = 0

    def general_note(self, query, answer):
        self.note_calls += 1
        return "通用框架说明：还需观察汗出与二便；请及时面诊。"


def test_note_only_on_intake_round(db_session, monkeypatch):
    from app.db.models import ChatSession

    _wire(monkeypatch, decision=GateDecision(False), built=_answer(False))
    llm = _NoteLlm()
    cold = service.answer_question(db_session, "常年喝牛奶 小腿肿痛", llm=llm).answer
    assert cold.status == "needs_more_info" and cold.general_note is None
    assert llm.note_calls == 0

    chat = ChatSession()
    db_session.add(chat)
    db_session.flush()
    db_session.add(ChatMessage(session_id=chat.id, role="user",
                               content={"text": "常年喝牛奶 小腿肿痛"}))
    db_session.flush()
    # brief 原文两轮共用同一个 built 桩：冷轮的 _as_intake 就地改写该对象，
    # 暖轮拿到的桩已带 needs_more_info，`warm.status == "answered"` 必红。
    # 生产里 build_syndrome 每轮新建 Answer，不存在共享突变——这里重接一个
    # 新桩复刻生产语义，断言本身一字未改（评审前请核对本注释与提交信息）。
    _wire(monkeypatch, decision=GateDecision(False), built=_answer(False))
    warm = service.answer_question(db_session, "主诉补充（问诊卡）：脉=异常（脉沉）",
                                   session_id=chat.id, llm=llm, intake=True).answer
    assert warm.status == "answered"
    assert warm.formula_resolved is False
    assert warm.general_note.startswith("通用框架说明")
    assert llm.note_calls == 1
    # D1 红线（spec §6.3）：灰框文案只允许落在 general_note，不得混进 prose/sections。
    assert "通用框架说明" not in warm.prose
    assert "通用框架说明" not in "".join(l for sec in warm.sections for l in sec.lines)


def test_cold_refusal_gets_no_note(db_session, monkeypatch):
    _wire(monkeypatch, decision=GateDecision(True, "below_threshold", []), built=_answer(False))
    llm = _NoteLlm()
    ans = service.answer_question(db_session, "乳腺癌靶向药有哪些", llm=llm).answer
    assert ans.status == "refused" and ans.general_note is None
    assert llm.note_calls == 0


def test_intake_refusal_gets_note(db_session, monkeypatch):
    # spec §5.3/§10 边界：intake 轮仍被门禁拒绝 → refused + 灰框（冷拒答的对照面）。
    # brief Step 5 未列此例，按 spec 验收清单补上，钉住触发条件的 `status == "refused"` 分支。
    _wire(monkeypatch, decision=GateDecision(True, "below_threshold", []), built=_answer(False))
    chat = _session_with(db_session, "常年喝牛奶 小腿肿痛")
    llm = _NoteLlm()
    ans = service.answer_question(db_session, "主诉补充（问诊卡）：脉=异常（脉沉）",
                                  session_id=chat.id, llm=llm, intake=True).answer
    assert ans.status == "refused"
    assert ans.general_note.startswith("通用框架说明")
    assert llm.note_calls == 1


def test_intake_retrieval_consumes_rewritten_text(db_session, monkeypatch):
    # 润色接线点：service 必须把 rewrite_query 的输出喂给检索，而不是原始拼接句
    # （FakeLlm 恒等，Task 3 用例证不了这一层；这里用非恒等桩钉住调用顺序）。
    class _RewriteLlm(FakeLlm):
        def rewrite_query(self, text):
            return "润色后的检索句"

    captured: list[str] = []
    _wire(monkeypatch, decision=GateDecision(False), built=_answer(True))
    monkeypatch.setattr("app.rag.service.retriever.search",
                        lambda _s, q, **k: captured.append(q) or SimpleNamespace(hits=[]))
    chat = _session_with(db_session, "常年喝牛奶 小腿肿痛")
    service.answer_question(db_session, "主诉补充（问诊卡）：大便=异常（便溏）",
                            session_id=chat.id, llm=_RewriteLlm(), intake=True)
    assert captured and all(q == "润色后的检索句" for q in captured)


# ---- M6 终审修复波 ----

def test_no_key_chain_never_calls_httpx_post(db_session, monkeypatch):
    """终审 Important 2（spec §10 逐字点名，此前只交付了前半句）。

    无 key（FakeLlm）→ general_note is None 早已钉住；此例把 llm 模块的 httpx.post
    换成 AssertionError 陷阱，再跑 intake answered 与 intake refused 两轮全链路
    （classify/检索/构建/rewrite_query/compose/general_note 触发点全过一遍）——
    两跑全绿即证明该链路对 httpx.post 零调用。
    """
    def _trap(*_args, **_kwargs):
        raise AssertionError("无 key（FakeLlm）链路不得发起任何 httpx.post 网络调用")

    monkeypatch.setattr("app.rag.llm.httpx.post", _trap)

    _wire(monkeypatch, decision=GateDecision(False), built=_answer(False))
    answered = service.answer_question(
        db_session, "主诉补充（问诊卡）：脉=异常（脉沉）",
        session_id=_session_with(db_session, "常年喝牛奶 小腿肿痛").id,
        llm=FakeLlm(), intake=True).answer
    assert answered.status == "answered"
    assert answered.general_note is None

    _wire(monkeypatch, decision=GateDecision(True, "below_threshold", []), built=_answer(False))
    refused = service.answer_question(
        db_session, "主诉补充（问诊卡）：大便=异常（便溏）",
        session_id=_session_with(db_session, "常年喝牛奶 小腿肿痛").id,
        llm=FakeLlm(), intake=True).answer
    assert refused.status == "refused"
    assert refused.general_note is None


def test_last_user_text_skips_stored_summary_lines(db_session, monkeypatch):
    """终审 Important 3（裁决 b）+ Important 4：重试轮的 prior 必须是原始主诉。

    账本 Task 5「Task 7 真机验收必须钉」的断线重试退化：首轮 intake 已把摘要落库，
    重试轮再发同一摘要时 _last_user_text 若取「最后一条 user」就得到「摘要\\n摘要」。
    修法是在 Python 侧从最新往回筛，跳过以 INTAKE_SUMMARY_PREFIX 开头的行——
    要能继续往前找，而不是直接返回 None。
    """
    # Important 4：后端唯一出处，逐字 = spec 固定文案（与前端 lib/intake.ts 常量对齐）。
    assert service.INTAKE_SUMMARY_PREFIX == "主诉补充（问诊卡）："

    captured: list[str] = []
    _wire(monkeypatch, decision=GateDecision(False), built=_answer(True))
    monkeypatch.setattr("app.rag.service.retriever.search",
                        lambda _s, q, **k: captured.append(q) or SimpleNamespace(hits=[]))
    chat = _session_with(db_session, "常年喝牛奶 小腿肿痛")
    summary = f"{service.INTAKE_SUMMARY_PREFIX}\n基准：脉=异常（脉沉）"
    db_session.add(ChatMessage(session_id=chat.id, role="user", content={"text": summary}))
    db_session.flush()

    resp = service.answer_question(db_session, summary, session_id=chat.id,
                                   llm=FakeLlm(), intake=True)
    # headline = prior or question：断它等于直接断 _last_user_text 取到了真正的原始主诉。
    assert resp.answer.headline == "常年喝牛奶 小腿肿痛"
    assert captured and all("常年喝牛奶 小腿肿痛" in q for q in captured)
    assert not any(q.startswith(f"{summary}\n") for q in captured)  # 不再是「摘要\n摘要」


def test_prior_falls_back_to_none_when_only_summaries_stored(db_session, monkeypatch):
    # 边界（终审 Important 3）：全会话只有摘要轮时继续往前找不到原始主诉 →
    # prior 为 None，build_retrieval_text 退化为摘要本身（spec §5.2 的兜底语义），不报错。
    captured: list[str] = []
    _wire(monkeypatch, decision=GateDecision(False), built=_answer(True))
    monkeypatch.setattr("app.rag.service.retriever.search",
                        lambda _s, q, **k: captured.append(q) or SimpleNamespace(hits=[]))
    only_summary = f"{service.INTAKE_SUMMARY_PREFIX}\n基准：汗=异常（自汗）"
    chat = _session_with(db_session, only_summary)
    retry = f"{service.INTAKE_SUMMARY_PREFIX}\n基准：脉=异常（脉沉）"
    service.answer_question(db_session, retry, session_id=chat.id,
                            llm=FakeLlm(), intake=True)
    assert captured and captured[0] == retry
