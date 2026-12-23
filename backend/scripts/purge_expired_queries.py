"""E2-②：手动/定时清理过期问答原文（容器启动 init_db 与每次对话写路径也会触发）。"""

import json

from app.config import settings
from app.db.retention import purge_expired_queries
from app.db.session import make_engine
from sqlalchemy.orm import Session


def main() -> None:
    engine = make_engine(settings.database_url)
    try:
        with Session(engine) as session:
            print(json.dumps(purge_expired_queries(session), ensure_ascii=False))
            session.commit()
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
