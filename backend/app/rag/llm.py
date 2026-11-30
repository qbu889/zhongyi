"""LLM 只写 prose。结构化字段、剂量、引用、拒答、免责已由 Python 定稿。"""

from typing import Protocol

import httpx

from app.config import settings
from app.rag.schemas import Answer


class LlmClient(Protocol):
    def compose(self, answer: Answer) -> str: ...
    def rewrite_query(self, text: str) -> str: ...
    def general_note(self, query: str, answer: Answer) -> str | None: ...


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
    NOTE_MAX_CHARS = NOTE_MAX_CHARS

    def __init__(self, base_url: str, model: str, api_key: str, timeout: float = 30.0):
        if not api_key:
            raise RuntimeError("未配置 LLM API Key：保持 FakeLlm，不要在测试/默认路径联网")
        self.base_url, self.model, self.api_key = base_url, model, api_key
        self.timeout = timeout

    def _complete(self, prompt: str, timeout: float) -> str:
        resp = httpx.post(f"{self.base_url.rstrip('/')}/chat/completions",
                          headers={"Authorization": f"Bearer {self.api_key}"},
                          json={"model": self.model, "temperature": 0,
                                "messages": [{"role": "user", "content": prompt}]},
                          timeout=timeout)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]

    def compose(self, answer: Answer) -> str:
        prompt = ("你是中医经方库的整理助手。只能复述下列结构化结论，不得新增任何方名、药名、"
                  "穴位、剂量或疗效；保持克数与古制留痕。\n" + answer.model_dump_json())
        return self._complete(prompt, self.timeout).strip()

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
                                 self.timeout).strip()
        except Exception:
            return None          # 灰框缺失不阻断回答，也不重试
        return out[:NOTE_MAX_CHARS] or None


def get_llm() -> LlmClient:
    if settings.llm_api_key:
        return OpenAiCompatibleLlm(settings.llm_base_url, settings.llm_model,
                                   settings.llm_api_key)
    return FakeLlm()
