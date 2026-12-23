"""E2-②：问答原文保留期清理（默认 30 天，`QUERY_RETENTION_DAYS` 可配）。

只清空自由文本（`qa_log.query`、`answer_log.query`、`answer_log.reason`），
保留意图、拒答、命中数、证据引用、投票与时间，供统计与 bad case 分析继续使用。
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, update
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import AnswerLog, QaLog

PURGE_INTERVAL_SECONDS = 3600
_last_purge_monotonic = 0.0


def purge_expired_queries(
    session: Session,
    *,
    now: datetime | None = None,
    retention_days: int | None = None,
) -> dict:
    """清空超过保留期的问答原文；幂等。`retention_days <= 0` 时不执行。"""
    days = settings.query_retention_days if retention_days is None else retention_days
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if days <= 0:
        return {"retention_days": days, "disabled": True,
                "cutoff": None, "answer_log_cleared": 0, "qa_log_cleared": 0}
    cutoff = now - timedelta(days=days)

    answered = session.execute(
        update(AnswerLog)
        .where(and_(AnswerLog.created_at < cutoff,
                    or_(AnswerLog.query != "", AnswerLog.reason.is_not(None))))
        .values(query="", reason=None)
        .execution_options(synchronize_session=False)).rowcount
    asked = session.execute(
        update(QaLog)
        .where(and_(QaLog.created_at < cutoff, QaLog.query != ""))
        .values(query="")
        .execution_options(synchronize_session=False)).rowcount
    session.flush()
    return {"retention_days": days, "disabled": False,
            "cutoff": cutoff.isoformat(),
            "answer_log_cleared": answered or 0, "qa_log_cleared": asked or 0}


def maybe_purge_expired_queries(session: Session) -> dict | None:
    """进程内每小时最多清理一次（写路径顺带调用，避免长驻进程永不清理）。"""
    global _last_purge_monotonic
    current = time.monotonic()
    if _last_purge_monotonic and current - _last_purge_monotonic < PURGE_INTERVAL_SECONDS:
        return None
    _last_purge_monotonic = current
    return purge_expired_queries(session)
