from pydantic import BaseModel, Field


class Citation(BaseModel):
    ref_type: str
    ref_id: int
    title: str
    anchor: str
    snippet: str = ""


class Section(BaseModel):
    title: str
    lines: list[str]


class DoseLine(BaseModel):
    herb: str
    herb_name: str | None = None
    g: float | None = None
    ancient: str | None = None
    dose_state: str


class Answer(BaseModel):
    intent: str
    status: str = "answered"          # answered | refused | needs_more_info
    headline: str
    sections: list[Section] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    dose_complete: bool | None = None
    candidates: list[Citation] = Field(default_factory=list)
    followup: list[str] = Field(default_factory=list)
    general_note: str | None = None    # D1：非本库内容只允许进此字段，M3 恒为 None
    # E2-③：A/F 辨证/定方/克数链路的风险人群提示；非 A/F 或拒答为 None。
    risk_notice: str | None = None
    disclaimer: str = ""
    prose: str = ""
    # M6：A/F 是否落到结构化经方。None=不适用（B/C/D/E 与拒答），
    # False=检索到了但定不出方（交给 service 决定是否进入问诊）。
    formula_resolved: bool | None = None
    top_score: float | None = None


def citation_from_hit(h) -> Citation:
    return Citation(ref_type=h.ref_type, ref_id=h.ref_id, title=h.title,
                    anchor=h.anchor, snippet=h.snippet)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    session_id: str | None = None   # 对外会话 token（不是数据库自增 id）
    # M6：问诊摘要回填轮。True 时服务端把「上一条用户消息 + 摘要」拼成检索句，
    # 并且该轮不再自动进入 needs_more_info（spec §5.1/§5.3）。
    intake: bool = False


class ChatResponse(BaseModel):
    session_id: str
    message_id: int
    answer: Answer
