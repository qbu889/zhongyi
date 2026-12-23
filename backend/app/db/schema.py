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
    # 2026-12-23：治症取穴「原文相关主治」摘录纳入 acupoint 切片（BGE-M3 语义取穴召回）
    "ALTER TABLE acupoint_symptom ADD COLUMN IF NOT EXISTS excerpt TEXT NOT NULL DEFAULT ''",
    # M5-A「确认为独立方」登记列；dev 库此前靠手工 ALTER（PRD 行 453），纳入幂等路径供生产建库/升级。
    "ALTER TABLE pending_formula_name ADD COLUMN IF NOT EXISTS decided_name TEXT",
    # 2026-12-24：候选判定依据持久化（此前 note 端点接受但不落库）。
    "ALTER TABLE pending_formula_name ADD COLUMN IF NOT EXISTS decision_note TEXT",
    # 奇穴 meridian=NULL 会让 UNIQUE(name, meridian) 在 ON CONFLICT 下永不命中，重复 reindex
    # 曾把 11 个奇穴插成重复行（2026-12-22 实测）。先清理历史重复（含其症状行），再规范为空串。
    """DELETE FROM acupoint_symptom s USING acupoint a, acupoint b
        WHERE s.acupoint_id = a.id AND a.name = b.name
          AND a.meridian IS NULL AND b.meridian IS NULL AND a.id > b.id""",
    """DELETE FROM acupoint a USING acupoint b
        WHERE a.name = b.name AND a.meridian IS NULL AND b.meridian IS NULL AND a.id > b.id""",
    "UPDATE acupoint SET meridian = '' WHERE meridian IS NULL",
    # FR-15 反馈表（2026-12-22）：新表对旧库的幂等补建（create_all 只在 init_db 里跑，
    # 已有库升级/reindex 路径靠这里）。列与 app/db/models.py::AnswerLog 对齐。
    """CREATE TABLE IF NOT EXISTS answer_log (
        id SERIAL PRIMARY KEY,
        message_id INTEGER REFERENCES chat_message(id) ON DELETE SET NULL,
        session_id INTEGER REFERENCES chat_session(id),
        query TEXT NOT NULL DEFAULT '',
        intent_class TEXT NOT NULL DEFAULT '',
        evidence_refs JSONB,
        refused BOOLEAN NOT NULL DEFAULT FALSE,
        vote TEXT NOT NULL,
        reason TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT answer_log_message_id_key UNIQUE (message_id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_answer_log_vote ON answer_log (vote)",
    # E2 收尾（2026-12-24）：feedback 行关联 qa_log，日志看板可标出 👎/👍。
    "ALTER TABLE answer_log ADD COLUMN IF NOT EXISTS qa_log_id INTEGER "
    "REFERENCES qa_log(id) ON DELETE SET NULL",
    "CREATE INDEX IF NOT EXISTS ix_answer_log_qa_log_id ON answer_log (qa_log_id)",
    # E2-①（2026-12-23）：会话 URL 用不透明 token（capability URL），不再暴露可枚举的数字 id。
    # 旧库先补列并回填随机值，再收紧 NOT NULL + 唯一索引。
    "ALTER TABLE chat_session ADD COLUMN IF NOT EXISTS token TEXT",
    "ALTER TABLE chat_session ALTER COLUMN token SET DEFAULT md5(random()::text || clock_timestamp()::text)",
    "UPDATE chat_session SET token = md5(random()::text || id::text || clock_timestamp()::text) "
    "|| md5(random()::text || id::text) WHERE token IS NULL OR token = ''",
    "ALTER TABLE chat_session ALTER COLUMN token SET NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_chat_session_token ON chat_session (token)",
)


def ensure_search_indexes(bind) -> None:
    bind.execute(text(HNSW_INDEX_SQL))
    for sql in IDEMPOTENT_DDL:
        bind.execute(text(sql))
