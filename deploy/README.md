# HTTPS 反向代理部署（上线前检查）

本目录提供生产用 nginx 反代模板 `nginx.conf` 与可选 compose 服务（`profiles: ["https"]`）。
目标是让浏览器只通过一个 HTTPS 同源入口访问前端与 `/api`，并让管理端 cookie 带 `Secure`。

## 1. 必设环境变量（`.env` 或 compose 环境）

| 变量 | 生产值 | 说明 |
|---|---|---|
| `ADMIN_TOKEN` | 至少 16 字符的随机串 | 未设置时管理端 fail-closed（503 `admin_disabled`） |
| `ADMIN_ALLOWED_ORIGINS` | `https://example.com`（与浏览器地址栏完全一致，含非 443 端口） | 管理端写请求 Origin 校验白名单；`null` 一律拒绝 |
| `ADMIN_COOKIE_SECURE` | `1` | 仅在 HTTPS 入口后开启；明文 http 下开启会让 cookie 不回传 |
| `QUERY_RETENTION_DAYS` | 默认 `30`（`0` 关闭） | 问答原文保留期 |
| `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` | 可选，默认留空 / OpenAI 官方地址 / `gpt-4o-mini` | OpenAI 兼容接口，仅润色 prose、问诊检索改写与灰框；留空使用确定性 FakeLlm |

## 2. 证书与启动

1. 将证书放到 `deploy/certs/fullchain.pem` 与 `deploy/certs/key.pem`（或用 `TLS_CERT_DIR` 指向宿主目录）。
2. 启动：

```bash
ADMIN_TOKEN=... ADMIN_ALLOWED_ORIGINS=https://example.com ADMIN_COOKIE_SECURE=1 \
  docker compose --profile https up -d --build
```

3. 生产网络只暴露 nginx 的 80/443（compose 里 `HTTP_PORT`/`HTTPS_PORT` 可改绑 `127.0.0.1` 或前置防火墙），
   收紧 `db`(5433)、`backend`(8002)、`frontend`(3000) 的公网端口；应用内 `/api` 由 nginx 反代，
   前端同源即可，不依赖浏览器直连后端端口。

模板要点：`/api/` 反代到 `backend:8000` 且 `proxy_buffering off`（SSE 流式逐事件到达）、
`proxy_read_timeout 300s`；`/` 反代到 `frontend:3000`；80 端口 301 到 HTTPS；
保留 `Host: $http_host` 并传 `X-Forwarded-Proto https`（Next.js rewrite 与后端转发头一致）。

## 3. 上线验收清单

```bash
# 未登录探针（应 200，authenticated=false）
curl -s https://example.com/api/admin/session
# 允许的 Origin 登录：应 200，且 Set-Cookie 含 HttpOnly; SameSite=lax; Secure
curl -i -c jar.txt -H "Origin: https://example.com" -H "Content-Type: application/json" \
  -d "{\"token\":\"$ADMIN_TOKEN\"}" https://example.com/api/admin/session
# 带上 cookie 的管理端只读接口（应 200）
curl -b jar.txt https://example.com/api/admin/logs?limit=1
# 伪造 Origin 登录（应 403 admin_origin_forbidden）
curl -i -H "Origin: https://evil.example" -H "Content-Type: application/json" \
  -d "{\"token\":\"$ADMIN_TOKEN\"}" https://example.com/api/admin/session
# SSE 应逐事件输出 event: meta / progress / citation / token / done
curl -N -H "Content-Type: application/json" -d '{"question":"桂枝汤治什么"}' https://example.com/api/chat/stream
```

浏览器再走一遍：打开 `https://example.com/admin` 登录 → 进入 `/admin/logs` 正常加载；
开发者工具里 `zhongyi_admin` cookie 为 `Secure; HttpOnly; SameSite=Lax`。

## 4. 本地实测记录（2026-12-24）

Docker 守护进程未启动，容器级 nginx 未跑；以本机 nginx + 自签证书 + 真实后端/Next 产物完成等价验证：

- `nginx -t`：`deploy/nginx.conf`（替换为本地 upstream/证书路径后）语法通过；`docker compose --profile https config -q` 通过。
- 本机 nginx 监听 `https://localhost:8443`，`/api/` → uvicorn `127.0.0.1:8001`（`ADMIN_TOKEN`、`ADMIN_ALLOWED_ORIGINS=https://localhost:8443`、`ADMIN_COOKIE_SECURE=1`），`/` → `next start` 3000。
- `POST /api/admin/session`（Origin=`https://localhost:8443`）：200，`Set-Cookie: zhongyi_admin=...; HttpOnly; Max-Age=1800; Path=/; SameSite=lax; Secure`。
- 带该 cookie 的 `GET /api/admin/session` 与 `/api/admin/logs?limit=1` 返回 200；伪造 Origin 返回 403 `admin_origin_forbidden`。
- 经反代 `POST /api/chat/stream` 收到 `meta` / `progress` / `citation` 事件（关闭缓冲生效）。
- Chrome（Playwright，`ignoreHTTPSErrors`）打开 `https://localhost:8443/admin` 登录后 `/admin/logs` 正常渲染、0 page error；cookie `secure=true, httpOnly=true`。
- **未验证项**：真实公网域名 + 受信 CA 证书签发/续期（需上线环境域名解析与 ACME 账号）；容器内 `nginx:1.27-alpine` 镜像运行（Docker 未起）。
