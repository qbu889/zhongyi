"""生产建库路径（app/db/init.py）的实库用例。

独立临时库 zhongyi_init_test（不碰会话级 zhongyi_test 夹具），验证：
- 空库 init 建齐全部表 + herb.nature / pending_formula_name.decided_name 列
- 重复执行幂等且不清数据
- 旧库缺列（DROP COLUMN 模拟）→ ensure 路径补回
- reindex=True 走 run_reindex 建出 ready 版本与切片
"""

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from app.config import settings
from app.db.init import init_database
from app.db.models import Base

INIT_DB = "zhongyi_init_test"


@pytest.fixture
def init_db_url():
    base = make_url(settings.database_url)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT", future=True)
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{INIT_DB}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{INIT_DB}"'))
    try:
        yield base.set(database=INIT_DB)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{INIT_DB}" WITH (FORCE)'))
        admin.dispose()


def test_init_database_creates_schema_and_is_idempotent(init_db_url):
    result = init_database(init_db_url, reindex=False)
    assert result["reindex"] is None
    eng = create_engine(init_db_url, future=True)
    try:
        names = set(inspect(eng).get_table_names())
        assert set(Base.metadata.tables) <= names
        assert "nature" in {c["name"] for c in inspect(eng).get_columns("herb")}
        assert "decided_name" in {
            c["name"] for c in inspect(eng).get_columns("pending_formula_name")}
        with eng.begin() as conn:   # 写一行数据，二次 init 不得清掉
            conn.execute(text("INSERT INTO chat_session DEFAULT VALUES"))
        init_database(init_db_url, reindex=False)
        with eng.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM chat_session")).scalar() == 1
    finally:
        eng.dispose()


def test_init_database_restores_dropped_columns_on_upgrade(init_db_url):
    """模拟旧库（缺 decided_name）：create_all 不补列，init 的幂等 DDL 必须补回。"""
    init_database(init_db_url, reindex=False)
    eng = create_engine(init_db_url, future=True)
    try:
        with eng.begin() as conn:
            conn.execute(text("ALTER TABLE pending_formula_name DROP COLUMN decided_name"))
        init_database(init_db_url, reindex=False)
        assert "decided_name" in {
            c["name"] for c in inspect(eng).get_columns("pending_formula_name")}
    finally:
        eng.dispose()


def test_init_database_purges_expired_query_text(init_db_url):
    """E2-②：init_db 启动路径清空超过保留期的问答原文，保留统计行。"""
    from datetime import datetime, timedelta, timezone

    init_database(init_db_url, reindex=False)
    eng = create_engine(init_db_url, future=True)
    try:
        old = datetime.now(timezone.utc) - timedelta(days=31)
        with eng.begin() as conn:
            conn.execute(text("INSERT INTO qa_log (query, intent, refused, top_score, hit_count, created_at) "
                              "VALUES ('过期问题', 'B', false, 0.5, 1, :old)"), {"old": old})
            conn.execute(text("INSERT INTO qa_log (query, intent, refused, top_score, hit_count) "
                              "VALUES ('新问题', 'B', false, 0.5, 1)"))
        result = init_database(init_db_url, reindex=False)
        assert result["retention"]["qa_log_cleared"] == 1
        with eng.connect() as conn:
            assert conn.execute(text("SELECT query FROM qa_log ORDER BY id")).scalars().all() == ["", "新问题"]
    finally:
        eng.dispose()


def test_init_database_builds_index_when_requested(init_db_url):
    first = init_database(init_db_url, reindex=True)
    assert first["reindex"] is not None
    assert first["reindex"]["reused"] is False
    assert first["reindex"]["chunks"] > 0
    second = init_database(init_db_url, reindex=True)
    assert second["reindex"]["reused"] is True
    assert second["reindex"]["version_id"] == first["reindex"]["version_id"]