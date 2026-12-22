"""生产建库 CLI：`python scripts/init_db.py [--no-reindex]`

幂等（不 DROP 任何表/数据）：首次启动建表 + 建索引 + 建检索索引；
旧库升级时补列（ensure_search_indexes）+ 四元组变化时自动重建索引。
"""

import argparse
import json
import os
import sys
from pathlib import Path

# 以 `python scripts/init_db.py` 直接运行时，sys.path[0] 是 scripts/，需补上 backend/
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.db.init import init_database  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="中医经方 RAG · 生产建库/升级（幂等）")
    parser.add_argument("--url", default=os.environ.get("DATABASE_URL", settings.database_url),
                        help="目标数据库 URL（默认取 DATABASE_URL / settings.database_url）")
    parser.add_argument("--no-reindex", action="store_true",
                        help="只建表/补列/建索引，不建检索索引")
    args = parser.parse_args()

    result = init_database(args.url, reindex=not args.no_reindex)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())