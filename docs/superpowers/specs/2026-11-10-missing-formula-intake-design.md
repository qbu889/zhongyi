# 无定方引导问诊与灰框兜底 — 设计说明

- 日期：2026-11-10
- 状态：已实施（M6）
- 上游：`docs/需求文档-RAG系统.md` FR-3 / FR-5 / D1 / NFR-3、§6.2.4、§6.3；`CLAUDE.md`「诊断必须严格本地」；`PIPELINE.md` §6
- 关联问题：`/chat/30`（「常年喝牛奶 小腿肿痛」）返回 `answered` 但「定方」为空，且把三条无关条文当作「辨证」展示

## 1. 问题与证据

session 30 的实测链路：

1. 意图判为 A（辨证），top1 0.586 刚过 0.55 阈值，门禁放行；
2. 命中四条：问21（乳房肿块/月经延后）、问3（血糖 138）、小陷胸汤条文、问21 的另一切片——与「牛奶 + 小腿肿痛」均无实质对应；
3. 命中的医案都不带结构化 `treatment_formula_ids`，也没有整名精确的方剂命中；
4. 构建器把「定方」写成 `本条未落到结构化方剂`，但状态仍是 `answered`，正文照常渲染。

现有问诊机制（`status=needs_more_info` + `IntakeCard` + 摘要回填）只在 `build_followup` 判定为「泛泛主诉」时触发；含具体症状词的问句直接放行检索，因此上述场景永远不会进入问诊。

**结论**：缺的不是问诊卡，而是

- 触发条件：A/F 类「检索到了东西但没有定方」应进入问诊，而不是把噪声当结论；
- 上下文：重查时只拿问诊摘要去查，丢掉了原始主诉；
- 兜底：本地确实定不出方时，没有可控的模型输出位置。

## 2. 目标与非目标

### 目标

1. A/F 类回答只要「门禁通过、但没有落到结构化经方」，就自动展开完整问诊卡（七条基准 + 十问），不再输出「无定方的 answered」。
2. 问诊提交后，用「原始主诉 + 问诊摘要」重新检索；该轮**不再二次追问**。
3. 重查后仍无定方时，如实呈现：相关条文标注为语义近邻、定方写明未定出；有 `LLM_API_KEY` 时在 `general_note` 灰框给出通用框架梳理。
4. 门禁拒答的 FR-3 语义不变（`status=refused`、不编造正文）；A/F 拒答卡提供**显式**「补充问诊再查」入口，不自动展开。
5. 无 key 时全链路可运行：不联网、不生成灰框，行为可解释、可测试。

### 非目标

- 不引入多轮（>1 轮）递进追问；问诊卡只自动出现一次。
- 不让模型参与定方、选方、排序或改写引用；模型只在 `general_note` 与检索句润色两个位置出现。
- 不新增数据库表/列、不改 `qa_log` 结构、不改管理端页面。
- 不新增 Python/前端依赖，不改变默认 `HashingEmbedder` 路径与已校准的 0.55 阈值。
- 不改方/药/穴实体类问句的拒答与回答逻辑。

## 3. 关键判定：`formula_resolved`

`Answer` 新增可选字段：

```python
formula_resolved: bool | None = None
# None = 不适用（B/C/D/E 与拒答）；False = 已检索但没有落到结构化经方；True = 有
```

构建规则（由 builder 显式赋值，不做字符串嗅探）：

| 构建器 | `formula_resolved` |
|---|---|
| `build_syndrome` (A) | `_treatment_section` 返回了方（`治：…`）→ True；否则 False |
| `build_composite` (F) | 命中 `formula` 实体的「组成」段 → True；否则 False（辨证链里被丢弃的方不算，见 §5.4） |
| `build_formula` / `build_herb` / `build_acupoints` / `build_case` | None |
| `_refusal` | None |

前端 `Answer` 类型同步加 `formula_resolved?: boolean | null`；历史消息缺该字段时按 `null` 处理（旧数据不显示横幅）。

## 4. 触发条件与状态机

### 4.1 自动问诊（只此一条）

```
intent ∈ {A, F}
且 门禁通过（decision.refused == False）
且 answer.formula_resolved is False
且 本轮不是 intake 轮
→ status = "needs_more_info"
```

包装后的 `needs_more_info` 载荷：

- `followup`：`build_followup(question)`；返回空时用固定的三条（部位 / 寒热汗出二便 / 睡眠胃口精神）。
- `sections`、`citations`、`candidates`、`top_score`：**保留**，供「跳过问诊」路径如实展示；前端默认隐藏。
- `prose = ""`：问诊卡轮不流式输出正文，避免把隐藏的 sections 当成回答。
- `headline`：`信息还不够，先按十问补充：`（沿用现有文案）。

### 4.2 不改变的行为

- 泛泛主诉（`build_followup` 命中）仍按原逻辑在检索前直接 `needs_more_info`，`sections=[]`。
- 门禁拒答（A/F/B/C/D/E）仍是 `refused` + 候选，不自动问诊。理由：`乳腺癌靶向药有哪些` 这类库外问题被强行套七条基准，既不合逻辑也会破坏 FR-3 的拒绝语义。
- A/F 拒答卡新增显式入口「补充问诊再查」：点击后在该轮内展开 `IntakeCard`，提交走 §5 的 intake 契约；不点击不产生任何额外请求。为使入口可用，服务端在 A/F 冷拒答时也填充 `followup`（`build_followup(question)`，空则用固定三条）；该字段不触发 UI，只作为入口可用性与文案来源。

### 4.3 跳过问诊

`skip_intake` 不发请求：

- 若 `needs_more_info.sections` 非空：渲染「基于不完整信息，以下辨证仅供参考」+ `AnswerBody`（含 `formula_resolved=false` 横幅）。
- 若 `sections` 为空且 `candidates` 非空：渲染 `RefusalCard` 候选 + 同一提示。

## 5. 问诊提交与重查

### 5.1 API 契约

`ChatRequest` 新增（`/api/chat` 与 `/api/chat/stream` 共用同一模型）：

```python
intake: bool = False   # 本轮是否为问诊摘要回填；默认 False，旧客户端不受影响
```

前端 `streamChat(question, sessionId, handlers, signal, intake = false)` 透传到请求体；`useChatTurn.run` 增加同名参数。

摘要轮的 `question` 是长文本，不能直接拿去当拒答卡标题。前端为新 Turn 记一个仅用于展示的 `displayQuestion`（= 被补充的原始主诉）；拒答卡与顶部提示用 `displayQuestion`，发给服务端的仍是摘要。该字段不落库，历史回放沿用存储的原文。

问诊卡提交时：

- 消息正文仍是 `formatIntakeSummary(draft)`（保持历史回放与测试的可读性）；
- `intake = true`；`session_id` 用当前会话。

### 5.2 上下文拼接（服务端）

`answer_question` 在 `intake=True` 时读取同一 session 中**上一条 `role="user"` 消息**的 `text`，按

```
<原始主诉>\n主诉补充（问诊卡）：…
```

拼成检索句。若找不到上一条用户消息，退化为摘要本身。

该拼接只用于意图分类与检索，不写回数据库；落库的仍是摘要原文。

### 5.3 intake 轮的状态

```
intake == True
→ 永不返回 needs_more_info（防死循环）
→ 门禁通过 + 有定方        : answered（正常回答）
→ 门禁通过 + 无定方        : answered + formula_resolved=false + 相关条文 + 灰框（若有 key）
→ 门禁拒绝                 : refused + candidates + 灰框（若有 key）
```

冷拒答（`intake=False` 的门禁拒答）不生成灰框。

### 5.4 组合类（F）的诚实边界

`build_composite` 目前只取辨证链的第一段（辨证），丢弃了辨证链可能定出的方。本轮**不改变**这一输出结构：

- 只有「组成」段存在才算 `formula_resolved=True`；
- 辨证链内部定出但未展示的方 → `False`，走问诊；重查后若仍只定在辨证链内部，仍按无定方呈现。
- 把它合并进 F 的回答结构属于独立改动，记入遗留，不在本设计内顺手做。

## 6. 模型的职责与边界

### 6.1 接口

`LlmClient` 协议由 1 个方法扩为 3 个；`FakeLlm` 给出确定性降级：

```python
class LlmClient(Protocol):
    def compose(self, answer: Answer) -> str: ...
    def rewrite_query(self, text: str) -> str: ...        # Fake: 原样返回
    def general_note(self, context: str) -> str | None: ...  # Fake: None
```

`OpenAiCompatibleLlm` 实现两个新方法，均复用现有 `llm_base_url / llm_model / llm_api_key`，不新增配置项。

### 6.2 检索句润色

- 仅在 `intake=True` 且配置了 key 时调用；输入是 §5.2 的拼接句。
- 失败、超时、返回空 → 原样使用拼接句。
- prompt 硬约束：只允许改写语序与合并重复，不得新增症状、方名、药名、穴位；输出单行纯文本。

### 6.3 灰框 `general_note`

- 仅在 §5.3 的后两种「重查后仍无定方 / 仍拒答」时调用。
- 输入：原始主诉、问诊摘要、Top 3 命中标题与片段（只作为「库内检索到的条文」上下文）。
- prompt 硬约束：
  - 不得新增本地库没有的方名、药名、穴位、剂量；
  - 不得给出诊断结论或用药建议；
  - 只做通用框架梳理（如还需要观察什么）、建议补充的信息、必要时及时面诊；
  - 200 字以内，纯文本。
- 服务端截断到 200 字并去空白；空结果视为 None。
- 失败/超时（沿用 30s 超时，单次调用）→ None，不阻断回答，不重试。
- 前端固定文案：「通用框架说明（非本库内容）：」——已有 `GeneralNote` 组件，不新增样式。
- 残余风险：prompt 约束不能从机制上保证模型不点名实体；灰框不挂角标、明确标注非本库内容，且不进入 `sections/citations`。该风险写进验收记录，不用测试假装已消除。

### 6.4 无 key 时

- `rewrite_query` 恒等、`general_note` 恒 None；
- 不发起任何网络请求（测试用 `monkeypatch` 强制 `FakeLlm`，与现有约定一致）；
- 无定方的最终回答仍有固定说明：「本地库未定出对应经方」，不出现灰框。

## 7. 最终呈现（重查后仍无定方）

`status=answered`、`formula_resolved=false`：

- 「相关条文」段：Top 3，标题明确写「相关条文（语义近邻，未构成辨证）」，保留真实 citation；
- 「定方」段：`本地库未定出对应经方`（不点名任何方）；
- `general_note`：有 key 时填充；无 key 为 null；
- 不新增状态值，避免改动前端 `TurnPhase` 与既有状态机测试。

`status=refused`（intake 轮门禁仍拒）：

- 保持 `sections=[]`、候选 ≤3、不编造 citation；
- `general_note` 若有，渲染在拒答卡内部下方；`RefusalCard` 增加可选的 `GeneralNote` 渲染。

## 8. 日志与可观测性

- `qa_log.refused` 继续表示**最终是否拒答**：`needs_more_info` 记 False；intake 轮拒答记 True。
- `top_score`、`hit_count` 照旧取真实命中；问诊卡轮也记录，便于管理端识别「有候选但没定方」的高频词。
- 不新增列；不改变管理端三个只读端点与 CSV 导出。
- 灰框是否生成不落库（属于回答内容的一部分，已随 `ChatMessage.content` 持久化）。

## 9. 前端改动清单

| 文件 | 改动 |
|---|---|
| `lib/types.ts` | `Answer.formula_resolved?: boolean \| null` |
| `lib/sse.ts` | `streamChat` 增加 `intake` 参数并写入请求体 |
| `components/chat/useChatTurn.ts` | `run` 透传 `intake` |
| `components/chat/ChatPanel.tsx` | 问诊提交 `sendQuestion(summary, true)`；跳过路径按 §4.3 渲染；拒答卡的显式问诊入口状态 |
| `lib/chatReducer.ts` | `Turn.displayQuestion`（默认同 `question`）；`Turn.intakeOpen`；新增 `open_intake` action（拒答卡入口） |
| `components/chat/AnswerBody.tsx` | `formula_resolved === false` 时顶部横幅「本地库未定出对应经方」 |
| `components/chat/RefusalCard.tsx` | 标题改用 `displayQuestion`；A/F 且 `followup` 非空时显示「补充问诊再查」；渲染可选 `general_note` |
| `components/intake/IntakeCard.tsx` | 不改结构；提交回调已满足 |

## 10. 测试策略

### 后端（默认不联网）

新增/修改：

- `tests/db/test_formula_flag.py`：A 无定方 → False；A 有定方 → True；B/C/D/E → None；F 只有「组成」→ True。
- `tests/db/test_chat_intake.py`：
  - 「常年喝牛奶 小腿肿痛」类命中有候选但无定方 → `needs_more_info`，`sections` 保留、`prose==""`；
  - `intake=true` 提交 → 不再 `needs_more_info`；用 monkeypatch 捕获 `retriever.search` 的 query，断言包含原始主诉；
  - 冷拒答保持 `refused`、无灰框；
  - intake 轮拒答 → `refused` + 灰框（注入 Fake note）；
  - 无 key（Fake）→ `general_note is None`，且 `httpx.post` 未被调用。
- `tests/db/test_chat_api.py`：补 `intake` 字段的请求契约；现有「乳腺癌靶向药」拒答用例**不放宽**。
- 现有 `test_rag_acceptance.py` 的 answered 断言逐条复核；若某条因新规则变为问诊，必须写明原因并改断言为「问诊 + 跳过后的诚实呈现」，不得删除。

### 前端（Vitest）

- 提交问诊时 `streamChat` 第 5 参数为 `true`，问题正文仍以 `主诉补充（问诊卡）：` 开头；
- 摘要轮的拒答卡标题使用原始主诉而不是摘要全文；
- `formula_resolved=false` 渲染横幅；
- 跳过问诊时渲染保留的 sections 与提示，而非空白；
- 拒答卡「补充问诊再查」展开表单并可提交；
- 旧数据缺字段不渲染横幅。

### 验收（真机）

1. 用 `zhongyi_e2e` + BGE 索引重启 8001；
2. 在 `http://localhost:3000/chat/30` 场景输入「常年喝牛奶 小腿肿痛」→ 出现问诊卡，页面不出现「辨证：问21…」；
3. 勾选二便/寒热/睡眠等并提交 → 返回最终答案：有方则正常；无方则「相关条文（语义近邻）」+「本地库未定出对应经方」；
4. 注入 `LLM_API_KEY` 后重复步骤 3 → 灰框出现且标注「非本库内容」；撤掉 key → 灰框消失、回答仍完整；
5. 全量后端套件 + 前端单测绿；集成语义用例的既有红项（杏核仁/麻黄）保持原样记录，不借本次改动放宽。

## 11. 验收标准

- [x] A/F「门禁通过但无定方」不再返回 `answered`，也不展示未标注的「辨证」；（M6 无 key 真机 curl：`常年喝牛奶 小腿肿痛` → `needs_more_info` + `formula_resolved=false` + 保留 sections 标题为「相关条文（语义近邻，未构成辨证）」；前端不展示未标注辨证由 `tests/unit/no-formula.test.tsx` 覆盖；Round 3 起 e2e `chat.spec.ts` 拒答卡用例尾部（点候选 chip 轮）也按 §4.1 断言 `intake-card` 可见 + `answer-body` 计数 0 + 后端载荷 `status/followup/formula_resolved` 并真跑通过。详见 §14）
- [x] 问诊提交使用原始主诉 + 摘要重查，且该轮不二次追问；（M6 无 key 真机 curl：intake 轮 `headline=常年喝牛奶 小腿肿痛`、`followup=0`、`status=answered`；历史落库为摘要原文，拼接检索句不落库。详见 §14）
- [x] 冷拒答行为与 FR-3 完全不变；（M6 无 key 真机 curl：`乳腺癌靶向药有哪些` → `refused` + `sections=[]` + 候选 3 + `general_note=null`；`test_chat_api.py` 该用例未放宽。详见 §14）
- [x] 模型只出现在检索句润色与 `general_note`，不进入 `sections/citations/定方`；（无 key 轮已证 `sections/citations/定方` 全为本地库内容、`general_note=null`；模型出现在这两处的正向接线由 Task 4 单测覆盖，有 key 真机轮未执行）
- [x] 无 key 时零网络请求、零灰框，链路可解释；（终审修复波补齐本节点名的网络层实测：`tests/db/test_chat_intake.py::test_no_key_chain_never_calls_httpx_post` 把 `app.rag.llm.httpx.post` 换成 AssertionError 陷阱，跑 intake answered 与 intake refused 两轮全链路（FakeLlm，classify/检索/构建/rewrite_query/compose/general_note 触发点全过），全绿即证 `httpx.post` 零调用且两轮 `general_note is None`。此前该勾仅有环境推断（无 key、两轮 None）支撑，见 §14.6 第 2 条）
- [x] 默认 hashing 测试套件全绿；未删除或放宽任何既有断言；（`pytest -q` → 416 passed / 1 deselected / 1 xfailed；后端 pytest 断言一字未动；e2e 有一处既有断言（`chat.spec.ts` 拒答卡用例尾部）按 §4.1 规格变更被替换，替换为净增强——保留原两条，新增 `intake-card` 可见、`answer-body` 计数 0、回读 `/api/chat/{id}` 断言 `status/followup.length/formula_resolved`，理由见 §14.3）
- [x] `/chat/30` 场景按 §10 验收通过，并留下截图或日志。（Round 2 真跑（2026-11-30）：`http://localhost:3000/chat` 输入「常年喝牛奶 小腿肿痛」→ 问诊卡（`intake-card`）→ 选「大便=异常」填「便溏」+「冷=异常」→ 点「提交主诉补充」→ 最终轮上屏横幅逐字 `本地库未定出对应经方`（`no-formula-note`）与段标题 `相关条文（语义近邻，未构成辨证）`，提交后问诊卡收起、无 key 无灰框；截图 `/tmp/zhongyi-m6-intake.png`，会话 50。§10 第 4 步「注入 key 灰框出现」仍未执行，见 §14.4。过程与逐条观察见 §14.3）

## 12. 文档回写（实现完成后）

- `docs/需求文档-RAG系统.md`：
  - FR-5 / §6.3：补充「A/F 门禁通过但无定方 → 自动问诊」「拒答卡显式入口」「intake 轮不二次追问」；
  - D1 说明：灰框允许出现在 intake 轮的 answered 与 refused 两种结果下，仍不进正文。
- `PIPELINE.md` §6：若 A–F 标准答案格式受影响，补一条无定方的呈现样例。
- 本 spec 的「待评审」改为「已实施」，附实测记录。

## 13. 风险与遗留

- **模型越界**：prompt 不能保证不点名实体；灰框非本库标注与不挂角标是当前唯一机制。
- **提示词与检索质量耦合**：`rewrite_query` 可能改坏检索；已有失败回退，但仍需在管理端日志观察 intake 轮的 top_score 分布。
- **F 类丢弃辨证定方**：见 §5.4，本轮不修，单独登记。
- **历史会话**：旧 `needs_more_info` 消息刷新后仍会重新展示问诊卡（既有行为），本轮不引入持久化的「已提交」标记。
- **字面通道被饿死**：`merge_hits` 的既有缺陷不在本次范围。

## 14. 实测记录（M6 · Task 7）

环境：后端 `http://localhost:8001`（M6 代码 + `EMBED_BACKEND=bge-m3` + `DATABASE_URL=…/zhongyi_e2e`，`/healthz` 返回 `{"ok":true}`）；**当前无 `LLM_API_KEY`**，故只跑无 key 轮。§14.1–§14.2 的 curl 直连 8001、不经前端；§14.3 为 Round 2 补跑的前端浏览器验收（前端 `next dev --port 3000` + `BACKEND_ORIGIN=http://127.0.0.1:8001`，浏览器一律走 `http://localhost:3000`）。

### 14.1 全量回归

- 后端 `pytest -q`：**416 passed, 1 deselected, 1 xfailed**（355.62s）——与既有口径一致，未删除/放宽任何断言。
- 前端 `npx vitest run`：**155 passed / 14 files**；`npx tsc --noEmit`：**EXIT=0**。

### 14.2 无 key 真机 curl

**轮 1 · 泛泛主诉 → 自动问诊**（`POST /api/chat {"question":"常年喝牛奶 小腿肿痛"}`，`session_id=34`）：
```
status=needs_more_info  intent=A  formula_resolved=false  prose=""  general_note=null
headline=信息还不够，先按十问补充：
followup=3  sections=2（标题：['相关条文（语义近邻，未构成辨证）', '定方']）  candidates=0  top_score=0.5855
```
符合预期 `needs_more_info False 3 None`。

**轮 2 · 摘要重查（`intake=true`，同 session 34）**（`{"question":"主诉补充（问诊卡）：\n基准：大便=异常（便溏）\n十问：冷=异常（手足冷）","session_id":34,"intake":true}`）：
```
status=answered  intent=A  formula_resolved=false  general_note=null  followup=0  top_score=0.6322
headline=常年喝牛奶 小腿肿痛      ← 上屏回到原始主诉（§5.1/§5.2）
sections[0].title=相关条文（语义近邻，未构成辨证）
sections[1] 定方 → lines=['本地库未定出对应经方']
```
符合预期 `answered False None` 且 `sections[0].title` 正确。历史 `GET /api/chat/34` 复核：落库的用户消息为**摘要原文**，服务端拼接的检索句（原始主诉\n摘要）未落库；assistant 载荷 `headline` 为原始主诉。

**冷拒答（FR-3 不变 + D1 无灰框）**（`{"question":"乳腺癌靶向药有哪些"}`）：
```
status=refused  intent=A  formula_resolved=null  general_note=null  prose=""  sections=[]  candidates=3  followup=3
```
`sections=[]`、候选 ≤3、无灰框——FR-3 语义完全不变；`followup` 仅为拒答卡「补充问诊再查」显式入口填充，不自动展开（§4.2）。

### 14.3 e2e 与浏览器 UI（Round 2 真跑 + Round 3 期望对齐与运维坑补记，2026-11-30）

**运维坑一（Round 1 根因，已由环境修复）**：上一轮 e2e/UI 全部阻塞的根因是前端 dev 启动时漏设 `BACKEND_ORIGIN`，Next 的 `/api/*` 代理回落到默认 `http://localhost:8000`（本机一个无关长期应用占用的端口），`/api/chat`、`/sessions` 全 500。本轮控制器已以 `BACKEND_ORIGIN=http://127.0.0.1:8001` 重启前端，代理实测通畅。**这一条可复发，跑 e2e 前必须先确认前端代理指向 8001。**

**运维坑二（本轮新发现，已修配置）**：重启后的进程是 `next dev --port 3000`（绑定 `*:3000`，无 `--hostname`）。Next 16.4.3 dev 对 Host 为 `127.0.0.1` 的请求拦 dev 资源：HTML 能出，但 `/_next/*` 分块 404、HMR WebSocket 握手被拒 → React 永不 hydrate → 页面能渲染却完全不交互。`playwright.config.ts` 的 `FRONTEND_ORIGIN` 原值 `http://127.0.0.1:3000` 因此首条用例必红（问题文本停在 composer 里发不出去）。本轮将其改为 `http://localhost:3000`（一行寻址配置，**未触碰任何断言**），与验收约束「浏览器一律走 localhost:3000」对齐。Round 3 复核：`FRONTEND_ORIGIN` 是普通导出常量、从不读环境变量（改前改后都不存在环境变量分支），默认值确为 `http://localhost:3000` 而非 `127.0.0.1`；与改前唯一差异就是这次刻意的 host 替换，`baseURL`/webServer 探活均随它，保持现状即最小形态。`next.config.ts` 与 `lib/api.ts` 的 `BACKEND_ORIGIN ?? "http://localhost:8000"` 兜底未动。对照证据：同一 Playwright 脚本 `127.0.0.1:3000` 下 `intent-badge/answer-body` 全为 0、`localhost:3000` 下全部出现。注意：配置里 webServer 的 `--hostname 127.0.0.1` 启动路径本轮无法在不杀现有进程的前提下复验，CI 全新起服场景留待下次。

**e2e 结果（Round 3 终态，2026-11-30）**：`PW_BROWSER_CHANNEL=chrome npx playwright test e2e/chat.spec.ts` → 套件内 **1–6 全绿（含改后 5，21.3s 跑到第 7 条）**；第 7 条「会话：URL 落定、回放与删除」红在**与 M6 无关的侧栏 50 条上限**（见下文运维坑四）；6–8 单独补跑全绿（问诊卡 368ms / 会话 URL 945ms / 新会话 817ms）。
- ✓ 状态机、进度、角标与抽屉 / 方剂卡与详情页剂量一致 / 剂量诚实 / 医案回答与抽屉原文 / 问诊卡：键盘选择并提交。
- ✓ `chat.spec.ts:134 拒答卡：无自由发挥、兜底按钮置灰、候选 chips 对齐后端`——**Round 2 报的 :167 失败已按裁决在 Round 3 收口**：那条「点候选 chip 后新轮进入 answered 正文」是 M4 时代的实测断言，M6 §4.1 规定「门禁通过但定不出结构化经方」→ `status=needs_more_info` + 问诊卡、不再直接给 answered 正文（§11 第 1 条），旧期望因**规格变更**作废（不是放宽：Round 3 把断言改为净增强——`intake-card` 可见、`answer-body` 计数为 0，并从会话 URL 回读 `/api/chat/{id}` 把契约钉在后端载荷上：最后一条 assistant `content.status=="needs_more_info"`、`followup.length==3`、`formula_resolved==false`）。改后套件内 664ms、单跑 757ms 全绿。
- ✘→（环境阻塞）`chat.spec.ts:212 会话：URL 落定、回放与删除`：断言 `toHaveCount(before-1)` 在 `zhongyi_e2e` 会话总数越过侧栏 `getSessions(50)` 显示上限后必红（删一条后第 51 条顶上，计数恒为 50）。用例逻辑本身无问题——**单跑（48 条存量）945ms 绿**。属第 4 个运维坑，处置见下。

**运维坑四（Round 3 新发现·会话累积）**：每轮完整 e2e 会净增约 7–9 个会话且从不清理；`zhongyi_e2e` 存量到 48 时，套件跑到第 7 条时列表行数 ≥ 51，侧栏封顶 50 → `before-1` 断言数学上不可满足。Round 2 之所以没暴露，是因为套件在第 5 条就中止、第 7 条只是单跑。处置：Round 3 已删除本轮各次运行自建的会话（ids 51–57、59、61–63、64–70、72–73），库回到 48 条历史存量；**需运维清理 ≥7 条历史会话（或给用例加自带清理）后整套才能稳定 8/8**。会话清理属数据操作，未获点名授权前不代删。

**运维坑五（Round 3 新发现·后端 PG 连接泄漏，已就地恢复）**：`app/db/session.py::get_session` 每请求 `create_engine` 且不 dispose，长跑 8001 后 100 条 idle 连接把 PG `max_connections` 占满——症状是 `/healthz` 仍 200 而所有 DB 路由 500、`psql` 报 `too many clients`（本轮 11:36 起 e2e 首条即红即此因）。处置：SIGTERM 全部 100 条 **idle** 的 `postgres: linziwang zhongyi_e2e` 后端进程（只杀 8001 进程持有的泄漏 DB 连接，未动 postmaster、未重启/kill 8001/3000），后端立即恢复。**根因在后端代码，建议单列工单**（共享 engine/连接池，或至少 dispose）。

**UI 真机验收（Playwright + 系统 Chrome，`http://localhost:3000/chat`，全程无 JS/网络错误）**，逐步实际观察：
1. 输入「常年喝牛奶 小腿肿痛」Enter → 出现 `intake-card`（h3=「补充问诊信息」，followup 3 条逐字上屏）；后端该轮 `headline=信息还不够，先按十问补充：` 在载荷里，但 UI 的 needs_more_info 轮只渲染问诊卡+followup，该固定文案**未单独上屏**（如实记录，非本轮改动引入）。Round 3 判断：§4.1 原文把 `headline` 列在「包装后的 `needs_more_info` **载荷**」字段清单里（连同 followup/sections/prose），属 API 契约而非渲染要求；§10 验收 2 也只要求「出现问诊卡，页面不出现『辨证：问21…』」。载荷契约已由 e2e 回读与 §14.2 curl 钉死，**不上屏不构成规格缺口**；是否补渲染属 Task 5/6 已收口的前端口径，记为可选优化项，不动组件。
2. 七条基准 tab 选「大便=异常」（`aria-checked=true`）并在补充说明填「便溏」；十问 tab 选「冷=异常」。
3. 点「提交主诉补充」→ URL 落定 `/chat/50`；摘要轮用户消息上屏为「常年喝牛奶 小腿肿痛（已补充问诊）」（Task 5 displayQuestion 口径），落库的是摘要原文 `主诉补充（问诊卡）：\n基准：大便=异常（便溏）\n十问：冷=异常`（`GET /api/chat/50` 复核）。
4. 最终轮断言上屏：横幅 `no-formula-note` 文本逐字=`本地库未定出对应经方` ✓；段标题 `相关条文（语义近邻，未构成辨证）` ✓；无 key → 无灰框（「通用框架说明（非本库内容）：」不存在）✓；提交后 `intake-card` 数量=0 ✓。
5. 截图：`/tmp/zhongyi-m6-intake.png`（全页，含问诊轮与最终轮）；过程图 `/tmp/zhongyi-m6-intake-step2.png`、`-step4.png`。上一轮的阻塞现状图 `/tmp/zhongyi-m6-intake-BLOCKED.png` 已删除。

### 14.4 有 key 轮（未执行）

**未执行 · 需要 `LLM_API_KEY`**。Task 4 的单测已覆盖 `rewrite_query` / `general_note` 的接线与失败回退（`general_note` 超时 30s、截断 200 字、空即 None、Fake 恒 None），但真机「注入 key → 灰框出现且标注非本库内容」未在本环境跑过，§11 相应项按此口径标注。注入后需执行的确切命令（另起 8001，先停旧 8001 进程，**绝不碰 8000**）：
```
cd backend
export DATABASE_URL='postgresql+psycopg://linziwang@localhost:5432/zhongyi_e2e'
export EMBED_BACKEND=bge-m3 ZY_ALLOW_INTEGRATION=1 HF_ENDPOINT=https://hf-mirror.com
export LLM_API_KEY=… LLM_BASE_URL=… LLM_MODEL=…
.venv/bin/uvicorn --factory app.main:create_app --host 127.0.0.1 --port 8001
# 然后重复 §14.2 的轮 1 / 轮 2 两条 curl，断言轮 2 的 general_note 非空、
# 以通用框架说明为主、不含方/药/穴名与克数；把结论逐字记回本节。
```

### 14.5 遗留（保持原样，不借本次改动放宽）

- 断线后手动重试的摘要轮，后端 `_last_user_text` 读到上一条摘要本身，检索句退化为「摘要\n摘要」——不再二次追问，但丢失原始主诉（账本 Task 5 minor，已单列工单）。**（终审修复波已收口：`_last_user_text` 跳过摘要行继续往前找，见 §14.6 第 3 条。）**
- skip/提交后拒答卡上的「补充问诊再查」按钮仍可点但无可见效果（账本 Task 6 minor）。**（终审修复波已收口：入口同门撤下，见 §14.6 第 1 条。）**
- F 类组合问句 `build_composite` 丢弃辨证链定出的方（§5.4）。
- `merge_hits` 通道优先级截断导致字面命中被饿死。
- 语义验收 `test_semantic_acceptance_with_bge_m3` 的 `杏核仁`（第 15）、`麻黄`（第 19）两条期望仍红；短症状 `眩晕` top1 0.526 仍低于 0.55 被拒。
- `general_note` 的反幻觉只有 prompt 约束，无机制性校验（§6.3 残余风险）。
- **（Round 3 新增）`app/db/session.py::get_session` 每请求新建 `create_engine` 且不 dispose**：长跑后 100 条 idle PG 连接占满 `max_connections`，8001 所有 DB 路由 500（§14.3 运维坑五）。本轮靠 SIGTERM 泄漏的 idle 后端进程就地恢复，代码修复另列工单。
- **（Round 3 新增）e2e 会话累积撞侧栏 50 条显示上限**：`chat.spec.ts` 会话删除用例的 `before-1` 断言在存量 >42 时套件内必红（§14.3 运维坑四）。需运维清理历史 e2e 会话，或给用例加自带清理（改断言属后续任务，本轮未动）。

### 14.6 终审修复波（M6 终审后唯一一次修复派发，4 条 Important 打包）

终审结论 Ready to merge: With fixes，无 Critical。四条 Important 的落地（提交与 RED/GREEN 证据见 `.superpowers/sdd/2026-11-10-missing-formula-intake/task-final-fix-report.md`）：

1. **skip/提交后拒答卡「补充问诊再查」死按钮（Important 1）** — 裁决为**隐藏**而非禁用：`ChatPanel.tsx` 拒答分支的 `onOpenIntake` 加与问诊卡渲染同一条门 `!turn.intakeSkipped && !turn.intakeSubmitted`，命中时传 `undefined`，`RefusalCard` 既有双守卫不再渲染入口。隐藏与 §4.2「不点击不产生额外请求」一致；禁用会留一个必死的按钮。测试：`chat.test.tsx` 在既有用例「collapses back to a single refusal card...」「collapses the refusal-card intake once...」内各加一条 skip/提交后 `intake-entry` 不在文档的断言（净增强，旧断言未动）。
2. **spec §10 点名的「`httpx.post` 未被调用」测试补齐（Important 2）** — `tests/db/test_chat_intake.py::test_no_key_chain_never_calls_httpx_post`：monkeypatch `app.rag.llm.httpx.post` 为 `raise AssertionError`，跑 intake answered + intake refused 两轮全链路（FakeLlm），全绿即证明零调用。§11 第 5 项的勾改为由该用例支撑（见上方改写后的括注）。
3. **断线重试「摘要\n摘要」退化（Important 3，裁决取 (b) 一行修）** — `service.py::_last_user_text` 从「取最后一条 user」改为「从最新往回筛，跳过以 `INTAKE_SUMMARY_PREFIX` 开头的行并继续往前找；全为摘要轮才返回 None（退化为摘要本身，§5.2 兜底）」。理由：M6 产品意图是「重查必须带上原始主诉」，(a) 只钉现状不解决问题。同根因的前端双后缀一并修：refused 分支 `display` 从 `${turn.displayQuestion}（已补充问诊）` 改为 `${turn.question}（已补充问诊）`——与 needs_more_info 分支同口径基于本轮原始问题，拿不到原始主诉的路径宁可显示摘要也不叠第二层后缀。测试：`test_last_user_text_skips_stored_summary_lines`（headline/检索句双断）、`test_prior_falls_back_to_none_when_only_summaries_stored`（None 兜底）、`chat.test.tsx` 新用例「does not stack a second 「（已补充问诊）」 suffix...」（refused 轮二次进入并提交后上屏无双后缀）。
   **二次入口不禁止——判断记录**：spec §2 非目标禁的是「自动」多轮递进追问；用户在仍拒答的 intake 轮**主动**点「补充问诊再查」再补一轮问诊是允许路径（每轮入口只在该轮未 skip/未提交时出现，不点击零请求），本轮不收口、不新增限制。
4. **`INTAKE_SUMMARY_PREFIX` 单一出处（Important 4）** — 前端 `lib/intake.ts` 导出 `INTAKE_SUMMARY_PREFIX = "主诉补充（问诊卡）："`，`formatIntakeSummary` 的模板与 `history.ts` 的反推都引用它（三处字面量收敛为两处：前端导出 + 后端 `service.INTAKE_SUMMARY_PREFIX`，跨语言无法共享由两侧各一条断言钉：`lib.test.ts` 断常量逐字 = spec 固定文案且 `formatIntakeSummary` 输出 `startsWith` 该常量、`historyToTurns` 反推共用同一出处；`test_last_user_text_skips_stored_summary_lines` 断后端常量逐字并直接用它构造摘要）。改前缀不再可能只生效一侧。
5. **顺手项** — `backend/tests/db/test_formula_flag.py:5` 未使用的 `DISCLAIMER` 导入已删（纯卫生项，不动断言）。
6. **全量回归** — 后端 `pytest -q` 416 → 419 passed（+3 新用例），`1 deselected / 1 xfailed` 不变；前端 `vitest run` 155 → 158 passed（+3 新用例），`tsc --noEmit` EXIT=0；既有断言零放宽零删除（本轮测试改动全部为净增强）。本轮按派发约束未跑 Playwright。
