# 无定方引导问诊与灰框兜底 — 设计说明

- 日期：2026-11-10
- 状态：待评审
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

- [ ] A/F「门禁通过但无定方」不再返回 `answered`，也不展示未标注的「辨证」；
- [ ] 问诊提交使用原始主诉 + 摘要重查，且该轮不二次追问；
- [ ] 冷拒答行为与 FR-3 完全不变；
- [ ] 模型只出现在检索句润色与 `general_note`，不进入 `sections/citations/定方`；
- [ ] 无 key 时零网络请求、零灰框，链路可解释；
- [ ] 默认 hashing 测试套件全绿；未删除或放宽任何既有断言；
- [ ] `/chat/30` 场景按 §10 验收通过，并留下截图或日志。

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
