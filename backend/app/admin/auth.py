"""管理端鉴权：共享口令 → 无状态 HMAC cookie。

无状态是刻意的：不引入 session 表、不因进程重启把登录态弄丢，也不需要后台清理。
TTL 到点自然失效；改 `ADMIN_TOKEN` 即整体作废（旧 cookie 全部验不过）。
fail-closed：口令未配置或短于 16 字符时，管理端整体不可用（`admin_enabled()` 为 False）。
"""
import hashlib
import hmac
import time
from urllib.parse import urlsplit

from app.config import settings

COOKIE_NAME = "zhongyi_admin"
MIN_TOKEN_LENGTH = 16
_COOKIE_MAX_AGE = 1800


def admin_enabled() -> bool:
    return len(settings.admin_token) >= MIN_TOKEN_LENGTH


def _sign(expiry: int) -> str:
    return hmac.new(settings.admin_token.encode(), str(expiry).encode(),
                    hashlib.sha256).hexdigest()


def issue_cookie(ttl: int | None = None) -> tuple[str, int]:
    configured = settings.admin_session_ttl
    max_age = configured if configured and configured > 0 else _COOKIE_MAX_AGE
    expiry = int(time.time()) + (ttl if ttl is not None else max_age)
    return f"{expiry}.{_sign(expiry)}", expiry


def verify_cookie(value: str | None) -> bool:
    if not value or not admin_enabled():
        return False
    stamp, _, signature = value.partition(".")
    try:
        expiry = int(stamp)
    except ValueError:
        return False
    if not stamp.isascii() or not stamp.isdigit():   # 只收规范十进制秒，杜绝 "+17…"/"1_7…"/空格
        return False
    if expiry < int(time.time()):
        return False
    # compare_digest 对含非 ASCII 的 str 会抛 TypeError，而 cookie 值来自远端头：必须比 bytes
    return hmac.compare_digest(signature.encode(), _sign(expiry).encode())


def login_ok(token: str) -> bool:
    if not admin_enabled():
        return False
    # 同理：用户粘贴中文口令是正常输入，不能让它冒成 500
    return hmac.compare_digest((token or "").encode(), settings.admin_token.encode())


def cookie_max_age() -> int:
    configured = settings.admin_session_ttl
    return configured if configured and configured > 0 else _COOKIE_MAX_AGE


def origin_allowed(origin: str | None, host: str | None) -> bool:
    """写请求的 Origin 校验（CSRF 纵深，SameSite=Lax 之后的第二道）。

    规则（按顺序）：
    1. 没有 Origin 头 → 放行（curl / 服务端到服务端客户端不发送 Origin）。
    2. 配了 `ADMIN_ALLOWED_ORIGINS`（逗号分隔完整 origin）→ Origin 必须命中白名单。
    3. 未配 → 要求 Origin 的 host[:port] 与请求 `Host` 头一致（同源）。
    `Origin: null`（沙箱 iframe 等）永不通过白名单/同源匹配。
    """
    if origin is None:
        return True
    origin = origin.strip().rstrip("/")
    allowed = [item.strip().rstrip("/") for item in settings.admin_allowed_origins.split(",")
               if item.strip()]
    if allowed:
        return origin in allowed
    parsed = urlsplit(origin)
    return bool(host) and bool(parsed.netloc) and parsed.netloc.lower() == host.strip().lower()
