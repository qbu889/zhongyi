"""索引层 DDL（无迁移工具时的幂等兜底）。

`CREATE INDEX IF NOT EXISTS` 是事务性 DDL，必须由**持有写入事务的同一个 session**执行：
另开连接会与未提交的 INSERT 抢表锁。测试建表后由 conftest 调用一次。
"""

from sqlalchemy import text

HNSW_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS ix_chunk_vector_embedding_hnsw "
    "ON chunk_vector USING hnsw (embedding vector_cosine_ops)"
)

# 无迁移工具：`create_all` 不会给已存在的表加列，手工 ALTER 容易漏（见 PRD 现状问题 7）。
# 新列/数据修正一律在这里幂等补：run_reindex 的写入事务内执行，随后 load_corpus 的 upsert 会回填值。
IDEMPOTENT_DDL = (
    "ALTER TABLE herb ADD COLUMN IF NOT EXISTS nature TEXT",   # 2026-12-22：四气（微温/微寒…）
    # M5-A「确认为独立方」登记列；dev 库此前靠手工 ALTER（PRD 行 453），纳入幂等路径供生产建库/升级。
    "ALTER TABLE pending_formula_name ADD COLUMN IF NOT EXISTS decided_name TEXT",
    # 奇穴 meridian=NULL 会让 UNIQUE(name, meridian) 在 ON CONFLICT 下永不命中，重复 reindex
    # 曾把 11 个奇穴插成重复行（2026-12-22 实测）。先清理历史重复（含其症状行），再规范为空串。
    """DELETE FROM acupoint_symptom s USING acupoint a, acupoint b
        WHERE s.acupoint_id = a.id AND a.name = b.name
          AND a.meridian IS NULL AND b.meridian IS NULL AND a.id > b.id""",
    """DELETE FROM acupoint a USING acupoint b
        WHERE a.name = b.name AND a.meridian IS NULL AND b.meridian IS NULL AND a.id > b.id""",
    "UPDATE acupoint SET meridian = '' WHERE meridian IS NULL",
)


def ensure_search_indexes(bind) -> None:
    bind.execute(text(HNSW_INDEX_SQL))
    for sql in IDEMPOTENT_DDL:
        bind.execute(text(sql))
