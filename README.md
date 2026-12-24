# 中医经方 RAG 系统

以《伤寒论》《金匮要略》、神农本草经、针灸与医案蒸馏语料为唯一知识源的经方问答与检索系统。
所有方剂、药味、剂量、穴位与医案结论都必须来自本地库（`distilled/` / 索引表），证据不足时拒答，不套用通用模板。

**技术栈**：FastAPI + SQLAlchemy + PostgreSQL/pgvector（后端与检索）· Next.js 16 + React 19 + Tailwind（前端）· 可选 BGE-M3 语义向量。

## 核心能力

| 模块 | 说明 |
|---|---|
| 检索 | 方剂 / 中药 / 穴位 / 医案四库混合检索（精确、字面、向量）；查询先做空白与常见繁体→简体归一，方名支持加减方补「汤」尾与同长 1 字错字兜底（错字冲突时优先正式方）；`/api/search` |
| 问答 | 意图 A–F 六类（辨证、定方、药性、取穴、医案、综合）；SSE 流式输出、引用锚点、证据不足拒答、古制剂量换算状态与克数 |
| 安全边界 | 会话用不可枚举 token；A/F 辨证定方链路下发风险人群提示，首次使用需资质与风险确认；问答原文默认 30 天保留期（到期仅留统计字段） |
| 浏览 | 方剂 / 中药 / 穴位 / 医案 / 辨证框架详情与检索联想 |
| 管理端 | `/admin` 总览与重建（preview / force / 版本历史）、`/admin/quality` 质量报告七面（筛选 + 四表 CSV）、`/admin/logs` 日志看板（分类分布、👍/👎 标记、拒答榜、反馈）、`/admin/pending` 候选方名审核（归并即时生效、确认独立方登记、判定依据留痕） |
| 评测 | `backend/evals/` 检索评测集（99 条 gold）与脚本；Hashing / BGE-M3 两档阈值 |
| 外部 LLM（可选） | 设 `LLM_API_KEY`（可选 `LLM_BASE_URL`、`LLM_MODEL`，OpenAI 兼容接口）启用，仅润色 prose、润色问诊检索语与生成灰框；不写结构化字段、剂量或引用；未配置时用确定性 `FakeLlm`，不联网 |

## 目录

```
backend/            FastAPI 应用、ETL、检索、RAG 编排、管理端 API、测试与评测
  app/etl/          语料解析与入库（parse_classics / loaders / identity …）
  app/search/       检索通道与锚点
  app/rag/          意图、门禁、剂量、Schema 与问答链
  app/api/          公开 API 与 /api/admin/*
  app/db/           模型、幂等 DDL、init、保留期清理
frontend/           Next.js 应用（app/ 路由、components/、lib/、tests/、e2e/）
distilled/          蒸馏后的 Markdown 语料（唯一知识源）
text/               从 PDF 抽取的原文
scripts/            语料抽取与校验脚本（stdlib）
deploy/             nginx HTTPS 反代模板与上线验收（见 deploy/README.md）
docs/               需求文档、裁决与遗留清单、设计与计划
docker-compose.yml  一键起 DB + 后端 + 前端（可选 https profile）
```

## 本地开发

前置：Python（`backend/.venv` 已带依赖；否则 `pip install -r backend/requirements.txt`）、Node.js、PostgreSQL 16 + pgvector、本机数据库 `zhongyi_test` / `zhongyi_e2e` 等。

```bash
# 后端（8001 是 e2e/本地常用端口；8000 可能被其他应用占用）
cd backend
.venv/bin/python scripts/init_db.py          # 幂等建表/补列/建索引/首次重建
.venv/bin/uvicorn --factory app.main:create_app --host 127.0.0.1 --port 8001

# 前端（另开终端）
cd frontend
BACKEND_ORIGIN=http://127.0.0.1:8001 npm run dev   # http://localhost:3000
```

`init_db.py` 读取 `DATABASE_URL`（默认本地 `postgresql+psycopg://linziwang@localhost:5432/zhongyi_test` 类地址，按环境覆盖）。
向量后端默认 `hashing`（轻量、确定）；真实语义检索需 `EMBED_BACKEND=bge-m3` 并重建索引（见 `docs/需求文档-RAG系统.md`）。

### Docker Compose

```bash
docker compose up -d --build                              # 默认 hashing；前端 :3000，后端 :8002→8000，DB :5433
INSTALL_BGE_M3=1 EMBED_BACKEND=bge-m3 ADMIN_TOKEN=... docker compose up -d --build
```

生产 HTTPS 反代：`deploy/nginx.conf` + `docker compose --profile https up -d`，必设 `ADMIN_TOKEN`、`ADMIN_ALLOWED_ORIGINS=https://<域名>`、`ADMIN_COOKIE_SECURE=1`，完整上线清单见 [deploy/README.md](deploy/README.md)。

## 测试与验收

```bash
# 后端全量（约 6-7 分钟；需要本机 PostgreSQL）
cd backend && .venv/bin/python -m pytest -q

# 前端单测 / 类型检查 / 构建
cd frontend && npx vitest run && npm run typecheck && npm run build

# Playwright（app 28 + admin 17；跑完重置 e2e 库）
cd frontend && PW_BROWSER_CHANNEL=chrome E2E_ADMIN_TOKEN="e2e-local-$(date +%s)-token-run" npx playwright test
cd backend && DATABASE_URL="postgresql+psycopg://linziwang@localhost:5432/zhongyi_e2e" .venv/bin/python scripts/e2e_bootstrap.py
```

## 语料管线（旧五 skill 前置）

`PDF → text/ → scripts/*.py → distilled/*.md`。`scripts/` 为纯 stdlib 抽取器；`.claude/skills/` 保留早期五个 Claude Code skill（方剂/辨证/药性/取穴/医案）作为语料检索辅助，当前产品主体是上面的 RAG 系统。语料变更后需重建索引（管理端 `/admin` 强制重建或 `init_db.py` 流程）；注意 `distilled/` 中编号子目录版本是权威副本。

## 文档

- `docs/需求文档-RAG系统.md` — 需求、口径、验收记录（§6.5 注记、§10 未决项、§13 边界）
- `docs/M4-裁决与遗留清单.md` — 历史裁决与收口记录
- `deploy/README.md` — HTTPS 反代与上线验收
- `PIPELINE.md`、`distilled/README.md` — 语料蒸馏与清单

> 免责声明：本系统输出为本地古籍蒸馏资料的整理与检索结果，不构成诊疗建议；用药与针灸请由执业中医师面诊决定。
