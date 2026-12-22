"""`app.api.admin` 包（issue #10 拆分）：对外只暴露 `public_router` / `router` 与公共符号。

导入各子模块即完成路由注册（装饰器副作用）；`main.py` 与测试只认 `app.api.admin`。
"""
from .common import (LoginBody, _admin_disabled, _session_state, login, logout,
                     public_router, require_admin, router, session_state)
from . import logs, pending, quality, reindex_routes  # noqa: F401  路由注册

__all__ = ["public_router", "router", "require_admin", "LoginBody", "login", "logout",
           "session_state", "_session_state", "_admin_disabled",
           "logs", "pending", "quality", "reindex_routes"]
