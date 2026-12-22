"""索引版本列表、只读 preview 与同步重建（PG 会话级 advisory lock，跨进程互斥）。"""
import logging
from dataclasses import asdict

from fastapi import Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.reindex import (build_corpus, current_ready_version,
                               default_embedding_model_version, existing_ready,
                               reindex_lock, run_reindex)
from app.db.models import IndexVersion
from app.db.session import get_session
from app.git_utils import distilled_commit_hash

from .common import router

logger = logging.getLogger(__name__)

# —— Task 8：重建的 force、跨进程并发锁与结构化失败（规格 §7）——
# 锁已从进程内 threading.Lock 换成 PG 会话级 advisory lock（app/admin/reindex.py::reindex_lock）：
# 多 uvicorn worker / 多进程部署下两个 worker 各持一把本地锁 = 没锁。


class ReindexBody(BaseModel):
    """`force` **必须带默认值**：既有 `test_admin_api.py:26` 与运维习惯发的都是无 body 的
    POST，字段一旦必填那条链路就变 422。
    边界（进 §13，与 `refused=abc` 同类）：`force` 的非布尔值仍由 pydantic 在参数层拒绝，
    形状是 FastAPI 默认的 `{"detail": [数组]}`；R-M5-12 第 4 条把这类布尔 coercion 留给框架，
    本轮不为此新增错误码、也不加全局 handler。
    """
    force: bool = False


@router.post("/reindex")
def reindex_now(
    body: ReindexBody | None = None,
    session: Session = Depends(get_session),
) -> dict:
    """同步重建。互斥用 PG 会话级 advisory lock（`pg_try_advisory_lock`），跨进程/多 worker 生效。

    响应形状保持 `asdict(ReindexReport)` 不变（§4）。幂等口径同 preview 的 `will_reuse`：
    四元组全同且有 ready 行 → `reused=true`、不产生新版本；`force=true` 跳过该短路，
    旧 ready 行转 `retired`、新行 `ready`，单 ready 不变量由 `run_reindex` 保证。
    """
    with reindex_lock(session) as acquired:
        if not acquired:
            raise HTTPException(409, detail={"code": "reindex_in_progress",
                                             "message": "已有重建在跑，请稍后再试"})
        try:
            report = run_reindex(session, force=bool(body and body.force))
            session.commit()
            return asdict(report)
        except Exception:
            session.rollback()          # run_reindex 由调用方持事务：回滚 = 什么都没发生
            # issue #10：异常原文只进服务端日志，响应体给固定话术（不向调用方泄漏内部异常细节）
            logger.exception("reindex failed")
            raise HTTPException(500, detail={"code": "reindex_failed",
                                             "message": "重建失败，详见服务端日志"})


# —— Task 7：索引版本列表与只读重建 preview（规格 §4 / §7）。两条都是纯读路径：
# 只有 GET /reindex/preview 会跑 build_corpus()（约 1 秒），POST /reindex 不重复跑它——
# 重建自己就会解析一遍，preview 的职责只是让人在按二次确认之前看到规模量级。
def _target_hash() -> str:
    """目标语料 hash。规格 §12：`distilled_commit_hash()` 拿不到 hash → 503 `corrupt_corpus_git_state`。"""
    try:
        return distilled_commit_hash()
    except ValueError:
        logger.exception("cannot resolve distilled git state")
        raise HTTPException(503, detail={"code": "corrupt_corpus_git_state",
                                         "message": "读不到语料的 git 状态，详见服务端日志"})


# `build_corpus()` 的键名原样就是 `corpus_counts` 的键名——不映射成 loaders 的源名
# （`herbs` 不是 `herb`），前端 T11 的 ReindexPreview 按这些键取值。其中两个键不是行列表
# 而是聚合对象：`vocab`（HerbVocab）与 `pairs`（PairingResult），对它们 len() 直接 TypeError，
# brief 的字典推导在这里会把 preview 打成 500。所以显式取它们的主集合行数，其余一律 len()。
_CORPUS_PRIMARY_ROWS = {"vocab": "names", "pairs": "pairs"}


def _corpus_counts(corpus: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name, value in corpus.items():
        primary = _CORPUS_PRIMARY_ROWS.get(name)
        if primary is not None:
            value = getattr(value, primary)
        counts[name] = len(value)
    return counts


def _version_item(row: IndexVersion | None) -> dict | None:
    if row is None:
        return None
    return {"id": row.id, "status": row.status, "commit_hash": row.commit_hash,
            "formula_count": row.formula_count, "herb_count": row.herb_count,
            "acupoint_count": row.acupoint_count, "case_count": row.case_count,
            "chunk_count": row.chunk_count, "embedding_model_version": row.embedding_model_version,
            "chunking_version": row.chunking_version, "extract_rule_version": row.extract_rule_version,
            "notes": row.notes or {}, "created_at": row.created_at.isoformat() if row.created_at else None}


@router.get("/index-versions")
def index_versions(session: Session = Depends(get_session)) -> dict:
    """最近 50 个索引版本，新在前。`current` = 当前 ready 行（没有则 None）。

    每行带规格 §4 的四元组（语料 hash / embedding / chunking / extract rule）与
    `notes.skipped`，版本历史表按这些键渲染。
    「哪行是 current」由 `reindex.current_ready_version` 单点判定（评审 F-C）——
    与 preview、POST /reindex 的复用短路同一口径；50 行上限只约束下面展示用的
    `versions` 列表，不再参与 current 的正确性。
    """
    rows = list(session.scalars(select(IndexVersion).order_by(IndexVersion.id.desc()).limit(50)))
    current = current_ready_version(session)
    return {"current": _version_item(current), "target_commit_hash": _target_hash(),
            "versions": [_version_item(r) for r in rows]}


@router.get("/reindex/preview")
def reindex_preview(session: Session = Depends(get_session)) -> dict:
    """只解析语料、绝不写库：让维护者在二次确认前看到规模量级。

    不给逐实体「+N/-N」差值：那需要 dry-run 整套 loaders。一期给的是
    「变没变」+「目标侧各源行数」+「当前版本各计数」三样，让人自己对照，
    而不是让后端编一个看起来精确的差值。（规格 §7 原文的 `delta` 按这条口径
    落地为 `changed` + 两侧行数对照，plan 已把该改写登记给 T16 回写 §4/§7。）

    与 §7「无 building 中间态」一致：这里不预测任何进行中的状态，只回答
    「按当前语料再跑一次会不会产生新版本」。`changed`/`will_reuse` 用的就是
    POST /reindex 非 force 的复用短路谓词 `reindex.existing_ready`——四元组
    （commit_hash / embedding / chunking / extract rule）全同才复用（评审 F-A /
    R-M5-14：Task 7 brief 的 snippet 只比 commit_hash，规则版本进位而 distilled/
    未动时会谎报 `changed:false, will_reuse:true`，操作者确认后 POST 却全量重建）。
    embedding 版本按管理端 POST 的默认链路取 `default_embedding_model_version()`。
    """
    commit_hash = _target_hash()
    corpus = build_corpus()
    current = current_ready_version(session)
    will_reuse = existing_ready(session, commit_hash,
                                default_embedding_model_version()) is not None
    return {
        "changed": not will_reuse,
        "will_reuse": will_reuse,
        "target_commit_hash": commit_hash,
        "corpus_counts": _corpus_counts(corpus),
        "current": _version_item(current),
    }
