"""FR-14 原文兜底检索：对 `text/*.txt` 做 grep 式行扫描。

定位：拒答卡「在原文 text/ 搜一下」的后端。**仅供溯源展示**，结果只进抽屉，
不进对话正文、不进 LLM 上下文——维持「distilled 优先」纪律（PRD FR-14 / §9.2 D4）。
"""

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.config import settings

router = APIRouter(prefix="/api/raw", tags=["raw"])

RAW_NOTE = "原文线索，未经蒸馏校验"
MAX_SNIPPET_CHARS = 160


class RawMatch(BaseModel):
    doc: str
    line_no: int
    snippet: str


class RawSearchResponse(BaseModel):
    query: str
    total: int
    files_scanned: int
    matches: list[RawMatch]
    note: str = RAW_NOTE


@router.get("/search", response_model=RawSearchResponse)
def raw_search(
    q: str = Query(min_length=2, max_length=50),
    limit: int = Query(default=10, ge=1, le=30),
):
    """按空白拆词，同一行须包含全部词（大小写不敏感）。不做正则，避免用户输入当模式执行。"""
    terms = [t.lower() for t in q.split() if t]
    text_dir = settings.repo_dir / "text"
    files = sorted(text_dir.glob("*.txt")) if text_dir.is_dir() else []
    matches: list[RawMatch] = []
    total = 0
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for line_no, line in enumerate(lines, start=1):
            low = line.lower()
            if terms and all(t in low for t in terms):
                total += 1
                if len(matches) < limit:
                    matches.append(RawMatch(doc=path.name, line_no=line_no,
                                            snippet=_snippet(line, terms[0])))
    return RawSearchResponse(query=q, total=total, files_scanned=len(files), matches=matches)


def _snippet(line: str, term: str) -> str:
    """取命中词附近窗口，保持单行、去首尾空白。"""
    text = line.strip()
    if len(text) <= MAX_SNIPPET_CHARS:
        return text
    pos = text.lower().find(term)
    start = max(0, pos - MAX_SNIPPET_CHARS // 3)
    clipped = text[start:start + MAX_SNIPPET_CHARS]
    return ("…" if start > 0 else "") + clipped + ("…" if start + MAX_SNIPPET_CHARS < len(text) else "")