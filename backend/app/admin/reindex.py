"""重建索引：语料 → 解析 → 入库 → 切片向量 → 发布索引版本（FR-12 / NFR-6）。

**发布语义是「单事务原子发布」**：整条流水线由调用方持有事务，全部写入 + `index_version`
状态翻转一起提交。Postgres 的 MVCC 因此保证并发读者要么看到旧完整索引、要么看到新完整索引，
不会读到半截。这是 PRD 6.6「重建期间旧索引保持可用」在一期的真实形态
（Task 12 的原地 upsert 本身不构成蓝绿）。
代价是一个较长的事务；退路是给各表加 `index_version_id` 分区键、发布时翻指针——不在一期做，
只在此留痕，免得文档口径漂成「已实现双索引」。

版本恒等式：`(语料 git hash, embedding 模型版本, 切片规则版本, 抽取规则版本)` 四元组唯一确定一次索引；
任一变化都必须产出新版本，全同且已有 `ready` 行时 reindex 为空操作。
"""

import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Iterator

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import IndexVersion
from app.embed import chunk as chunk_mod
from app.embed import indexer
from app.etl import (
    aliases,
    herb_vocab,
    loaders,
    parse_acupoints,
    parse_cases,
    parse_classics,
    parse_framework,
    parse_formulas,
    parse_herbs,
    verify,
)
from app.git_utils import distilled_commit_hash

EMBEDDING_MODEL_VERSION = "hashing-2026.10"     # 真实模型由调用方传入 bge-m3@...
CHUNKING_VERSION = "chunk-2026.10.2"   # .1：穴位切片补治症标签；.2：herb 切片性味补「性」（寒热温凉）
EXTRACT_RULE_VERSION = "identity-2026.10"

# 跨进程重建互斥锁键：postgres 会话级 advisory lock 的 int64 常量（'ZY' + 1）。
# 换键即换锁命名空间；单进程时代的 `threading.Lock` 已由它取代（多 worker 才有意义）。
REINDEX_LOCK_KEY = 0x5A590001


@contextmanager
def reindex_lock(session: Session) -> Iterator[bool]:
    """`run_reindex` 的跨进程互斥：`pg_try_advisory_lock`（会话级），独立连接持锁、退出即解锁。

    为什么不用事务级 `pg_try_advisory_xact_lock`：`run_reindex` 的事务由调用方掌管，
    提交/回滚后业务 session 的连接会先回池；只有让持锁连接独立于业务 session，
    才能保证解锁语句落在同一连接上（advisory lock 跟着连接走）。连接关闭时 PG 也会自动释放。
    """
    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)      # Session(bind=Connection) 时取 .engine
    conn = engine.connect()
    try:
        acquired = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"),
                                     {"k": REINDEX_LOCK_KEY}).scalar())
        try:
            yield acquired
        finally:
            if acquired:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": REINDEX_LOCK_KEY})
                conn.commit()
    finally:
        conn.close()

_HERB_DOCS = ("04-神农本草经/中药库.md", "04-神农本草经/药物按味归类.md")
_FRAMEWORK_DOCS = ("01-内经/核心理论文档.md", "02-伤寒论/六经辨证框架.md",
                   "02-伤寒论/临证诊断与治则补充.md", "06-医案/临床问答对.md")
_EVIDENCE_DOCS = ("02-伤寒论/伤寒六经方库.md", "03-金匮/金匮方剂库.md")


@dataclass
class ReindexReport:
    version_id: int
    commit_hash: str
    status: str
    reused: bool
    embedding_model_version: str
    counts: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    chunks: int = 0
    noise_tokens: int = 0
    dangling_herb_items: int = 0
    elapsed_ms: int = 0


def _read(rel: str) -> str:
    return (settings.distilled_dir / rel).read_text(encoding="utf-8")


def build_corpus() -> dict[str, Any]:
    """把 13 份源文档解析成待入库记录。conftest 与 reindex 共用，避免两套口径。"""
    herb_text = _read(_HERB_DOCS[0])
    herbs = parse_herbs.merge(parse_herbs.parse_zhongyao(herb_text),
                              parse_herbs.parse_taste_groups(_read(_HERB_DOCS[1])))
    vocab = herb_vocab.build(herbs, parse_herbs.parse_alias_header(
        herb_text.split("## 肝经")[0]))

    ancient = parse_formulas.parse_ancient(_read("方剂库-经方组成.md"))
    classic = parse_classics.parse_classic(_read("方剂库-经典配方.md"))
    evidence = [e for doc in _EVIDENCE_DOCS for e in parse_classics.parse_evidence(_read(doc), doc)]
    framework = [c for doc in _FRAMEWORK_DOCS
                 for c in parse_framework.parse_framework(_read(doc), doc)]
    cases = parse_cases.parse_clinical_cases(_read("06-医案/临床问答对.md"))

    formula_names = ({a.name for a in ancient}
                     | {n for c in classic for n in c.names + c.components}
                     | {e.formula_name for e in evidence}
                     | {n for row in cases for n in row.formula_names})
    # 母方必须有剂量 variant 才认谱系：实测 39 条结构匹配里，柴胡汤（3 条）与白通汤
    # 只出现在方证出处/方名里、没有任何组成，指过去等于给用户一个空方。
    parent_pool = ({a.name for a in ancient}
                   | {c.names[0] for c in classic if len(c.names) == 1 and c.herbs}
                   | {c.names[0] for c in classic if c.kind == "pair" and c.herbs})
    # 合方串（稠朴麻黄汤方+泽漆汤方）也是单名字段，但它不是「本方写法」→ 排除
    tail_candidates = [(raw, canonical) for c in classic
                       if c.kind == "single" and len(c.names) == 1
                       for raw, canonical in c.name_candidates]

    return {
        "herbs": herbs,
        "vocab": vocab,
        "ancient": ancient,
        "classic": classic,
        "evidence": evidence,
        "framework": framework,
        "cases": cases,
        "acupoints": parse_acupoints.parse_acupoints(_read("05-针灸/十二经穴位库.md")),
        "acupoint_symptoms": parse_acupoints.parse_symptoms(_read("05-针灸/针灸治症取穴.md")),
        "pairs": verify.build_variant_pairs(ancient, classic, vocab=vocab),
        "aliases": aliases.derive(formula_names=formula_names, parent_pool=parent_pool,
                                  classic_candidates=tail_candidates),
    }


def current_ready_version(session: Session) -> IndexVersion | None:
    """当前生效的 ready 版本行；没有则 None。

    「最新 id 的 ready 行 == 唯一 ready 行」的依据：本文件的发布次序是**先 retire 再
    insert**（`run_reindex` 里 `update(status=='ready')→'retired'` 在 `session.add(version)`
    之前），任意时刻表里至多一行 ready、且它总是最新行。admin 侧的
    `index-versions` / `reindex/preview` 与这里的复用短路共用本函数（评审 F-C），
    `index-versions` 的 50 行上限从此只影响展示、不再参与「哪行是 current」的正确性。
    """
    return session.scalar(select(IndexVersion).where(IndexVersion.status == "ready")
                          .order_by(IndexVersion.id.desc()))


def matches_reuse_quadruple(row: IndexVersion, commit_hash: str,
                            embedding_model_version: str) -> bool:
    """复用短路的谓词——**四元组只在这里比较一次**（模块 docstring 的版本恒等式）：
    语料 hash / embedding / chunking / extract rule 全同才允许空操作。"""
    return (row.commit_hash == commit_hash
            and row.embedding_model_version == embedding_model_version
            and row.chunking_version == CHUNKING_VERSION
            and row.extract_rule_version == EXTRACT_RULE_VERSION)


def existing_ready(session: Session, commit_hash: str,
                   embedding_model_version: str) -> IndexVersion | None:
    """命中即「再跑一次非 force 的 POST /reindex 会复用」。谓词单一定义：
    `run_reindex` 的短路和 `GET /reindex/preview` 的 `changed`/`will_reuse` 都走这里
    （评审 F-A / R-M5-14），不许在任何一侧复制粘贴四元组比较。"""
    row = current_ready_version(session)
    if row is None or not matches_reuse_quadruple(row, commit_hash, embedding_model_version):
        return None
    return row


def run_reindex(session: Session, embedder=None, *,
                embedding_model_version: str | None = None,
                force: bool = False, fail_after_load: bool = False) -> ReindexReport:
    """执行一次重建。事务由调用方掌管——提交即发布，回滚即什么都没发生。"""
    started = time.perf_counter()
    embedder = embedder or indexer_default_embedder()
    model_version = embedding_model_version or getattr(
        embedder, "version", EMBEDDING_MODEL_VERSION)
    commit_hash = distilled_commit_hash()

    if not force:
        existing = existing_ready(session, commit_hash, model_version)
        if existing is not None:
            return ReindexReport(version_id=existing.id, commit_hash=commit_hash,
                                 status="ready", reused=True,
                                 embedding_model_version=model_version)

    corpus = build_corpus()
    # HNSW 必须在写入事务内建：另开连接会与未提交 INSERT 抢表锁
    from app.db.schema import ensure_search_indexes

    ensure_search_indexes(session)
    summary = loaders.load_corpus(session, corpus)
    if fail_after_load:
        raise RuntimeError("注入失败：验证原子发布回滚")
    embedded = indexer.reindex_embeddings(session, embedder, chunks=chunk_mod.build_chunks(session))

    session.execute(update(IndexVersion).where(IndexVersion.status == "ready")
                    .values(status="retired"))
    version = IndexVersion(
        commit_hash=commit_hash, status="ready",
        formula_count=summary.counts.get("formula", 0),
        herb_count=summary.counts.get("herb", 0),
        acupoint_count=summary.counts.get("acupoint", 0),
        case_count=summary.counts.get("case", 0),
        chunk_count=embedded["chunks"],
        embedding_model_version=model_version,
        notes={"skipped": summary.skipped, "noise_tokens": summary.noise_tokens,
               "dangling_herb_items": summary.dangling_herb_items, "pair_count": len(corpus["pairs"].pairs)},
        chunking_version=CHUNKING_VERSION,
        extract_rule_version=EXTRACT_RULE_VERSION,
    )
    session.add(version)
    session.flush()

    return ReindexReport(
        version_id=version.id, commit_hash=commit_hash, status="ready", reused=False,
        embedding_model_version=model_version, counts=summary.counts, skipped=summary.skipped,
        chunks=embedded["chunks"], noise_tokens=summary.noise_tokens,
        dangling_herb_items=summary.dangling_herb_items,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
    )


@lru_cache(maxsize=2)
def _bge_m3_embedder(model_name: str):
    """BGE-M3 进程内单例：模型约 2GB，逐请求构造会把每次问答都拖成冷启动。"""
    from app.embed.embedder import BgeM3Embedder

    return BgeM3Embedder(model_name)


def indexer_default_embedder():
    """索引侧与查询侧共用的默认 embedder（`search()`、`answer_question()`、reindex）。

    默认走确定性 fake：单测与 CI 不得下载/加载模型（全局约束）。真实语义检索必须
    显式设 `EMBED_BACKEND=bge-m3` 并已安装 sentence-transformers；切后端后旧索引的
    `embedding_model_version` 对不上，查询会以 503 `embedding_mismatch` 显式失败，
    必须重建索引（管理端「强制重建」或 `python -m evals.run --embedder bge-m3 --reindex`）。
    """
    if settings.embed_backend == "bge-m3":
        return _bge_m3_embedder(settings.embed_model)
    from app.embed.embedder import HashingEmbedder

    return HashingEmbedder()


def default_embedding_model_version() -> str:
    """管理端不显式传 embedder 时 `run_reindex` 将落到的 embedding 版本。

    preview 与 POST /reindex 走的是同一条默认链路（`app/api/admin/reindex_routes.py` 里
    `run_reindex(session, force=...)`），比对 `existing_ready` 必须用同一个值，
    否则两边算出来的"会不会复用"又不是同一个谓词。
    """
    return getattr(indexer_default_embedder(), "version", EMBEDDING_MODEL_VERSION)
