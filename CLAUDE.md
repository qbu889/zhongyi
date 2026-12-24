# CLAUDE.md

Guidance for Claude Code working in this repository.

## What this repo is
中医经方 RAG 系统（FastAPI + PostgreSQL/pgvector + Next.js），知识源为 `distilled/`（《伤寒论》《金匮要略》、神农本草经、针灸、医案等蒸馏 Markdown）。
`text/` 与 `scripts/` 是更早的 PDF→text→distilled 抽取管线；`.claude/skills/` 保留五个语料检索 skill（fangji/bianzheng/herb/xuewei/anyi）作为辅助，不再是产品主体。
产品口径、验收记录与已知边界以 `docs/需求文档-RAG系统.md`（§6.5、§10、§13）为准；当前状态见 `docs/M4-裁决与遗留清单.md`。

## Commands
```bash
# Backend
cd backend
.venv/bin/python -m pytest -q                       # 全量（~6-7 分钟，需本机 PostgreSQL）
.venv/bin/python -m pytest tests/db/test_xxx.py -q  # 定向
.venv/bin/python scripts/init_db.py                 # 幂等建表/补列/建索引/重建
.venv/bin/uvicorn --factory app.main:create_app --host 127.0.0.1 --port 8001

# Frontend
cd frontend
npx vitest run            # 单测 + MSW
npm run typecheck         # tsc --noEmit
npm run build             # Next 生产构建
PW_BROWSER_CHANNEL=chrome E2E_ADMIN_TOKEN="e2e-local-$(date +%s)-token-run" npx playwright test
# 跑完 e2e 必重置库（仅 zhongyi_e2e，勿碰其他库）：
cd backend && DATABASE_URL="postgresql+psycopg://linziwang@localhost:5432/zhongyi_e2e" .venv/bin/python scripts/e2e_bootstrap.py

# Compose / HTTPS
docker compose config -q
docker compose --profile https config -q
```
e2e 后端固定 8001、前端 3000；`ADMIN_TOKEN` 必须 ≥16 字符，仓库内不得写入真实口令。

## Architecture map
- `backend/app/etl/` — 语料解析与入库。`loaders.py::load_corpus` 幂等 upsert；`pending_formula_name` 的人工字段（decision/decided_by/decided_at/decided_name/decision_note）重跑只刷新置信度等 ETL 字段，不得被覆盖。`decision=confirmed_new` 在下次重建时按 `decided_name` 新建 `formula`（anchor=`admin_confirmed`，只建方、不造组成/剂量；同名既有方 DO NOTHING）。
- `backend/app/db/models.py` + `schema.py::IDEMPOTENT_DDL` — **任何新列/索引都要同时改两处**（models 用于 create_all，DDL 用于旧库幂等升级）；schema 变更补测试并跑全量。
- `backend/app/search/` — 精确/字面/向量检索与锚点；`query.py::normalize_query` 先做空白与常见繁体→简体归一（`traditional.py`，仅查询侧）；精确通道对加减方漏「汤」尾、方名/三字药名同长 1 字错字有受限回退，冲突时优先 `confirmed` 正式方，未命中无歧义才返回。`app/rag/` — 意图分类 A–F、门禁拒答、剂量工具、Schema 与 SSE 编排。剂量只来自语料换算：无 `dose_g` 时如实标「未换算/仅计数/未记载」，不造克数。
- `backend/app/api/chat.py` — 会话全部用不透明 token（`/^[A-Za-z0-9_-]{16,64}$/`，旧数字 id 一律 404）；反馈与问答日志通过 `answer_log.qa_log_id` 关联。写路径触发保留期清理（`app/db/retention.py`，默认 30 天）。
- `backend/app/api/admin/` — `/api/admin/*` 全部 fail-closed（未配 `ADMIN_TOKEN` 503）；写请求校验 Origin（`ADMIN_ALLOWED_ORIGINS`，未配时同源，`null` 拒绝）；错误形状统一 `{"detail":{"code","message"}}`（不要退化成 FastAPI 422 数组）。
- `frontend/app/` + `components/` + `lib/` — 管理端组件 `QualitySection`（表内筛选，导出仍全量）、`PendingTable`（三动作 + 判定依据 + 留痕）、`LogsDashboard`（五卡、分类分布、反馈标记列）；`lib/admin.ts` 的响应类型对着后端 pydantic dump 维护。
- `backend/app/rag/llm.py` — 默认 `FakeLlm`（确定性、不联网）；配 `LLM_API_KEY` 才走 `OpenAiCompatibleLlm`（`LLM_BASE_URL`/`LLM_MODEL` 可覆盖），LLM 只写 prose/检索改写/灰框，绝不写结构化字段、剂量和引用；`compose` 已透传三项环境变量。
- `backend/evals/` — 检索评测 `retrieval_gold.jsonl`（99 条）与 `run.py`；阈值与 embedding 后端绑定，换模型必须重测，不得沿用旧阈值。

## Product / safety invariants
- 所有方/药/穴/医案结论必须本地有据；证据不足返回拒答（仍可给至多 3 条真实候选），不臆造。A/F 非拒答回答带 `risk_notice`，前端首次使用须勾选资质与风险确认才允许发送。
- 文案是产品资产：闭集文案（如「请先勾选确认」「该别名已存在」「已按保留期清除」）与测试逐字绑定，改文案要同步测试与文档，不放宽断言。
- 管理端日志含主诉原文：默认保留 30 天（`QUERY_RETENTION_DAYS`，0 关闭）；到期清空 `qa_log.query`、`answer_log.query/reason`，保留统计字段；高频拒答榜过滤空 query。
- 删会话只置空 `answer_log.message_id/session_id` 与 `qa_log.session_id`，不删统计行；不暴露回答正文恢复承诺。
- 旧库/生产升级走 `init_db.py` 的 `create_all` + `IDEMPOTENT_DDL`，不 DROP；重建保持“旧索引可用直到提交、单 ready 版本”语义。
- 生产 HTTPS：`deploy/nginx.conf` + `ADMIN_COOKIE_SECURE=1` + 精确的 `ADMIN_ALLOWED_ORIGINS`；`/api/` 必须关闭 proxy buffering 以保 SSE。上线验收见 `deploy/README.md`。

## Conventions
- 回复与文档用中文；测试断言要可判别（防自证、防空跑），不写脆弱时间/延迟断言；前端测试用 MSW，管理端 e2e 见 `frontend/e2e/admin.spec.ts`。
- 本地验证端口：后端 8001（8000 可能被其他应用占用），前端 3000；e2e 数据库 `zhongyi_e2e`，本地单测库 `zhongyi_test`，不要指向用户其他库。
- 语料抽取（`scripts/*.py`，纯 stdlib）保持既有严格正则与「查不到不编」规则；`distilled/` 以编号子目录版本为权威（顶层带全角括号的旧副本是历史重复项）。
- 改动后运行对应测试并回读产物；涉及 schema/ETL/认证/保留期时跑后端全量，涉及前端交互时跑 vitest + typecheck + build，必要时跑 Playwright 并重置 e2e 库。
