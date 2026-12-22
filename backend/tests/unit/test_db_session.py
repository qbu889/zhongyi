"""get_session 的 engine 复用（压测时发现每请求新建 engine/连接池的回归锁）。"""

from sqlalchemy.orm import Session

from app.config import settings
from app.db import session as session_mod


def test_engine_is_cached_per_url():
    url = "postgresql+psycopg://u@localhost:1/db_cache_a"
    assert session_mod._engine_for(url) is session_mod._engine_for(url)
    assert session_mod._engine_for("postgresql+psycopg://u@localhost:1/db_cache_b") \
        is not session_mod._engine_for(url)


def test_get_session_uses_cached_engine_and_closes(monkeypatch):
    url = "postgresql+psycopg://u@localhost:1/db_cache_sess"
    monkeypatch.setattr(settings, "database_url", url)
    gen = session_mod.get_session()
    s = next(gen)
    assert isinstance(s, Session)
    assert s.get_bind() is session_mod._engine_for(url)
    closed = []
    real_close = s.close
    s.close = lambda: (closed.append(True), real_close())[1]   # 实例级探针
    gen.close()   # 触发 finally → session.close()
    assert closed == [True]