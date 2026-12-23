"""FR-3 门禁：实体类问题必须精确命中；其余按可配置阈值拒答。阈值来源是 D2 回归调参，不在此拍板。"""

from dataclasses import dataclass, field

from app.config import settings
from app.rag.intent import Intent
from app.search.query import MATCH_EXACT, Hit

DISCLAIMER = "本回答基于本地蒸馏语料整理，仅供学习与检索参考；诊断与用药请由执业中医师面诊决定。"
# E2-③：A/F 辨证、定方、克数链路的风险人群提示（服务端随 answer 下发，前端高亮展示）。
RISK_NOTICE = ("风险人群提示：孕妇及哺乳期、儿童、年老体弱、有严重心/肝/肾病或正在服用其他药物者，"
               "请勿自行照方用药或照穴操作；涉及处方与剂量须由执业中医师面诊确认，急危重症请立即就医。")
REFUSAL_HEADLINE = "本地库未收录该问题对应的方/药/穴证据。"

_EXACT_REQUIRED = {Intent.formula: "formula", Intent.herb: "herb"}
_MAX_CANDIDATES = 3


@dataclass
class GateDecision:
    refused: bool
    reason: str = ""
    candidates: list[Hit] = field(default_factory=list)


def threshold_for_backend(backend: str | None = None) -> float:
    """阈值随 embedder 的分数分布走：词袋与 BGE-M3 的拒答/命中区间不重叠但量纲不同，
    同一个 0.30 在 BGE 下会把 11 条拒答样本全部放过（E3 实测拒答 top1 高达 0.528）。"""
    backend = settings.embed_backend if backend is None else backend
    return settings.refusal_threshold_bge_m3 if backend == "bge-m3" else settings.refusal_threshold


def decide(intent: Intent, hits: list[Hit], *, threshold: float | None = None,
           entity_found: bool = False) -> GateDecision:
    threshold = threshold_for_backend() if threshold is None else threshold
    if entity_found:
        return GateDecision(False)
    wanted = _EXACT_REQUIRED.get(intent)
    if wanted:
        ok = any(h.ref_type == wanted and h.match == MATCH_EXACT for h in hits)
        return GateDecision(not ok, "" if ok else "no_exact_entity",
                            [] if ok else hits[:_MAX_CANDIDATES])
    ok = bool(hits) and max(h.score for h in hits) >= threshold
    return GateDecision(not ok, "" if ok else "below_threshold",
                        [] if ok else hits[:_MAX_CANDIDATES])
