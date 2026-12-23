import { expect, test, type Page } from "@playwright/test";

test.describe.configure({ mode: "serial" });

// E2-③ 资质确认：既有用例默认视为用户已确认；专项门禁用例自行移除后再验证。
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    try { window.localStorage.setItem("zhongyi_risk_ack_v1", "1"); } catch { /* ignore */ }
  });
});

async function ask(page: Page, question: string) {
  await page.goto("/chat");
  // 提交走 Composer 的 Enter 分支（非 Shift 且非输入法组合态即提交，见
  // components/chat/Composer.tsx），不用鼠标；`send` 按钮本身仍由 e2e/a11y.spec.ts
  // 的 `getByTestId("send").click()` 覆盖（两处用例各一次）。
  const composer = page.getByTestId("composer");
  await composer.fill(question);
  await composer.press("Enter");
}

test("状态机、进度、角标与抽屉", async ({ page }) => {
  await ask(page, "咳嗽气喘痰白不能平躺");
  await expect(page.getByTestId("intent-badge")).toContainText("A 辨证");
  await expect(page.getByTestId("progress")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("answer-body")).toBeVisible();
  await expect(page.getByTestId("answer-body")).toContainText("射干麻黄汤");
  await expect(page.getByTestId("answer-body")).toContainText("本回答基于本地蒸馏语料整理");
  // E2-③：A 辨证/定方/克数链路必须带风险人群提示。
  await expect(page.getByTestId("risk-notice")).toContainText("风险人群提示");

  const firstSup = page.getByTestId("citation-sup").first();
  const citationTitle = ((await firstSup.getAttribute("aria-label")) ?? "").replace("查看出处 ", "");
  expect(citationTitle).not.toBe("");
  await firstSup.hover();
  await expect(page.getByRole("tooltip")).toContainText(citationTitle);
  // Radix 的可悬停 tooltip 在 trigger 的 pointerleave 上先建「 grace area」，
  // 关闭要靠其后的一次 document pointermove（监听器是 React commit 之后才挂上的）。
  // 真实的鼠标移动总是一连串事件，Playwright 的单次 move 只有一帧，所以要补第二次移动，
  // 断言的仍是产品行为：指针移开后摘要卡必须消失。
  await page.mouse.move(0, 0);
  await page.mouse.move(1, 1);
  await expect(page.getByRole("tooltip")).toHaveCount(0);

  await firstSup.click();
  const drawer = page.getByTestId("evidence-drawer");
  await expect(drawer).toBeVisible();
  // 问11 的 case citation 带出原文；[1] 去重后保留的是首条 case:11（snippet 为空）。
  await expect(drawer).toContainText("服西药多年不愈");
  // 终审 R22 实测：后端 `builders.py` 只给 evidence citation 写 snippet，
  // case/framework citation 的 snippet 为空串/非原文子串。spec §7.4 的契约是
  // 「citation.snippet 是原文子串才高亮，否则不高亮」，因此这里 0 个 mark 才是
  // 规格正确的断言（高亮的命中分支由下一条用例在 evidence 出处上正向验证）。
  await expect(drawer.locator("mark")).toHaveCount(0);
  await expect(drawer.getByRole("link", { name: "在库详情页打开" })).toBeVisible();
  await expect(drawer.getByRole("button", { name: "复制引用" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(drawer).not.toBeVisible();
  await expect(firstSup).toBeFocused();
});

test("方剂卡与详情页剂量一致", async ({ page }) => {
  await ask(page, "桂枝汤");
  const card = page.getByTestId("formula-card");
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(card).toContainText("换算留痕");
  const cardValue = (await card.getByTestId("dose-cell").first().innerText()).trim();

  // §7.4 高亮的命中分支（正向）：evidence 出处的 snippet 就是原文本身 → 必须出现 mark。
  await page.getByRole("button", { name: "查看出处 桂枝汤（太阳病）" }).click();
  const drawer = page.getByTestId("evidence-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer.locator("mark")).toHaveCount(1);
  await expect(drawer.locator("mark")).toContainText("啬啬恶寒");
  await page.keyboard.press("Escape");
  await expect(drawer).not.toBeVisible();

  await card.getByRole("link", { name: "在库详情页打开" }).click();
  await expect(page.getByTestId("formula-detail")).toBeVisible();
  await expect(page.getByTestId("dose-cell").first()).toHaveText(cardValue);

  await page.getByTestId("dose-toggle").click();
  await expect(page.getByTestId("dose-cell")).toHaveCount(0);
  // §6.7 第 3 项的「古制列出留痕」：断到实际存库的古制原量整串
  // （zhongyi_e2e：formula 110 桂枝汤 / 经方组成 / 大枣 = `十二枚(劈)`，括号为半角）。
  await expect(page.getByTestId("formula-detail")).toContainText("十二枚(劈)");
});

test("剂量诚实：非 exact 药味不臆造克数", async ({ page }) => {
  await ask(page, "一物瓜蒂汤");
  const card = page.getByTestId("formula-card");
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(card).toContainText("本方剂量不完全可执行");

  const cells = card.getByTestId("dose-cell");
  const count = await cells.count();
  expect(count).toBeGreaterThan(0);
  for (let index = 0; index < count; index += 1) {
    // 非 exact 药味：克数列只出现 —，且状态中文在相邻括号内
    await expect(cells.nth(index)).toContainText("—");
    await expect(cells.nth(index)).not.toContainText(/\d+g/);
  }

  await card.getByTestId("dose-toggle").click();
  await expect(card.getByTestId("dose-cell")).toHaveCount(0);
  await expect(card).toContainText("二十个");

  await ask(page, "五苓散");
  const mixed = page.getByTestId("formula-card").first();
  await expect(mixed).toBeVisible({ timeout: 30_000 });
  // 混合方的诚实性按「行」呈现：`半两`=exact 有克数，`十八铢`=unknown_unit 只有 —+中文状态。
  const mixedCells = mixed.getByTestId("dose-cell");
  const mixedValues = await mixedCells.allInnerTexts();
  expect(mixedValues.some((value) => /\d+(\.\d+)?g/.test(value))).toBe(true);
  const dashCells = mixedValues.filter((value) => value.includes("—"));
  expect(dashCells.length).toBeGreaterThan(0);
  // 显示 — 的行绝不允许同时出现克数（FR-3：不臆造）。
  for (const value of dashCells) {
    expect(value).not.toMatch(/\d+(\.\d+)?g/);
  }
  await expect(mixedCells.filter({ hasText: "—" }).first()).toContainText("未换算");
  // 表头级的「本方剂量不完全可执行」由详情接口的 formula 级 dose_complete 驱动，
  // 而后端口径是「任一变体全 exact 即完整」（五苓散的 经典配方 克数本全 exact）→ 卡片不挂该提示；
  // 本轮回答的不完整提示来自 Answer（按所展示的古制变体聚合），实测确实出现。
  await expect(page.getByTestId("answer-body")).toContainText("本方剂量不完全可执行");
});

test("医案回答与抽屉原文", async ({ page }) => {
  await ask(page, "问11");
  await expect(page.getByTestId("intent-badge")).toContainText("E 医案");
  await expect(page.getByTestId("case-card")).toBeVisible({ timeout: 30_000 });

  await page.getByRole("button", { name: "查看出处 问11" }).first().click();
  const drawer = page.getByTestId("evidence-drawer");
  await expect(drawer).toContainText("服西药多年不愈");
  // 后端 case citation 的 snippet 为空：按 §7.4「找不到则不高亮」如实呈现
  await expect(drawer.locator("mark")).toHaveCount(0);
  await expect(drawer.getByRole("link", { name: "在库详情页打开" }))
    .toHaveAttribute("href", /\/cases\/\d+/);
});

// 尾部已按 M6 spec §4.1 修正：点候选 chip 后「门禁通过但定不出经方」→ needs_more_info 问诊卡，旧「answered 正文」期望是被规格变更作废的 M4 实测行为，非放宽。
test("拒答卡：无自由发挥、原文兜底抽屉可用、候选 chips 对齐后端", async ({ page, request }) => {
  await ask(page, "乳腺癌靶向药有哪些");
  const refusal = page.getByTestId("refusal-card");
  await expect(refusal).toBeVisible({ timeout: 30_000 });
  await expect(refusal).toContainText("本地库未收录");
  // FR-14：兜底按钮启用，结果只在抽屉里以「原文线索，未经蒸馏校验」展示，不进正文
  const rawBtn = refusal.getByRole("button", { name: "在原文 text/ 搜一下" });
  await expect(rawBtn).toBeEnabled();
  await rawBtn.click();
  const drawer = page.getByTestId("raw-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByTestId("raw-note")).toHaveText("原文线索，未经蒸馏校验");
  await expect(drawer).toContainText(/共命中 \d+ 行/);
  await expect(page.getByTestId("answer-body")).toHaveCount(0);
  await drawer.getByRole("button", { name: "关闭原文抽屉" }).click();
  await expect(drawer).toBeHidden();
  await expect(page.getByTestId("answer-body")).toHaveCount(0);

  // §6.7 第 2 项的「候选 chips」：数量与标题都必须等于这一轮后端下发的 answer.candidates，
  // 所以从已落定的会话 URL 回读历史，而不是在测试里写死名字。
  await expect(page).toHaveURL(/\/chat\/[A-Za-z0-9_-]{16,64}$/, { timeout: 30_000 });
  const sessionId = /\/chat\/([A-Za-z0-9_-]{16,64})$/.exec(page.url())?.[1] ?? "";
  expect(sessionId, "拒答轮也要落定会话语句 URL").toMatch(/^[A-Za-z0-9_-]{16,64}$/);
  const history = await (await request.get(`/api/chat/${sessionId}`)).json();
  const assistant = [...history.messages].reverse()
    .find((item: { role: string }) => item.role === "assistant");
  const candidates = assistant?.content?.candidates ?? [];
  expect(candidates.length, "e2e 库这一轮应有候选命中").toBeGreaterThan(0);

  // M6 Task 6：候选 chips 改挂显式 data-testid。旧的「启用状态按钮 = 候选 chips」赌注在
  // 拒答卡新增「补充问诊再查」入口（同样是启用态按钮）后会破；testid 选择器下数量与
  // 标题仍逐项等于后端下发的 answer.candidates，断言强度不降。
  const chips = refusal.getByTestId("candidate-chip");
  await expect(chips).toHaveCount(candidates.length);
  const chipTitles = (await chips.allInnerTexts()).map((title) => title.trim());
  expect(chipTitles).toEqual(candidates.map((item: { title: string }) => item.title));

  // 点击候选 chip 会以该标题发起新一轮：多出一条用户消息，内容等于被点的标题。
  // M6 spec §4.1（行为变更，spec §11 第 1 条）：首个候选（实测 `问21（妇科/疑难类）`）
  // 「门禁通过但定不出结构化经方」→ 该轮 status=needs_more_info + 问诊卡，
  // 不再像 M4 那样直接进 answered 正文——旧断言因规格变更作废，此处按新规格改断言。
  const firstTitle = chipTitles[0];
  const userTurns = await page.getByTestId("message-user").count();
  await chips.first().click();
  await expect(page.getByTestId("message-user")).toHaveCount(userTurns + 1);
  await expect(page.getByTestId("message-user").last()).toContainText(firstTitle);
  // §4.1：无定方轮上屏的是问诊卡，正文一律不渲染（不把隐藏的 sections 当回答端出来）。
  await expect(page.getByTestId("intake-card")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("answer-body")).toHaveCount(0);

  // 契约钉在后端载荷上，不只赌界面：从已落定的会话 URL 回读历史。
  // stream_events 先 commit 再吐 done（service.py「先提交：客户端中断时该轮仍可在历史中回放」），
  // 故问诊卡可见时新一轮 assistant 消息必已落库，无需轮询。
  const historyAfter = await (await request.get(`/api/chat/${sessionId}`)).json();
  const latestAssistant = [...historyAfter.messages].reverse()
    .find((item: { role: string }) => item.role === "assistant");
  expect(latestAssistant, "chip 新一轮的 assistant 消息要落库").toBeTruthy();
  expect(latestAssistant?.content?.status,
    "§4.1：门禁通过但定不出经方 → needs_more_info，不是 answered").toBe("needs_more_info");
  expect(latestAssistant?.content?.followup,
    "§4.1：followup 为三条问诊问题").toHaveLength(3);
  expect(latestAssistant?.content?.formula_resolved,
    "§4.1：该轮必须如实标记未定出结构化经方").toBe(false);
});

test("问诊卡：键盘选择并提交", async ({ page }) => {
  await ask(page, "不舒服");
  const intake = page.getByTestId("intake-card");
  await expect(intake).toBeVisible({ timeout: 30_000 });

  const sleep = intake.getByRole("radiogroup", { name: "睡眠" });
  const normal = sleep.getByRole("radio", { name: "正常" });
  await normal.focus();
  await page.keyboard.press("Space");
  await expect(normal).toHaveAttribute("aria-checked", "true");

  // 提交同样只用键盘：焦点移到 type=submit 的「提交主诉补充」后按 Enter（浏览器原生
  // 触发表单 submit）。这里刻意不用 Tab + Enter——Tab 会落到同组的下一个 radio，
  // 反而把刚选好的三态改掉。
  const submit = intake.getByRole("button", { name: "提交主诉补充" });
  await submit.focus();
  await page.keyboard.press("Enter");
  // M6 Task 5：摘要照样发给服务端，但上屏口径改为「原始主诉（已补充问诊）」，
  // 不再整段展示摘要（displayQuestion）。校验的是展示行为本身，没有放宽。
  await expect(page.getByTestId("message-user").last())
    .toContainText("不舒服（已补充问诊）");
});

test("会话：URL 落定、回放与删除", async ({ page }) => {
  await ask(page, "桂枝汤");
  await expect(page).toHaveURL(/\/chat\/[A-Za-z0-9_-]{16,64}$/, { timeout: 30_000 });
  await expect(page.getByTestId("answer-body")).toBeVisible();

  // 侧栏列表是在 done 之后异步刷新的：用 first() 会按列表顺序赌一把（长跑过的
  // dev server 上稳定翻车）。这里改为死等「被标记为当前会话的那一行」，并要求它恰好一条。
  const current = page.locator('[data-testid="session-item"]', {
    has: page.locator('a[aria-current="page"]'),
  });
  await expect(current).toHaveCount(1, { timeout: 30_000 });

  await current.getByRole("link").click();
  await expect(page.getByTestId("answer-body")).toContainText("桂枝");

  const before = await page.getByTestId("session-item").count();
  await current.getByRole("button", { name: /删除会话/ }).click();
  await page.getByRole("button", { name: "确认" }).click();
  await expect(page).toHaveURL(/\/chat$/);
  await expect(page.getByTestId("session-item")).toHaveCount(before - 1);
});

// b60335b 修的是一个真实浏览器缺陷：replaceState 只挪地址栏，Next 的 router.state 仍是 /chat，
// 于是「新会话」是同树导航，转录与侧栏高亮都留在上一轮——jsdom 里导航本身没实现，证不了这件事。
// 已知边界（终审 R14）：URL 由 replaceState 同步，所以 Back 不会回到那个从未挂载过的 phantom /chat
// 入口；本用例刻意不断言 Back/Forward 语义。
test("新会话：真实浏览器里清空转录并重启会话机制", async ({ page }) => {
  await ask(page, "桂枝汤");
  await expect(page).toHaveURL(/\/chat\/[A-Za-z0-9_-]{16,64}$/, { timeout: 30_000 });
  await expect(page.getByTestId("answer-body")).toBeVisible();
  const firstId = /\/chat\/([A-Za-z0-9_-]{16,64})$/.exec(page.url())?.[1];
  expect(firstId, "首问后要落定会话语句 URL").toBeTruthy();

  const currentRow = page.locator('[data-testid="session-item"] a[aria-current="page"]');
  await expect(currentRow).toHaveCount(1);

  await page.getByRole("link", { name: "新会话" }).click();

  await expect(page.getByTestId("chat-transcript").getByTestId("message-user")).toHaveCount(0);
  await expect(page.getByTestId("answer-body")).toHaveCount(0);
  await expect(page).toHaveURL(/\/chat$/);
  await expect(currentRow).toHaveCount(0);

  // 复位没有打断会话机制：从干净状态再问一次，新的一轮落到另一个会话 id 上。
  await ask(page, "问11");
  await expect(page).toHaveURL(/\/chat\/[A-Za-z0-9_-]{16,64}$/, { timeout: 30_000 });
  await expect(page.getByTestId("answer-body")).toBeVisible();
  const secondId = /\/chat\/([A-Za-z0-9_-]{16,64})$/.exec(page.url())?.[1];
  expect(secondId).toBeTruthy();
  expect(secondId).not.toBe(firstId);
  await expect(page.getByTestId("chat-transcript").getByTestId("message-user")).toHaveCount(1);
});

test("反馈：点踩+原因落库，刷新回显已选，管理端可按点踩筛选", async ({ page }) => {
  await ask(page, "桂枝汤");
  await expect(page).toHaveURL(/\/chat\/[A-Za-z0-9_-]{16,64}$/, { timeout: 30_000 });
  await expect(page.getByTestId("answer-body")).toBeVisible();
  const sid = /\/chat\/([A-Za-z0-9_-]{16,64})$/.exec(page.url())?.[1];

  await expect(page.getByTestId("feedback-buttons")).toHaveCount(1);
  await page.getByTestId("feedback-down").click();
  const reason = page.getByTestId("feedback-reason");
  await expect(reason).toBeVisible();
  await reason.fill("剂量不对");
  await page.getByTestId("feedback-reason-submit").click();
  await expect(page.getByTestId("feedback-saved")).toBeVisible();

  // 落库形状：vote=down、reason 原文、query 快照取该回答之前的用户消息
  const res = await page.request.get(`/api/chat/${sid}`);
  const body = await res.json();
  const assistant = body.messages.find((m: { role: string }) => m.role === "assistant");
  expect(assistant.feedback).toEqual({ vote: "down", reason: "剂量不对" });

  // 整页刷新从历史回放：按钮仍是已选态（不重复请求）
  await page.reload();
  await expect(page.getByTestId("answer-body")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("feedback-down")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("feedback-up")).toHaveAttribute("aria-pressed", "false");

  // 改判为 👍：同一消息 upsert 覆盖，原因清空
  await page.getByTestId("feedback-up").click();
  await expect(page.getByTestId("feedback-saved")).toBeVisible();
  const res2 = await page.request.get(`/api/chat/${sid}`);
  const assistant2 = (await res2.json()).messages.find(
    (m: { role: string }) => m.role === "assistant");
  expect(assistant2.feedback).toEqual({ vote: "up", reason: null });
});


test("E2-③ 首次提问前必须完成资质与风险确认，确认后持久化", async ({ page }) => {
  await page.addInitScript(() => {
    try { window.localStorage.removeItem("zhongyi_risk_ack_v1"); } catch { /* ignore */ }
  });
  await page.goto("/chat");
  await expect(page.getByTestId("risk-ack")).toBeVisible();
  await page.getByTestId("composer").fill("桂枝汤");
  await page.getByTestId("send").click();
  await expect(page.getByTestId("risk-ack").getByRole("alert")).toContainText("请先勾选确认");
  await expect(page.getByTestId("message-user")).toHaveCount(0);
  await expect(page.getByTestId("composer")).toHaveValue("桂枝汤");

  await page.getByTestId("risk-ack-checkbox").check();
  await page.getByTestId("risk-ack-submit").click();
  await expect(page.getByTestId("risk-ack")).toHaveCount(0);
  expect(await page.evaluate(() => window.localStorage.getItem("zhongyi_risk_ack_v1"))).toBe("1");
  await page.getByTestId("send").click();
  await expect(page.getByTestId("answer-body")).toBeVisible({ timeout: 30_000 });
});
