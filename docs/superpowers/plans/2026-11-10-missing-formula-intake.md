# 无定方引导问诊与灰框兜底（M6）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A/F 类「门禁通过但没有落到结构化经方」时自动展开问诊卡，提交后带原始主诉重查且不再二次追问，重查仍无方时如实呈现并只在 `general_note` 灰框给通用框架说明。

**Architecture:** builder 只负责如实标注 `formula_resolved`，`service` 据此决定对话状态（`needs_more_info` / `answered` / `refused`）；`ChatRequest.intake` 让服务端把「上一条用户消息 + 问诊摘要」拼成检索句；LLM 只在 `rewrite_query` 与 `general_note` 两个位置出现，无 key 时整条链路零网络。

**Tech Stack:** FastAPI + SQLAlchemy + pgvector + pydantic v2；Next.js 16 App Router + React 19 + Vitest + Playwright；BGE-M3 走 `EMBED_BACKEND` 开关。

**Spec:** [docs/superpowers/specs/2026-11-10-missing-formula-intake-design.md](../specs/2026-11-10-missing-formula-intake-design.md)

## Global Constraints

- 不新增任何 Python / 前端依赖；单测不联网、不下模型（`FakeLlm` + `monkeypatch`）。
- **不得为了让测试变绿而放宽或删除既有断言**；因新规则必须改写的断言，要在提交信息里写清原因。
- 默认 `HashingEmbedder` 路径必须保持全绿；`refusal_threshold=0.30` / `refusal_threshold_bge_m3=0.55` 不动。
- 真实 LLM 只在显式 `LLM_API_KEY` 后出现；`general_note` 不得进入 `sections/citations/定方`，不挂角标。
- 固定文案（逐字）：`本地库未定出对应经方`、`相关条文（语义近邻，未构成辨证）`、`信息还不够，先按十问补充：`、`通用框架说明（非本库内容）：`、`本地库未收录该问题对应的方/药/穴证据。`
- 端到端只动 `zhongyi_e2e`，后端固定 8001（8000 是无关的长期本地应用，绝不可复用/重启/kill）；前端必须用 `http://localhost:3000`。
- `git add` 只加明确列出的路径，禁止 `git add -A`；不 push、不开 PR（需用户明确开口）。
- Playwright 用 `PW_BROWSER_CHANNEL=chrome`，不下载浏览器。

## File Structure

| 文件 | 责任 | 动作 |
|---|---|---|
| `backend/app/rag/schemas.py` | `Answer` 契约：新增 `formula_resolved` | Modify |
| `backend/app/rag/builders.py` | 如实标注有没有定出方；无定方文案与「相关条文」标题；`DEFAULT_FOLLOWUP` 常量 | Modify |
| `backend/app/rag/service.py` | 对话状态编排：自动问诊、intake 上下文、灰框触发、prose 抑制 | Modify |
| `backend/app/rag/llm.py` | `LlmClient` 三方法协议 + `FakeLlm` 降级 + OpenAI 兼容实现 | Modify |
| `backend/app/rag/schemas.py` / `backend/app/api/chat.py` | `ChatRequest.intake` 透传 | Modify |
| `backend/tests/db/test_formula_flag.py` | builder 标注 | Create |
| `backend/tests/db/test_chat_intake.py` | 状态机与 intake 契约 | Create |
| `backend/tests/unit/test_rag_llm.py` | 模型三方法与失败回退 | Modify |
| `frontend/lib/types.ts` | `formula_resolved` | Modify |
| `frontend/lib/sse.ts` / `frontend/lib/chatReducer.ts` / `frontend/lib/history.ts` | `intake` 参数、`displayQuestion`、`intakeOpen` | Modify |
| `frontend/components/chat/useChatTurn.ts` / `ChatPanel.tsx` | 提交带 intake、跳过路径、拒答卡入口 | Modify |
| `frontend/components/chat/AnswerBody.tsx` / `RefusalCard.tsx` | 无定方横幅、候选 `data-testid`、灰框 | Modify |
| `frontend/tests/unit/*` | 单测 | Modify/Create |
| `frontend/e2e/chat.spec.ts` | 候选 chips 选择器改用 `data-testid` | Modify |
| `docs/需求文档-RAG系统.md` / `PIPELINE.md` | 回写 FR-5/§6.3/D1 与验收记录 | Modify |

---

### Task 1: builder 如实标注「有没有定出方」

**Files:**
- Modify: `backend/app/rag/schemas.py:25-38`
- Modify: `backend/app/rag/builders.py`（`build_followup` / `build_syndrome` / `build_composite`）
- Create: `backend/tests/db/test_formula_flag.py`

**Interfaces:**
- Consumes: `Answer`、`Section`、`Citation`、`Hit`、`Case.treatment_formula_ids`、`_treatment_section`
- Produces: `Answer.formula_resolved: bool | None`；`builders.DEFAULT_FOLLOWUP: list[str]`；`builders.NO_FORMULA_LINES: list[str]`；`builders.RELATED_TITLE: str`

- [ ] **Step 1: 写失败测试**

创建 `backend/tests/db/test_formula_flag.py`：

```python
"""M6：builder 必须如实标出「检索到了东西但没有落到结构化经方」。"""

from app.db.models import Case, Formula
from app.rag import builders
from app.rag.gate import DISCLAIMER
from app.search.query import MATCH_EXACT, Hit


def _case_hit(case_id: int, score: float = 0.62) -> Hit:
    return Hit("case", case_id, "问99", "问99｜小腿肿痛", score, "vector",
               "06-医案/临床问答对.md#问99")


def _formula_hit(formula_id: int) -> Hit:
    return Hit("formula", formula_id, "桂枝汤", "", 1.0, MATCH_EXACT, "")


def _case(session, formula_ids: list[int]) -> Case:
    case = Case(no="问99", category="测试", chief_complaint="小腿肿痛",
                pathogenesis="测试", treatment="测试", tips=None,
                treatment_formula_ids=formula_ids, added_herbs=[])
    session.add(case)
    session.flush()
    return case


def _formula(session, name: str = "桂枝汤") -> Formula:
    formula = Formula(canonical_name=name, anchor="candidate")
    session.add(formula)
    session.flush()
    return formula


def test_syndrome_without_formula_is_marked_unresolved(db_session):
    case = _case(db_session, [])
    ans = builders.build_syndrome(db_session, "常年喝牛奶 小腿肿痛",
                                  [_case_hit(case.id)], [_case_hit(case.id)])
    assert ans.formula_resolved is False
    assert ans.sections[0].title == builders.RELATED_TITLE
    assert ans.sections[1].lines == builders.NO_FORMULA_LINES


def test_syndrome_with_case_formula_is_resolved(db_session):
    formula = _formula(db_session)
    case = _case(db_session, [formula.id])
    ans = builders.build_syndrome(db_session, "咳嗽气喘痰白不能平躺",
                                  [_case_hit(case.id)], [_case_hit(case.id)])
    assert ans.formula_resolved is True
    assert ans.sections[0].title == "辨证"
    assert ans.sections[1].lines[0].startswith("治：")


def test_syndrome_with_exact_formula_hit_is_resolved(db_session):
    formula = _formula(db_session, "麻黄汤")
    # case_hit 分数低于 0.30 时不采信医案，只认整名精确的方剂 hit
    low_case = Hit("case", 999, "问999", "", 0.2, "vector", "")
    ans = builders.build_syndrome(db_session, "麻黄汤", [_formula_hit(formula.id)], [low_case])
    assert ans.formula_resolved is True
    assert ans.sections[0].title == "辨证"
    assert ans.sections[1].lines[0].startswith("治：") and "麻黄汤" in ans.sections[1].lines[0]


def test_entity_intents_are_not_applicable(db_session):
    formula = _formula(db_session, "甘草汤")
    assert builders.build_formula(db_session, formula.id).formula_resolved is None
    assert builders.build_followup("我不舒服") == builders.DEFAULT_FOLLOWUP


def test_composite_resolution_follows_formula_mention(db_session):
    formula = _formula(db_session, "桂枝汤")
    case = _case(db_session, [])
    hits, case_hits = [_case_hit(case.id)], [_case_hit(case.id)]

    unresolved = builders.build_composite(db_session, "小腿肿痛配合风池穴", hits, case_hits,
                                          found={})
    assert unresolved.formula_resolved is False
    assert unresolved.sections[0].title == builders.RELATED_TITLE

    resolved = builders.build_composite(db_session, "桂枝汤配合风池穴", hits, case_hits,
                                        found={"formula": (formula.id, "桂枝汤")})
    assert resolved.formula_resolved is True
    assert resolved.sections[0].title == "辨证"
```

- [ ] **Step 2: 跑到失败**

Run: `cd backend && .venv/bin/python -m pytest tests/db/test_formula_flag.py -q`
Expected: FAIL —`AttributeError: 'Answer' object has no attribute 'formula_resolved'`（或 `AttributeError: module 'app.rag.builders' has no attribute 'RELATED_TITLE'`）

- [ ] **Step 3: 加字段**

`backend/app/rag/schemas.py` 的 `Answer` 内，`top_score` 之前插入：

```python
    # M6：A/F 是否落到结构化经方。None=不适用（B/C/D/E 与拒答），
    # False=检索到了但定不出方（交给 service 决定是否进入问诊）。
    formula_resolved: bool | None = None
```

- [ ] **Step 4: 加常量并改 `build_followup`**

`backend/app/rag/builders.py`，在 `_INCOMPLETE_HINT` 下方加：

```python
RELATED_TITLE = "相关条文（语义近邻，未构成辨证）"
NO_FORMULA_LINES = ["本地库未定出对应经方"]
DEFAULT_FOLLOWUP = [
    "主要不适在哪个部位？（头项/胸胁/脘腹/四肢/全身）",
    "有无恶寒发热、汗出、口渴？大便、小便与平时相比如何？",
    "睡眠、胃口、精神怎样？起病多久了？",
]
```

并把 `build_followup` 末尾的三条字面量换成常量：

```python
def build_followup(query: str) -> list[str]:
    """FR-5：只有泛泛主诉（「不舒服/难受」）或空问句才追问；具体症状词不拦。"""
    core = _FILLER.sub("", qmod.normalize_query(query))
    if core and _VAGUE_WORDS.sub("", core):
        return []
    return list(DEFAULT_FOLLOWUP)
```

- [ ] **Step 5: 改 `build_syndrome`**

```python
def build_syndrome(session, query: str, hits, case_hits) -> Answer:
    case_hit = next((h for h in case_hits if h.ref_type == "case" and h.score >= 0.30), None)
    citations = [citation_from_hit(h) for h in hits[:3]]
    treatment = None
    dose_complete = None
    if case_hit is not None:
        case = session.get(Case, case_hit.ref_id)
        treatment, dose_complete = _treatment_section(
            session, list(case.treatment_formula_ids or []))
        citations.insert(0, Citation(ref_type="case", ref_id=case.id, title=case.no,
                                     anchor=anchor_mod.case_anchor(case.no)))
    else:
        # 没有够分的医案时，只认整名精确的方剂 hit；向量近邻不能当作定方依据
        formula_hit = next((h for h in hits if h.ref_type == "formula"
                            and h.match == MATCH_EXACT), None)
        if formula_hit is not None:
            treatment, dose_complete = _treatment_section(session, [formula_hit.ref_id])

    # 定不出方时，Top-3 只是语义近邻，不能顶着「辨证」的名义端出去（M6 spec §7）。
    resolved = treatment is not None
    sections = [Section(title="辨证" if resolved else RELATED_TITLE,
                        lines=[f"{h.title}：{h.snippet}" for h in hits[:3]]
                        or ["本地库未检索到对应条文"])]
    if resolved:
        sections.insert(1, treatment)
    else:
        sections.insert(1, Section(title="定方", lines=list(NO_FORMULA_LINES)))
    if case_hit is not None and case.tips:
        sections.append(Section(title="调护", lines=[case.tips]))
    if dose_complete is False:
        sections.append(Section(title="提示", lines=[_INCOMPLETE_HINT]))
    return Answer(intent="A", headline=query, sections=sections, citations=citations,
                  dose_complete=dose_complete, disclaimer=DISCLAIMER,
                  formula_resolved=resolved,
                  top_score=_top_score(hits, case_hits))
```

> 注意：`case.tips` 只在 `case_hit is not None` 时读；原实现把「调护」插在 `case_hit` 分支里，重写后顺序为 辨证 → 定方 → 调护 → 提示，与既有 `test_rag_syndrome` / `test_rag_acceptance` 的断言（只看 `body` 是否含方名、只看 `dose_complete`）一致。

- [ ] **Step 6: 改 `build_composite`（整函数替换）**

```python
def build_composite(session, query: str, hits, case_hits, found=None) -> Answer:
    """组合问句：实体用 mentions 解析（整句检索命中不了「桂枝汤配合风池穴」里的正名）。"""
    found = intent_mod.mentions(session, query) if found is None else found
    syndrome = build_syndrome(session, query, hits, case_hits)
    # F 类只认「组成」里点名的方；辨证链内部定出但没展示的方不算定出（spec §5.4）。
    resolved = "formula" in found
    sections = [Section(title="辨证" if resolved else RELATED_TITLE,
                        lines=syndrome.sections[0].lines)]
    citations = list(syndrome.citations)

    dose_complete = None
    # 辨证链的定方剂量不在组合段展示，只有「组成」里点名的方参与 dose_complete。
    if resolved:
        built = build_formula(session, found["formula"][0])
        sections.append(Section(title="组成", lines=built.sections[0].lines))
        citations.extend(built.citations)
        dose_complete = built.dose_complete

    if "acupoint" in found:
        point = session.get(Acupoint, found["acupoint"][0])
        sections.append(Section(title="取穴",
                                lines=_acupoint_lines({point.name: point}, [point.name])))
        citations.append(Citation(
            ref_type="acupoint", ref_id=point.id, title=point.name,
            anchor=anchor_mod.acupoint_anchor(point.name, point.meridian)))
    else:
        acupoints = build_acupoints(session, query, hits)
        sections.append(Section(title="取穴", lines=acupoints.sections[0].lines))
        citations.extend(acupoints.citations)

    if dose_complete is False:
        sections.append(Section(title="提示", lines=[_INCOMPLETE_HINT]))
    return Answer(intent="F", headline=query, sections=sections, citations=citations,
                  dose_complete=dose_complete, disclaimer=DISCLAIMER,
                  formula_resolved=resolved,
                  top_score=_top_score(hits, case_hits))
```

- [ ] **Step 7: 跑测试**

Run: `cd backend && .venv/bin/python -m pytest tests/db/test_formula_flag.py tests/db/test_rag_syndrome.py tests/db/test_rag_builders.py tests/db/test_rag_acceptance.py -q`
Expected: PASS（`test_rag_syndrome.py:27` 的 `"辨证" in titles` 由「桂枝汤配合风池穴」的 `found["formula"]` 继续满足）

- [ ] **Step 8: 提交**

```bash
git add backend/app/rag/schemas.py backend/app/rag/builders.py backend/tests/db/test_formula_flag.py
git commit -m "feat(m6): Answer 标注 formula_resolved，无定方时改称相关条文并如实说明未定出经方"
```

---

### Task 2: service 自动问诊与冷拒答的 followup

**Files:**
- Modify: `backend/app/rag/service.py:38-81`
- Create: `backend/tests/db/test_chat_intake.py`

**Interfaces:**
- Consumes: `Answer.formula_resolved`、`builders.DEFAULT_FOLLOWUP`、`builders.build_followup`、`gate.decide`
- Produces: `service.INTAKE_HEADLINE: str`；`service._as_intake(answer, question) -> Answer`；`_answer_struct(session, question, kind, embedder, *, intake=False)`

- [ ] **Step 1: 写失败测试**

创建 `backend/tests/db/test_chat_intake.py`：

```python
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
```

- [ ] **Step 2: 跑到失败**

Run: `cd backend && .venv/bin/python -m pytest tests/db/test_chat_intake.py -q`
Expected: FAIL —`AttributeError: module 'app.rag.service' has no attribute 'INTAKE_HEADLINE'`

- [ ] **Step 3: 实现状态编排**

`backend/app/rag/service.py`：

```python
INTAKE_HEADLINE = "信息还不够，先按十问补充："


def _as_intake(answer, question: str):
    """把「有证据但定不出方」的回答改写成问诊轮：载荷保留，正文不吐（spec §4.1）。"""
    answer.status = "needs_more_info"
    answer.headline = INTAKE_HEADLINE
    answer.followup = builders.build_followup(question) or list(builders.DEFAULT_FOLLOWUP)
    return answer


def _refusal(hits, *, question: str = "", kind=None):
    answer = Answer(intent="", status="refused", headline=gate.REFUSAL_HEADLINE,
                    candidates=[builders.citation_from_hit(h) for h in hits[:3]],
                    disclaimer=gate.DISCLAIMER,
                    top_score=max((h.score for h in hits), default=None))
    # 拒答卡上的「补充问诊再查」入口只在 A/F 可用：实体类问句补问也救不回来。
    if kind in (intent_mod.Intent.syndrome, intent_mod.Intent.composite):
        answer.followup = builders.build_followup(question) or list(builders.DEFAULT_FOLLOWUP)
    return answer
```

`_answer_struct` 签名加 `*, intake: bool = False`，并把 A/F 两处出口改成：

```python
    if kind == intent_mod.Intent.syndrome:
        if not intake:
            followup = builders.build_followup(question)
            if followup:
                return Answer(intent=kind.value, status="needs_more_info",
                              headline=INTAKE_HEADLINE, followup=followup,
                              disclaimer=gate.DISCLAIMER)

    found = intent_mod.mentions(session, question)
    kinds = _KINDS[kind]
    hits = retriever.search(session, question, kinds=kinds, top=10, embedder=embedder).hits
    if kind == intent_mod.Intent.syndrome:
        case_hits = retriever.search(session, question, kinds={"case"}, top=3,
                                     embedder=embedder).hits
        decision = gate.decide(kind, hits + case_hits)
        if decision.refused:
            return _refusal(decision.candidates or case_hits, question=question, kind=kind)
        answer = builders.build_syndrome(session, question, hits, case_hits)
        if answer.formula_resolved is False and not intake:
            return _as_intake(answer, question)
        return answer
```

其余分支：`_refusal(...)` 调用处补 `question=question, kind=kind`；组合类在 `build_composite` 之后加同一道判断：

```python
    case_hits = retriever.search(session, question, kinds={"case"}, top=3,
                                 embedder=embedder).hits
    answer = builders.build_composite(session, question, hits, case_hits, found=found)
    if answer.formula_resolved is False and not intake:
        return _as_intake(answer, question)
    return answer
```

`answer_question` 里 prose 只在非问诊轮生成：

```python
    if answer.status != "needs_more_info":
        answer.prose = (llm or llm_mod.get_llm()).compose(answer)
    else:
        answer.prose = ""
```

- [ ] **Step 4: 跑测试**

Run: `cd backend && .venv/bin/python -m pytest tests/db/test_chat_intake.py tests/db/test_chat_api.py tests/db/test_rag_acceptance.py tests/db/test_rag_syndrome.py -q`
Expected: PASS。若 `test_chat_api.py::test_chat_asks_followup_for_vague_question` 因 `headline` 文案变化而失败，**只改断言里的文案常量**（`sections == []` 与 `len(followup) == 3` 必须原样保留），并在提交信息写明是文案统一。

- [ ] **Step 5: 提交**

```bash
git add backend/app/rag/service.py backend/tests/db/test_chat_intake.py backend/tests/db/test_chat_api.py
git commit -m "feat(m6): A/F 无定方自动进入问诊，冷拒答保留拒答语义并带问诊入口"
```

---

### Task 3: `intake` 契约与检索上下文拼接

**Files:**
- Modify: `backend/app/rag/schemas.py`（`ChatRequest`）
- Modify: `backend/app/rag/service.py`（`answer_question` / `stream_events`）
- Modify: `backend/app/api/chat.py`
- Modify: `backend/tests/db/test_chat_intake.py`、`backend/tests/db/test_chat_api.py`

**Interfaces:**
- Consumes: `ChatMessage.content["text"]`、`service._answer_struct(..., intake=...)`
- Produces: `ChatRequest.intake: bool`；`service.answer_question(session, question, *, session_id=None, llm=None, intake=False)`；`service.stream_events(session, question, *, session_id=None, llm=None, chunk_size=20, intake=False)`；`service.build_retrieval_text(prior: str | None, question: str) -> str`（不查库的纯函数；查库由 `answer_question` 用 `_last_user_text` 做一次，`prior` 同时供检索句与 `headline` 使用。本任务只做规则拼接，模型润色在 Task 4 接入）

- [ ] **Step 1: 写失败测试（追加到 `test_chat_intake.py`）**

```python
def test_intake_query_carries_original_complaint(db_session, monkeypatch):
    from app.db.models import ChatSession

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
    from app.db.models import ChatSession

    _wire(monkeypatch, decision=GateDecision(False), built=_answer(True))
    chat = ChatSession()
    db_session.add(chat)
    db_session.flush()
    summary = "主诉补充（问诊卡）：脉=异常（脉沉）"
    service.answer_question(db_session, summary, session_id=chat.id, llm=FakeLlm(), intake=True)

    texts = list(db_session.scalars(select(ChatMessage.content["text"].as_string())
                                    .where(ChatMessage.session_id == chat.id)))
    assert texts[-1] == summary
    assert [row.query for row in db_session.scalars(select(QaLog))] == [summary]
```

- [ ] **Step 2: 跑到失败**

Run: `cd backend && .venv/bin/python -m pytest tests/db/test_chat_intake.py -q`
Expected: FAIL —`TypeError: answer_question() got an unexpected keyword argument 'intake'`

- [ ] **Step 3: 加请求字段**

`backend/app/rag/schemas.py`：

```python
class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    session_id: int | None = None
    # M6：问诊摘要回填轮。True 时服务端把「上一条用户消息 + 摘要」拼成检索句，
    # 并且该轮不再自动进入 needs_more_info（spec §5.1/§5.3）。
    intake: bool = False
```

- [ ] **Step 4: 服务端拼接检索句**

`backend/app/rag/service.py`：

```python
def _last_user_text(session, chat_id: int) -> str | None:
    return session.scalar(
        select(ChatMessage.content["text"].as_string())
        .where(ChatMessage.session_id == chat_id, ChatMessage.role == "user")
        .order_by(ChatMessage.id.desc()).limit(1))


def build_retrieval_text(prior: str | None, question: str) -> str:
    """intake 轮：原始主诉 + 问诊摘要 → 检索句。纯函数，不查库。

    落库的仍是摘要，拼接只用于本轮的分类与检索；headline 由调用方用同一个 prior 覆写，
    避免拼接句经 builders 写进 assistant 载荷（spec §5.2）。
    """
    return f"{prior}\n{question}" if prior else question
```

`answer_question` 改为：

```python
def answer_question(session, question: str, *, session_id: int | None = None,
                    llm=None, intake: bool = False) -> ChatResponse:
    client = llm or llm_mod.get_llm()
    chat = session.get(ChatSession, session_id) if session_id else None
    if chat is None:
        chat = ChatSession()
        session.add(chat)
        session.flush()

    prior = _last_user_text(session, chat.id) if intake else None
    text = build_retrieval_text(prior, question) if intake else question
    kind = intent_mod.classify(session, text)
    answer = _answer_struct(session, text, kind, indexer_default_embedder(), intake=intake)
    answer.intent = answer.intent or kind.value
    if intake and answer.status != "refused":
        answer.headline = prior or question
    if answer.status != "needs_more_info":
        answer.prose = client.compose(answer)
    else:
        answer.prose = ""

    session.add(ChatMessage(session_id=chat.id, role="user", content={"text": question}))
    ...
    session.add(QaLog(session_id=chat.id, query=question, intent=kind.value, ...))
```

`stream_events` 增加 `intake: bool = False` 并透传给 `answer_question`。

- [ ] **Step 5: API 透传**

`backend/app/api/chat.py`：

```python
        resp = answer_question(session, payload.question, session_id=payload.session_id,
                               intake=payload.intake)
...
        yield from stream_events(session, payload.question,
                                 session_id=payload.session_id, intake=payload.intake)
```

- [ ] **Step 6: 跑测试**

Run: `cd backend && .venv/bin/python -m pytest tests/db/test_chat_intake.py tests/db/test_chat_api.py -q`
Expected: PASS（`build_retrieval_text` 这一版只做规则拼接，不依赖任何 LLM 方法；模型润色在 Task 4 接入）

- [ ] **Step 7: 提交**

```bash
git add backend/app/rag/schemas.py backend/app/rag/service.py backend/app/api/chat.py backend/tests/db/test_chat_intake.py
git commit -m "feat(m6): ChatRequest.intake 契约与问诊摘要的检索上下文拼接"
```

---

### Task 4: LLM 只做检索句润色与灰框说明

**Files:**
- Modify: `backend/app/rag/llm.py`
- Modify: `backend/app/rag/service.py`（灰框触发）
- Modify: `backend/tests/unit/test_rag_llm.py`
- Modify: `backend/tests/db/test_chat_intake.py`

**Interfaces:**
- Consumes: `settings.llm_base_url / llm_model / llm_api_key`、`Answer.citations`
- Produces: `LlmClient.rewrite_query(text: str) -> str`；`LlmClient.general_note(query: str, answer: Answer) -> str | None`；`llm.NOTE_MAX_CHARS = 200`

- [ ] **Step 1: 写失败测试**

追加到 `backend/tests/unit/test_rag_llm.py`：

```python
class _Resp:
    def __init__(self, content: str):
        self._content = content

    def raise_for_status(self):
        return None

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def test_fake_llm_is_identity_and_offline():
    llm = FakeLlm()
    assert llm.rewrite_query("常年喝牛奶\n主诉补充（问诊卡）：脉=异常") == "常年喝牛奶\n主诉补充（问诊卡）：脉=异常"
    assert llm.general_note("q", _answer()) is None


def test_rewrite_keeps_input_on_failure(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr("app.rag.llm.httpx.post", boom)
    llm = OpenAiCompatibleLlm("https://example.invalid", "m", "sk-test")
    assert llm.rewrite_query("原文") == "原文"
    assert llm.general_note("原文", _answer()) is None


def test_rewrite_and_note_use_the_same_transport(monkeypatch):
    seen: list[str] = []

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.append(json["messages"][0]["content"])
        return _Resp("  润色后的检索句  ")

    monkeypatch.setattr("app.rag.llm.httpx.post", fake_post)
    llm = OpenAiCompatibleLlm("https://example.invalid", "m", "sk-test")
    assert llm.rewrite_query("原文") == "润色后的检索句"
    assert "不得新增" in seen[0]


def test_general_note_is_truncated_and_blank_becomes_none(monkeypatch):
    monkeypatch.setattr("app.rag.llm.httpx.post",
                        lambda *a, **k: _Resp("六" * 400))
    llm = OpenAiCompatibleLlm("https://example.invalid", "m", "sk-test")
    assert len(llm.general_note("q", _answer())) == llm.NOTE_MAX_CHARS

    monkeypatch.setattr("app.rag.llm.httpx.post", lambda *a, **k: _Resp("   "))
    assert llm.general_note("q", _answer()) is None


def test_note_prompt_forbids_names_and_doses(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr("app.rag.llm.httpx.post",
                        lambda url, headers=None, json=None, timeout=None:
                        seen.append(json["messages"][0]["content"]) or _Resp("通用思路"))
    llm = OpenAiCompatibleLlm("https://example.invalid", "m", "sk-test")
    llm.general_note("常年喝牛奶 小腿肿痛", _answer())
    prompt = seen[0]
    assert "不得给出诊断结论" in prompt
    assert "桂枝汤" not in prompt          # 只带命中条文的标题/片段，不搬运结论
```

- [ ] **Step 2: 跑到失败**

Run: `cd backend && .venv/bin/python -m pytest tests/unit/test_rag_llm.py -q`
Expected: FAIL —`AttributeError: 'FakeLlm' object has no attribute 'rewrite_query'`

- [ ] **Step 3: 实现三个方法**

`backend/app/rag/llm.py`：

```python
NOTE_MAX_CHARS = 200

_REWRITE_PROMPT = (
    "把下面的中医主诉与问诊补充整理成一句检索语。"
    "只允许调整语序、合并重复；不得新增症状、方名、药名、穴位或剂量。只输出这一句话。\n")

_NOTE_PROMPT = (
    "以下是中医经方本地库的问答。本地库没能定出对应经方，请只写通用框架说明：\n"
    "1) 不得新增本地库没有的方名、药名、穴位、剂量；\n"
    "2) 不得给出诊断结论或用药建议；\n"
    "3) 只说明还需要观察什么、以及必要时及时找执业中医师面诊；\n"
    "4) 200 字以内，纯文本，不要分点标题。\n"
    "主诉：{query}\n"
    "库内检索到的条文：\n{hits}\n")


class FakeLlm:
    """确定性替身：不联网、不下载模型，输出严格来自结构化字段。"""

    def compose(self, answer: Answer) -> str:
        return "；".join(f"{s.title}：{' '.join(s.lines)}" for s in answer.sections)

    def rewrite_query(self, text: str) -> str:
        return text

    def general_note(self, query: str, answer: Answer) -> str | None:
        return None


class OpenAiCompatibleLlm:
    ...
    def _complete(self, prompt: str, timeout: float) -> str:
        resp = httpx.post(f"{self.base_url.rstrip('/')}/chat/completions",
                          headers={"Authorization": f"Bearer {self.api_key}"},
                          json={"model": self.model, "temperature": 0,
                                "messages": [{"role": "user", "content": prompt}]},
                          timeout=timeout)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]

    def rewrite_query(self, text: str) -> str:
        try:
            out = self._complete(_REWRITE_PROMPT + text, self.timeout).strip()
        except Exception:
            return text          # 润色只是可选增益，失败必须回退规则拼接
        return out or text

    def general_note(self, query: str, answer: Answer) -> str | None:
        hits = "\n".join(f"- {c.title}：{(c.snippet or '')[:80]}"
                         for c in answer.citations[:3]) or "（无命中）"
        try:
            out = self._complete(_NOTE_PROMPT.format(query=query[:200], hits=hits),
                                 self.timeout).strip()   # spec §6.3「沿用 30s 超时」
        except Exception:
            return None          # 灰框缺失不阻断回答，也不重试
        return out[:NOTE_MAX_CHARS] or None
```

`compose` 改用 `self._complete(prompt, self.timeout).strip()`，行为与现状一致。

- [ ] **Step 4: service 接入润色与灰框**

Task 3 修复轮把 `build_retrieval_text` 定成了**不查库的纯函数**（`service.py:113-120`，签名 `(prior, question)`），`answer_question` 只读一次 `prior` 并同时用于检索句与 `headline`。本任务在这个既有形态上包一层润色，**不要把查库职责加回签名**：

```python
    prior = _last_user_text(session, chat.id) if intake else None
    text = client.rewrite_query(build_retrieval_text(prior, question)) if intake else question
```

`FakeLlm.rewrite_query` 恒等返回，所以无 key 时行为与 Task 3 完全一致；`headline` 覆写（`answer.headline = prior or question`）保持在 `_answer_struct` 之后、`compose` 之前，不受润色影响。

prose 之后触发灰框：

```python
    # spec §6.3：灰框只在「问诊轮 + 仍定不出方/仍拒答」时出现，冷拒答不生成，
    # 避免把零证据问句变成模型自由回答。
    if intake and (answer.status == "refused" or answer.formula_resolved is False):
        answer.general_note = client.general_note(text, answer)
```

- [ ] **Step 5: 加 service 侧测试（追加到 `test_chat_intake.py`）**

```python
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
    warm = service.answer_question(db_session, "主诉补充（问诊卡）：脉=异常（脉沉）",
                                   session_id=chat.id, llm=llm, intake=True).answer
    assert warm.status == "answered"
    assert warm.formula_resolved is False
    assert warm.general_note.startswith("通用框架说明")
    assert llm.note_calls == 1


def test_cold_refusal_gets_no_note(db_session, monkeypatch):
    _wire(monkeypatch, decision=GateDecision(True, "below_threshold", []), built=_answer(False))
    llm = _NoteLlm()
    ans = service.answer_question(db_session, "乳腺癌靶向药有哪些", llm=llm).answer
    assert ans.status == "refused" and ans.general_note is None
    assert llm.note_calls == 0
```

- [ ] **Step 6: 跑测试**

Run: `cd backend && .venv/bin/python -m pytest tests/unit/test_rag_llm.py tests/db/test_chat_intake.py tests/db/test_chat_api.py -q`
Expected: PASS

- [ ] **Step 7: 全量后端回归**

Run: `cd backend && .venv/bin/python -m pytest -q`
Expected: `passed`，无新增 failed；`1 deselected`（integration）与 `1 xfailed` 保持原样。

- [ ] **Step 8: 提交**

```bash
git add backend/app/rag/llm.py backend/app/rag/service.py backend/tests/unit/test_rag_llm.py backend/tests/db/test_chat_intake.py
git commit -m "feat(m6): 模型只做检索句润色与 general_note 灰框，失败回退且不阻断回答"
```

---

### Task 5: 前端 intake 契约、展示标题与跳过路径

**Files:**
- Modify: `frontend/lib/types.ts:25-35`
- Modify: `frontend/lib/sse.ts:33-44`
- Modify: `frontend/lib/chatReducer.ts:9-44`
- Modify: `frontend/lib/history.ts:13-30`
- Modify: `frontend/components/chat/useChatTurn.ts:15-44`
- Modify: `frontend/components/chat/ChatPanel.tsx:57-133`
- Modify: `frontend/tests/unit/chat.test.tsx`、`frontend/tests/unit/lib.test.ts`
- Modify: `frontend/e2e/chat.spec.ts`（「问诊卡：键盘选择并提交」的展示口径随 `displayQuestion` 变化）

**Interfaces:**
- Consumes: 后端 `ChatRequest.intake`、`Answer.formula_resolved`
- Produces: `streamChat(question, sessionId, handlers, signal?, intake = false)`；`run(id, question, sessionId, intake?)`；`Turn.displayQuestion: string`；`Turn.intakeOpen: boolean`；`sendQuestion(question, options?: { intake?: boolean; display?: string })`

- [ ] **Step 1: 写失败测试**

`frontend/tests/unit/lib.test.ts` 的 sse describe 内追加：

```ts
  it("sends the intake flag only when asked", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response("event: done\ndata: {\"session_id\":1,\"message_id\":1,\"answer\":{}}\n\n",
                   { status: 200, headers: { "Content-Type": "text/event-stream" } }));
    vi.stubGlobal("fetch", fetchMock);

    await streamChat("主诉补充（问诊卡）：脉=异常", 3, {}, undefined, true);
    const body = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body));
    expect(body).toEqual({ question: "主诉补充（问诊卡）：脉=异常", session_id: 3, intake: true });

    await streamChat("桂枝汤", null);
    expect(JSON.parse(String(fetchMock.mock.calls[1]?.[1]?.body)).intake).toBe(false);
    vi.unstubAllGlobals();
  });
```

`frontend/tests/unit/chat.test.tsx` 的「clears the intake card once the summary is submitted」里补：

```ts
    expect(mockedStream.mock.calls[1]?.[0]).toMatch(/^主诉补充（问诊卡）：/);
    // M6：摘要轮的第五个参数必须是 intake=true，服务端才带原始主诉重查且不二次追问。
    expect(mockedStream.mock.calls[1]?.[4]).toBe(true);
    // 上屏展示的是被补充的原始主诉（带「已补充问诊」标记），不是整段摘要。
    expect(screen.getByTestId("message-user").last()).toHaveTextContent("我不舒服（已补充问诊）");
```

同文件新增「跳过问诊要展示保留的本地结果」：

```ts
  it("renders the retained local evidence when the intake is skipped", async () => {
    mockedStream.mockImplementation(async (_q, _sid, handlers: SseHandlers) => {
      handlers.onDone?.({
        ...done,
        answer: {
          ...answer,
          status: "needs_more_info",
          headline: "信息还不够，先按十问补充：",
          followup: ["部位？", "寒热汗出？", "二便？"],
          formula_resolved: false,
          sections: [{ title: "相关条文（语义近邻，未构成辨证）", lines: ["问99：小腿肿痛"] }],
          prose: "",
        },
      });
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "常年喝牛奶 小腿肿痛{Enter}");

    await userEvent.click(await screen.findByRole("button", { name: "跳过，直接看回答" }));
    expect(screen.getByTestId("intake-skip-note")).toBeInTheDocument();
    expect(screen.getByTestId("answer-body"))
      .toHaveTextContent("相关条文（语义近邻，未构成辨证）");
    expect(screen.queryByTestId("intake-card")).not.toBeInTheDocument();
  });
```

- [ ] **Step 2: 跑到失败**

Run: `cd frontend && npx vitest run tests/unit/lib.test.ts tests/unit/chat.test.tsx`
Expected: FAIL（`intake` 参数被忽略；跳过时没有 `answer-body`）

- [ ] **Step 3: 类型与传输**

`frontend/lib/types.ts` 的 `Answer` 内加：

```ts
  formula_resolved?: boolean | null;
```

`frontend/lib/sse.ts`：

```ts
export async function streamChat(
  question: string,
  sessionId: number | null,
  handlers: SseHandlers,
  signal?: AbortSignal,
  intake = false,
): Promise<void> {
  const res = await fetch("/api/chat/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ question, session_id: sessionId, intake }),
    signal,
  });
```

`frontend/components/chat/useChatTurn.ts`：

```ts
  const run = useCallback(async (
    id: string, question: string, sessionId: number | null, intake = false,
  ) => {
    ...
      await streamChat(question, activeSession, { ... }, controllerRef.current.signal, intake);
```

- [ ] **Step 4: 状态位**

`frontend/lib/chatReducer.ts`：

```ts
export interface Turn {
  id: string;
  question: string;
  displayQuestion: string;   // 上屏文本：问诊摘要轮显示被补充的原始主诉
  intakeOpen: boolean;       // 拒答卡上「补充问诊再查」展开状态
  ...
}

export type ChatAction =
  | { type: "send"; id: string; question: string; displayQuestion?: string }
  | { type: "open_intake"; id: string }
  ...
```

`send` 分支补 `displayQuestion: action.displayQuestion ?? action.question, intakeOpen: false`；新增：

```ts
    case "open_intake":
      return patchTurn(state, action.id, (turn) => ({ ...turn, intakeOpen: true }));
```

`frontend/lib/history.ts` 的 `turns.push({...})` 补：

```ts
      displayQuestion: question,
      intakeOpen: false,
```

- [ ] **Step 5: ChatPanel 接线**

```tsx
  const sendQuestion = useCallback((
    question: string,
    options?: { intake?: boolean; display?: string },
  ) => {
    if (state.pending) return;
    const id = `turn-${Date.now()}-${nextId.current++}`;
    dispatch({ type: "send", id, question, displayQuestion: options?.display ?? question });
    void run(id, question, state.sessionId, options?.intake ?? false);
  }, [run, state.pending, state.sessionId]);
```

转录渲染改两处：

```tsx
              <MessageBubble role="user">{turn.displayQuestion}</MessageBubble>
```

```tsx
                {turn.answer?.status === "needs_more_info"
                  && !turn.intakeSkipped && !turn.intakeSubmitted && (
                  <IntakeCard followup={turn.answer.followup} initialText={turn.question}
                    onSubmit={(summary) => {
                      dispatch({ type: "submit_intake", id: turn.id });
                      // 摘要进服务端，原始主诉留在屏幕上（spec §5.1）。
                      sendQuestion(summary, {
                        intake: true, display: `${turn.question}（已补充问诊）`,
                      });
                    }}
                    onSkip={() => dispatch({ type: "skip_intake", id: turn.id })} />
                )}
                {turn.intakeSkipped && (
                  <p data-testid="intake-skip-note" className="mt-2 rounded border border-dashed border-line bg-ink/5 p-2 text-xs text-ink/70">
                    基于不完整信息，以下辨证仅供参考
                  </p>
                )}
                {turn.intakeSkipped && turn.answer && turn.answer.sections.length > 0 && (
                  <AnswerBody answer={turn.answer} onOpenCitation={setActiveCitation} />
                )}
                {turn.intakeSkipped && turn.answer && turn.answer.sections.length === 0
                  && turn.answer.candidates.length > 0 && (
                  <RefusalCard answer={turn.answer} question={turn.displayQuestion}
                    onAsk={sendQuestion} />
                )}
```

两处重试按钮（error / interrupted 分支）必须带着本轮的 intake 标记重发，否则摘要轮一旦断线，重试就变成「不带标记的摘要请求」，服务端会再次追问——正是 spec §5.1 引入 intake 要消灭的循环。做法：`Turn` 增加 `intake: boolean`（`send` action 由 `options.intake` 写入，`history.ts` 无法从落库数据还原，按 `question.startsWith("主诉补充（问诊卡）：")` 反推），重试改成 `sendQuestion(turn.question, { intake: turn.intake })`。

拒答卡的问诊入口（`onOpenIntake` / `turn.intakeOpen` 展开 `IntakeCard`）**不在本任务**——`RefusalCard` 的 `onOpenIntake` prop 到 Task 6 才存在，在这里接线会让本任务的 `npx tsc --noEmit` 直接失败。Task 5 只改：`displayQuestion` 上屏、intake 提交、跳过路径。

- [ ] **Step 6: 同步 e2e 的上屏口径**

`frontend/e2e/chat.spec.ts` 的「问诊卡：键盘选择并提交」最后一条断言按新的展示文本改（摘要照样发给服务端，只是不再整段上屏——改的是展示口径，不放宽任何校验）：

```ts
  await expect(page.getByTestId("message-user").last())
    .toContainText("不舒服（已补充问诊）");
```

- [ ] **Step 7: 跑测试**

Run: `cd frontend && npx vitest run tests/unit/lib.test.ts tests/unit/chat.test.tsx && npx tsc --noEmit`
Expected: PASS，类型检查无错

- [ ] **Step 8: 提交**

```bash
git add frontend/lib/types.ts frontend/lib/sse.ts frontend/lib/chatReducer.ts frontend/lib/history.ts frontend/components/chat/useChatTurn.ts frontend/components/chat/ChatPanel.tsx frontend/tests/unit/lib.test.ts frontend/tests/unit/chat.test.tsx frontend/e2e/chat.spec.ts
git commit -m "feat(m6): 前端透传 intake、摘要轮上屏原始主诉并补齐跳过问诊路径"
```

---

### Task 6: 无定方横幅、拒答卡入口与灰框渲染

**Files:**
- Modify: `frontend/components/chat/AnswerBody.tsx:30-62`
- Modify: `frontend/components/chat/RefusalCard.tsx`
- Modify: `frontend/components/chat/ChatPanel.tsx`（拒答分支接 `onOpenIntake` + `intakeOpen`）
- Modify: `frontend/tests/unit/refusal-intake.test.tsx`、`frontend/tests/unit/chat.test.tsx`
- Create: `frontend/tests/unit/no-formula.test.tsx`
- Modify: `frontend/e2e/chat.spec.ts:149-160`

**Interfaces:**
- Consumes: `Answer.formula_resolved`、`Answer.followup`、`Answer.general_note`
- Produces: `[data-testid="no-formula-note"]`、`[data-testid="candidate-chip"]`、`[data-testid="intake-entry"]`

- [ ] **Step 1: 写失败测试**

创建 `frontend/tests/unit/no-formula.test.tsx`：

```tsx
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AnswerBody } from "@/components/chat/AnswerBody";
import { RefusalCard } from "@/components/chat/RefusalCard";
import type { Answer } from "@/lib/types";

const base: Answer = {
  intent: "A",
  status: "answered",
  headline: "常年喝牛奶 小腿肿痛",
  sections: [
    { title: "相关条文（语义近邻，未构成辨证）", lines: ["问99：小腿肿痛"] },
    { title: "定方", lines: ["本地库未定出对应经方"] },
  ],
  // 本用例只验横幅与灰框：citations 留空，避免 AnswerBody 在 answered 时回填实体卡
  // 而去请求 /api/cases/99（那需要 msw 桩，见 tests/unit/evidence.test.tsx 的接法）。
  citations: [],
  dose_complete: null,
  candidates: [],
  followup: ["部位？"],
  general_note: null,
  disclaimer: "本回答基于本地蒸馏语料整理，仅供学习与检索参考；诊断与用药请由执业中医师面诊决定。",
  prose: "",
  top_score: 0.58,
  formula_resolved: false,
};

describe("无定方回答", () => {
  it("挂出未定出经方的横幅", () => {
    render(<AnswerBody answer={base} onOpenCitation={vi.fn()} />);
    expect(screen.getByTestId("no-formula-note")).toHaveTextContent("本地库未定出对应经方");
  });

  it("定出方时不挂横幅，旧数据缺字段也不挂", () => {
    render(<AnswerBody answer={{ ...base, formula_resolved: true }} onOpenCitation={vi.fn()} />);
    expect(screen.queryByTestId("no-formula-note")).not.toBeInTheDocument();

    const legacy = { ...base };
    delete legacy.formula_resolved;
    render(<AnswerBody answer={legacy} onOpenCitation={vi.fn()} />);
    expect(screen.queryByTestId("no-formula-note")).not.toBeInTheDocument();
  });

  it("灰框只以非本库标注出现", () => {
    render(<AnswerBody answer={{ ...base, general_note: "还需观察汗出与二便。" }}
      onOpenCitation={vi.fn()} />);
    const note = screen.getByText(/通用框架说明（非本库内容）/);
    expect(note.tagName).toBe("ASIDE");
    expect(note).toHaveTextContent("还需观察汗出与二便。");
  });
});

describe("拒答卡的问诊入口", () => {
  const refusal: Answer = { ...base, status: "refused", sections: [],
    candidates: [{ ref_type: "case", ref_id: 99, title: "问99", anchor: "a", snippet: "" }] };

  it("有 followup 时提供「补充问诊再查」", async () => {
    const onOpenIntake = vi.fn();
    render(<RefusalCard answer={refusal} question="常年喝牛奶 小腿肿痛"
      onAsk={vi.fn()} onOpenIntake={onOpenIntake} />);
    await userEvent.click(screen.getByTestId("intake-entry"));
    expect(onOpenIntake).toHaveBeenCalled();
  });

  it("没有 followup（实体类拒答）时不出现入口", () => {
    render(<RefusalCard answer={{ ...refusal, followup: [] }} question="桂枝汤"
      onAsk={vi.fn()} />);
    expect(screen.queryByTestId("intake-entry")).not.toBeInTheDocument();
  });

  it("候选 chips 用 data-testid 计数，与入口按钮互不干扰", () => {
    render(<RefusalCard answer={refusal} question="q" onAsk={vi.fn()}
      onOpenIntake={vi.fn()} />);
    expect(screen.getAllByTestId("candidate-chip")).toHaveLength(1);
  });

  it("intake 轮拒答也渲染灰框", () => {
    render(<RefusalCard answer={{ ...refusal, general_note: "通用思路" }} question="q"
      onAsk={vi.fn()} />);
    expect(screen.getByText(/通用框架说明（非本库内容）/)).toBeInTheDocument();
  });
});
```

- [ ] **Step 2: 跑到失败**

Run: `cd frontend && npx vitest run tests/unit/no-formula.test.tsx`
Expected: FAIL（找不到 `no-formula-note` / `intake-entry` / `candidate-chip`）

- [ ] **Step 3: AnswerBody 横幅**

`frontend/components/chat/AnswerBody.tsx` 的 `<h3>` 之后插入：

```tsx
      {answer.formula_resolved === false && (
        <p data-testid="no-formula-note"
          className="mt-2 rounded border border-cinnabar/40 bg-cinnabar/5 p-2 text-sm text-cinnabar">
          本地库未定出对应经方
        </p>
      )}
```

- [ ] **Step 4: RefusalCard 入口与灰框**

```tsx
export function RefusalCard({
  answer,
  question,
  onAsk,
  onOpenIntake,
}: {
  answer: Answer;
  question: string;
  onAsk: (text: string) => void;
  onOpenIntake?: () => void;
}) {
```

候选 chip 的 `<button>` 上加 `data-testid="candidate-chip"`；在「在原文 text/ 搜一下」按钮之前插入：

```tsx
      {onOpenIntake && answer.followup.length > 0 && (
        <button type="button" data-testid="intake-entry" onClick={onOpenIntake}
          className="mt-3 mr-2 rounded border border-cinnabar px-3 py-1 text-sm text-cinnabar">
          补充问诊再查
        </button>
      )}
```

免责段之前插入灰框（复用 `GeneralNote`）：

```tsx
      {answer.general_note && <GeneralNote text={answer.general_note} />}
```

并在文件顶部 `import { GeneralNote } from "./GeneralNote";`。

- [ ] **Step 5: 更新既有单测与 e2e 选择器**

`frontend/tests/unit/refusal-intake.test.tsx` 的「shows candidates and a disabled originals button without prose」补一行（`refusal.followup` 为空，入口不出现，原断言全部保留）：

```ts
    expect(screen.queryByTestId("intake-entry")).not.toBeInTheDocument();
```

`frontend/e2e/chat.spec.ts` 把「启用状态按钮 = 候选 chips」的赌注换成显式 testid（断言强度不降：数量与标题仍逐项对齐后端）：

```ts
  const chips = refusal.getByTestId("candidate-chip");
  await expect(chips).toHaveCount(candidates.length);
```

- [ ] **Step 6: ChatPanel 接线拒答卡入口**

`frontend/components/chat/ChatPanel.tsx` 把现有拒答分支换成带问诊入口的版本（`open_intake` / `intakeOpen` 已在 Task 5 落地）：

```tsx
                {turn.answer?.status === "refused" && (
                  <>
                    <RefusalCard answer={turn.answer} question={turn.displayQuestion}
                      onAsk={sendQuestion}
                      onOpenIntake={turn.answer.followup.length > 0
                        ? () => dispatch({ type: "open_intake", id: turn.id })
                        : undefined} />
                    {turn.intakeOpen && !turn.intakeSkipped && !turn.intakeSubmitted && (
                      <IntakeCard followup={turn.answer.followup}
                        initialText={turn.displayQuestion}
                        onSubmit={(summary) => {
                          dispatch({ type: "submit_intake", id: turn.id });
                          sendQuestion(summary, {
                            intake: true, display: `${turn.displayQuestion}（已补充问诊）`,
                          });
                        }}
                        onSkip={() => dispatch({ type: "skip_intake", id: turn.id })} />
                    )}
                  </>
                )}
```

**拒答轮的状态收口（评审裁决，必须照做）**：refused 轮的 `IntakeCard` 必须带 `!turn.intakeSkipped && !turn.intakeSubmitted` 守卫，`onSubmit` 必须 `dispatch submit_intake`——否则表单常开。skip 兜底的那张 `RefusalCard` 与「基于不完整信息」提示条都必须再加一道 `turn.answer.status === "needs_more_info"` 门：拒答轮本来就已经渲染了拒答卡，兜底分支若不因 status 收起，就会出现「两张拒答卡 + 一条对不存在辨证的提示」。`initialText` 两处统一用 `turn.displayQuestion`。

`frontend/tests/unit/chat.test.tsx` 补一条：

```ts
  it("opens the intake card from the refusal card and submits it as an intake turn", async () => {
    mockedStream.mockImplementation(async (_q, _sid, handlers: SseHandlers) => {
      handlers.onDone?.({
        ...done,
        answer: { ...answer, intent: "A", status: "refused", sections: [], prose: "",
                  followup: ["部位？", "寒热汗出？", "二便？"] },
      });
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "常年喝牛奶 小腿肿痛{Enter}");

    await userEvent.click(await screen.findByTestId("intake-entry"));
    const intake = await screen.findByTestId("intake-card");
    await userEvent.click(within(intake).getByRole("button", { name: "提交主诉补充" }));

    await waitFor(() => expect(mockedStream).toHaveBeenCalledTimes(2));
    expect(mockedStream.mock.calls[1]?.[4]).toBe(true);
    expect(screen.getByTestId("message-user").last())
      .toHaveTextContent("常年喝牛奶 小腿肿痛（已补充问诊）");
  });
```

- [ ] **Step 7: 跑测试**

Run: `cd frontend && npx vitest run && npx tsc --noEmit`
Expected: PASS

- [ ] **Step 8: 提交**

```bash
git add frontend/components/chat/AnswerBody.tsx frontend/components/chat/RefusalCard.tsx frontend/components/chat/ChatPanel.tsx frontend/tests/unit/no-formula.test.tsx frontend/tests/unit/refusal-intake.test.tsx frontend/tests/unit/chat.test.tsx frontend/e2e/chat.spec.ts
git commit -m "feat(m6): 无定方横幅、拒答卡补充问诊入口与灰框渲染"
```

---

### Task 7: 文档回写、全量回归与真机验收

**Files:**
- Modify: `docs/需求文档-RAG系统.md`（FR-5 / §6.3 / D1）
- Modify: `PIPELINE.md`（§6 无定方呈现）
- Modify: `docs/superpowers/specs/2026-11-10-missing-formula-intake-design.md`（状态改「已实施」+ 实测记录）

**Interfaces:**
- Consumes: Task 1–6 的全部产出
- Produces: 与代码一致的文档口径；一份可复现的验收记录

- [ ] **Step 1: 全量回归**

```bash
cd backend && .venv/bin/python -m pytest -q
cd ../frontend && npx vitest run && npx tsc --noEmit
```
Expected: 后端全绿（`1 deselected`、`1 xfailed` 不变）；前端全绿。

- [ ] **Step 2: e2e（真实浏览器，不下载浏览器）**

```bash
cd frontend && PW_BROWSER_CHANNEL=chrome npx playwright test e2e/chat.spec.ts
```
Expected: 全绿；「拒答卡」用例的候选数量/标题仍逐项对齐后端。

- [ ] **Step 3: 真机验收（8001 + zhongyi_e2e + BGE）**

```bash
cd backend
export DATABASE_URL='postgresql+psycopg://linziwang@localhost:5432/zhongyi_e2e'
export ADMIN_TOKEN="$ZY_E2E_ADMIN_TOKEN"   # 口令只从环境来，长度 >=16，不写文件
export EMBED_BACKEND=bge-m3 ZY_ALLOW_INTEGRATION=1 HF_ENDPOINT=https://hf-mirror.com
.venv/bin/uvicorn --factory app.main:create_app --host 127.0.0.1 --port 8001
```

无 key 轮（`general_note` 必须为 null）：

```bash
curl -s -X POST http://localhost:8001/api/chat -H 'content-type: application/json' \
  -d '{"question":"常年喝牛奶 小腿肿痛"}' \
  | python3 -c "import json,sys;a=json.load(sys.stdin)['answer'];print(a['status'],a['formula_resolved'],len(a['followup']),a['general_note'])"
```
Expected: `needs_more_info False 3 None`

摘要轮（拿上一轮的 `session_id`）：

```bash
curl -s -X POST http://localhost:8001/api/chat -H 'content-type: application/json' \
  -d '{"question":"主诉补充（问诊卡）：\n基准：大便=异常（便溏）\n十问：冷=异常（手足冷）","session_id":<id>,"intake":true}' \
  | python3 -c "import json,sys;a=json.load(sys.stdin)['answer'];print(a['status'],a['formula_resolved'],a['general_note'])"
```
Expected: `answered False None`（无 key），且 `sections[0].title == "相关条文（语义近邻，未构成辨证）"`。

有 key 轮：另开一个后端进程（仍 8001，先停旧进程，**绝不碰 8000**），追加
`export LLM_API_KEY=... LLM_BASE_URL=... LLM_MODEL=...` 后重复上面两条 curl。
Expected: 第二条的 `general_note` 非空、以通用框架说明为主、不含方/药/穴名与克数；把结论逐字记进 spec 的「实测记录」。

UI 轮：`http://localhost:3000/chat` 输入「常年喝牛奶 小腿肿痛」→ 问诊卡 → 填「大便=异常（便）」「冷=异常（手足冷）」→ 提交 → 横幅「本地库未定出对应经方」+「相关条文（语义近邻…）」，截图存 `/tmp/zhongyi-m6-intake.png`。

- [ ] **Step 4: 回写需求文档**

`docs/需求文档-RAG系统.md`：

- FR-5 追加一条：
  `A/F 类**门禁通过但未落到结构化经方**时同样进入引导式问诊（M6）；泛泛主诉的判定不变。`
- §6.3「触发时机」改为：
  `触发时机：辨证链判定信息不全（泛泛主诉）**或定不出经方**时，回答位置插入问诊卡（非弹窗，可跳过）；门禁拒答不自动展开，改由拒答卡上的「补充问诊再查」按钮显式进入。`
- §6.3 追加两条：
  `提交问诊时请求带 intake 标记，服务端用「上一条用户消息 + 摘要」重查，且该轮不再二次追问；摘要轮上屏展示原始主诉。`
  `重查后仍无定方时，正文只写「本地库未定出对应经方」，Top-3 条目标题为「相关条文（语义近邻，未构成辨证）」。`
- D1 行补充：`灰框允许出现在**问诊轮**的 answered 与 refused 两种结果下（仍不进正文、不挂角标）；冷拒答不生成灰框。`

`PIPELINE.md` §6 追加无定方呈现样例（问「常年喝牛奶 小腿肿痛」→ 问诊 → 摘要 → 期望输出片段）。

- [ ] **Step 5: spec 状态与实测记录**

把 spec 头部「状态：待评审」改为「状态：已实施（M6）」，并在末尾追加「## 14. 实测记录」：写清有无 key 两轮的实际 `status/formula_resolved/general_note` 摘要与截图路径；遗留项（F 类丢弃辨证定方、字面通道饿死、`杏核仁/麻黄` 语义验收红）保持原样记录，不借本次改动放宽。

- [ ] **Step 6: 提交**

```bash
git add docs/需求文档-RAG系统.md PIPELINE.md docs/superpowers/specs/2026-11-10-missing-formula-intake-design.md
git commit -m "docs(m6): 问诊触发与灰框边界回写需求文档，附真机实测记录"
```

---

## 遗留（本计划不做，需另开工单）

- `build_composite` 丢弃辨证链定出的方（spec §5.4）。
- `merge_hits` 通道优先级截断导致字面命中被饿死。
- 语义验收 `test_semantic_acceptance_with_bge_m3` 的两条药路期望仍红（`杏核仁` 第 15、`麻黄` 第 19），需要 rerank/切片层面的改动。
- 短症状 `眩晕` top1 0.526 仍低于 0.55 阈值被拒。
- `general_note` 的反幻觉只有 prompt 约束，没有机制性校验。
