"""切片 → 向量 → `chunk_vector`（幂等 upsert + 清理已不存在的旧切片）。"""

from collections import Counter
from typing import Sequence

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.models import ChunkVector
from app.embed.chunk import Chunk, build_chunks

BATCH = 128


def reindex_embeddings(session, embedder, chunks: Sequence[Chunk] | None = None) -> dict:
    """写回 `chunk_vector`，自然键 `(ref_type, ref_id, chunk_index)`。

    同一批数据重跑只更新不新增——蓝绿索引要求两轮切片可逐条比对。
    """
    chunks = list(build_chunks(session) if chunks is None else chunks)
    by_type: Counter[str] = Counter()

    for start in range(0, len(chunks), BATCH):
        batch = chunks[start:start + BATCH]
        vectors = embedder.embed([c.content for c in batch])
        rows = [{"ref_type": c.ref_type, "ref_id": c.ref_id, "chunk_index": c.chunk_index,
                 "content": c.content, "embedding": v} for c, v in zip(batch, vectors)]
        stmt = pg_insert(ChunkVector).values(rows)
        session.execute(stmt.on_conflict_do_update(
            index_elements=["ref_type", "ref_id", "chunk_index"],
            set_={"content": stmt.excluded.content, "embedding": stmt.excluded.embedding}))
        by_type.update(c.ref_type for c in batch)

    # 本轮切片集里已不存在的键必须删掉：否则表结构清理（如奇穴去重）后旧向量会成孤儿留在索引里，
    # 被检索命中后指向已被删除的行（/api/evidence 404）。
    new_keys = {(c.ref_type, c.ref_id, c.chunk_index) for c in chunks}
    stale = [row.id for row in session.execute(
        select(ChunkVector.id, ChunkVector.ref_type, ChunkVector.ref_id, ChunkVector.chunk_index))
        if (row.ref_type, row.ref_id, row.chunk_index) not in new_keys]
    if stale:
        session.execute(delete(ChunkVector).where(ChunkVector.id.in_(stale)))

    return {"chunks": len(chunks), "by_type": dict(by_type), "pruned": len(stale)}
