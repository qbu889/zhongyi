"""生产建库 / 升级入口（幂等、不删数据）。

与 `app/dev/bootstrap.py`（e2e 专用，drop_all 后重建）相对：
1. `CREATE EXTENSION IF NOT EXISTS vector`（必须在 create_all 之前：chunk_vector 依赖 vector 类型）
2. `Base.metadata.create_all` —— 只建缺失的表；已存在的表与数据一律不动
3. `ensure_search_indexes` —— HNSW 索引 + 幂等 ALTER/数据修正（旧库升级走同一条路径）
4. 默认 `run_reindex`（非 force）：语料/embedding/chunking/extract 四元组未变则复用现有 ready 版本，
   变了才重建并以新版本原子发布。

安全约束：本模块不执行任何 DROP / TRUNCATE，可重复执行。
"""

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session


def init_database(url: str, *, reindex: bool = True) -> dict:
    """在 `url` 指向的库上建表 + 幂等补列/索引 + （可选）重建索引。

    返回 `{"reindex": None | {"version_id", "reused", "chunks", "embedding_model_version"}}`。
    """
    from app.admin.reindex import run_reindex
    from app.db.models import Base
    from app.db.schema import ensure_search_indexes

    engine = create_engine(url, future=True)
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.create_all(engine)
        with engine.begin() as conn:
            ensure_search_indexes(conn)
        out: dict = {"reindex": None}
        # E2-②：启动时清理过期问答原文（保留统计字段），重复执行幂等。
        from app.db.retention import purge_expired_queries
        with Session(engine) as session:
            out["retention"] = purge_expired_queries(session)
            session.commit()
        if reindex:
            with Session(engine) as session:
                report = run_reindex(session)
                session.commit()
                out["reindex"] = {
                    "version_id": report.version_id,
                    "reused": report.reused,
                    "chunks": report.chunks,
                    "embedding_model_version": report.embedding_model_version,
                }
        return out
    finally:
        engine.dispose()