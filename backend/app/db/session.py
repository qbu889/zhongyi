from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings


def make_engine(url: str | None = None) -> Engine:
    return create_engine(url or settings.database_url, future=True)


def get_sessionmaker(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, future=True)


@lru_cache(maxsize=4)
def _engine_for(url: str) -> Engine:
    """进程内 engine/连接池单例（按 URL 缓存；压测时发现每请求新建 engine 会白开连接）。"""
    return create_engine(url, future=True, pool_pre_ping=True)


@lru_cache(maxsize=4)
def _sessionmaker_for(url: str) -> sessionmaker[Session]:
    return get_sessionmaker(_engine_for(url))


def get_session():
    """FastAPI 依赖：每请求一个 session，请求结束即关；engine 缓存复用连接池。"""
    session = _sessionmaker_for(settings.database_url)()
    try:
        yield session
    finally:
        session.close()