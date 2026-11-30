import pytest

from app.rag.gate import DISCLAIMER
from app.rag.llm import FakeLlm, OpenAiCompatibleLlm, get_llm
from app.rag.schemas import Answer, Section


def _answer():
    return Answer(intent="B", headline="桂枝汤",
                  sections=[Section(title="组成", lines=["桂枝 45g（三两）"])],
                  disclaimer=DISCLAIMER)


def test_fake_llm_is_deterministic_and_offline():
    llm = FakeLlm()
    assert llm.compose(_answer()) == llm.compose(_answer())
    assert "桂枝" in llm.compose(_answer())


def test_real_adapter_refuses_without_key(monkeypatch):
    from app.config import settings

    with pytest.raises(RuntimeError):
        OpenAiCompatibleLlm(base_url="https://example.invalid", model="x", api_key="")
    monkeypatch.setattr(settings, "llm_api_key", "")
    assert isinstance(get_llm(), FakeLlm)


# ---- Task 4：检索句润色与 general_note 灰框（spec §6.2/§6.3） ----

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
