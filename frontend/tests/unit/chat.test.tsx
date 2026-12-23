import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ChatPanel } from "@/components/chat/ChatPanel";
import { chatReducer, initialChatState, type ChatAction, type ChatState } from "@/lib/chatReducer";
import { streamChat, type SseHandlers } from "@/lib/sse";
import type { Answer } from "@/lib/types";

import { server } from "../msw/server";

// Task 11 起 ChatPanel 会挂载 SessionSidebar，后者使用 useRouter()：jsdom 下不打桩会抛
// “invariant expected app router to be mounted”。仅补模块桩，不动任何断言。
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));

vi.mock("@/lib/sse", () => ({ streamChat: vi.fn() }));
const mockedStream = vi.mocked(streamChat);

const answer: Answer = {
  intent: "B",
  status: "answered",
  headline: "桂枝汤",
  sections: [{ title: "组成", lines: ["桂枝三两"] }],
  citations: [],
  dose_complete: null,
  candidates: [],
  followup: [],
  general_note: null,
  disclaimer: "本回答基于本地蒸馏语料整理，仅供学习与检索参考；诊断与用药请由执业中医师面诊决定。",
  prose: "组成：桂枝三两",
  top_score: 1,
};

const done = { session_id: "tok_session_000007", message_id: 9, answer };

function apply(state: ChatState, ...actions: ChatAction[]): ChatState {
  return actions.reduce(chatReducer, state);
}

describe("chatReducer", () => {
  it("walks sending → intent → retrieving → streaming → done", () => {
    const sent = apply(initialChatState, { type: "send", id: "t1", question: "桂枝汤" });
    expect(sent.turns[0].phase).toBe("sending");
    expect(sent.pending).toBe(true);

    const meta = apply(sent, {
      type: "meta", id: "t1",
      meta: { session_id: "tok_session_000007", intent: "B", status: "answered" },
    });
    expect(meta.turns[0].phase).toBe("intent");
    expect(meta.turns[0].intent).toBe("B");
    expect(meta.sessionId).toBe("tok_session_000007");

    const progress = apply(meta, {
      type: "progress", id: "t1", progress: { total: 2, by_type: { formula: 2 } },
    });
    expect(progress.turns[0].phase).toBe("retrieving");

    const streaming = apply(progress, { type: "token", id: "t1", text: "桂枝" });
    expect(streaming.turns[0].phase).toBe("streaming");
    expect(streaming.turns[0].streamText).toBe("桂枝");

    const finished = apply(streaming, { type: "done", id: "t1", response: done });
    expect(finished.turns[0].phase).toBe("done");
    expect(finished.turns[0].answer?.headline).toBe("桂枝汤");
    expect(finished.pending).toBe(false);
  });

  it("keeps progress on error and preserves partial text on interrupt", () => {
    const base = apply(initialChatState,
      { type: "send", id: "t1", question: "桂枝汤" },
      { type: "progress", id: "t1", progress: { total: 1, by_type: { herb: 1 } } },
      { type: "token", id: "t1", text: "部分" });
    const errored = apply(base, { type: "error", id: "t1", message: "生成失败" });
    expect(errored.turns[0].phase).toBe("error");
    expect(errored.turns[0].progress?.total).toBe(1);
    expect(errored.pending).toBe(false);

    const interrupted = apply(base, { type: "interrupt", id: "t1" });
    expect(interrupted.turns[0].phase).toBe("interrupted");
    expect(interrupted.turns[0].streamText).toBe("部分");
  });

  it("marks a skipped intake without rewriting the answer", () => {
    const state = apply(initialChatState,
      { type: "send", id: "t1", question: "我不舒服" },
      { type: "done", id: "t1",
        response: { ...done, answer: { ...answer, status: "needs_more_info", sections: [] } } },
      { type: "skip_intake", id: "t1" });
    expect(state.turns[0].intakeSkipped).toBe(true);
    expect(state.turns[0].answer?.status).toBe("needs_more_info");
  });

  it("marks a submitted intake without dropping the answer", () => {
    const state = apply(initialChatState,
      { type: "send", id: "t1", question: "我不舒服" },
      { type: "done", id: "t1",
        response: { ...done, answer: { ...answer, status: "needs_more_info", sections: [] } } },
      { type: "submit_intake", id: "t1" });
    expect(state.turns[0].intakeSubmitted).toBe(true);
    expect(state.turns[0].answer?.status).toBe("needs_more_info");
  });
});

describe("ChatPanel", () => {
  // 块体箭头：Vitest 会把 hook 返回的函数当作 teardown 钩子，而 mockReset() 返回 mock 本身，
  // 直接返回会让 Vitest 在用例结束后以零参调用 mock，导致 mockImplementation 崩在 handlers 上。
  beforeEach(() => { mockedStream.mockReset(); });

  it("renders tokens while streaming and sections only after done", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    mockedStream.mockImplementation(async (_question, _sid, handlers: SseHandlers) => {
      handlers.onMeta?.({ session_id: "tok_session_000007", intent: "B", status: "answered" });
      handlers.onProgress?.({ total: 2, by_type: { formula: 2 } });
      handlers.onToken?.("桂枝汤：");
      await gate;
      handlers.onDone?.(done);
    });

    render(<ChatPanel />);
    const composer = screen.getByTestId("composer");
    await userEvent.type(composer, "桂枝汤{Enter}");

    expect(await screen.findByTestId("intent-badge")).toHaveTextContent("B 方剂");
    expect(screen.getByText("命中 2 条本地证据")).toBeInTheDocument();
    expect(screen.getByText(/桂枝汤：/)).toBeInTheDocument();
    expect(screen.queryByTestId("answer-body")).not.toBeInTheDocument();

    release();
    expect(await screen.findByTestId("answer-body")).toHaveTextContent("组成");
    expect(screen.queryByText(/桂枝汤：/)).not.toBeInTheDocument();
    expect(screen.getByTestId("chat-live")).toHaveTextContent("回答已完成");
  });

  it("shows the refusal card and the intake card from terminal status", async () => {
    mockedStream.mockImplementation(async (_question, _sid, handlers: SseHandlers) => {
      handlers.onDone?.({
        ...done,
        answer: { ...answer, status: "refused", sections: [], prose: "" },
      });
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "库外问题{Enter}");
    expect(await screen.findByTestId("refusal-card")).toBeInTheDocument();
    expect(screen.queryByTestId("answer-body")).not.toBeInTheDocument();

    mockedStream.mockImplementation(async (_question, _sid, handlers: SseHandlers) => {
      handlers.onDone?.({
        ...done,
        answer: {
          ...answer,
          status: "needs_more_info",
          sections: [],
          followup: ["胃口如何？", "睡眠如何？", "大便如何？"],
        },
      });
    });
    await userEvent.type(screen.getByTestId("composer"), "我不舒服{Enter}");
    const intake = await screen.findByTestId("intake-card");
    await userEvent.click(within(intake).getByRole("button", { name: "跳过，直接看回答" }));
    expect(screen.getByTestId("intake-skip-note"))
      .toHaveTextContent("基于不完整信息，以下辨证仅供参考");
    expect(screen.queryByTestId("intake-card")).not.toBeInTheDocument();
  });

  it("marks an aborted turn as interrupted", async () => {
    mockedStream.mockImplementation((_question, _sid, handlers: SseHandlers, signal) =>
      new Promise((_resolve, reject) => {
        handlers.onToken?.("部分回答");
        signal?.addEventListener("abort", () =>
          reject(new DOMException("Aborted", "AbortError")));
      }));
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "桂枝汤{Enter}");
    await userEvent.click(await screen.findByRole("button", { name: "停止" }));
    expect(await screen.findByText("已中断")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重试" })).toBeInTheDocument();
    // spec §7.8：中断/失败后已流出 token 必须留在屏幕上。
    expect(screen.getByTestId("stream-text")).toHaveTextContent("部分回答");
  });

  it("does not retry once a token has already streamed", async () => {
    mockedStream.mockImplementation(async (_question, _sid, handlers: SseHandlers) => {
      handlers.onToken?.("已流出");
      throw new Error("network");
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "桂枝汤{Enter}");

    // 已出 token 后失败只落到错误态，绝不自动重发（spec §7.8）。
    expect(await screen.findByRole("button", { name: "重试" })).toBeInTheDocument();
    expect(screen.getByTestId("message-assistant")).toHaveTextContent("生成失败");
    // §6.3 错误契约：服务端下发的 message 跟在「生成失败」后面一起上屏。
    expect(screen.getByTestId("message-assistant")).toHaveTextContent("生成失败：network");
    expect(mockedStream).toHaveBeenCalledTimes(1);
  });

  it("retries at most once when the network keeps failing", async () => {
    mockedStream.mockRejectedValue(new Error("network"));
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "桂枝汤{Enter}");

    expect(await screen.findByRole("button", { name: "重试" })).toBeInTheDocument();
    expect(screen.getByTestId("message-assistant")).toHaveTextContent("生成失败");
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockedStream).toHaveBeenCalledTimes(2);
  });

  it("ignores a connection break that arrives after the terminal frame", async () => {
    mockedStream.mockImplementation(async (_question, _sid, handlers: SseHandlers) => {
      handlers.onDone?.({
        ...done,
        answer: { ...answer, status: "refused", sections: [], prose: "" },
      });
      // 终帧之后 streamChat 仍在读流：这里模拟代理超时断链抛出的异常。
      throw new Error("network");
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "库外问题{Enter}");

    expect(await screen.findByTestId("refusal-card")).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 0));
    // 已结算的一轮不得补发错误，也不得触发自动重试（否则重复 POST、重复落库）。
    expect(mockedStream).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("message-assistant")).not.toHaveTextContent("生成失败");
    expect(screen.queryByTestId("intake-skip-note")).not.toBeInTheDocument();
  });

  it("clears the intake card once the summary is submitted", async () => {
    let calls = 0;
    mockedStream.mockImplementation(async (_question, _sid, handlers: SseHandlers) => {
      calls += 1;
      handlers.onDone?.(calls === 1
        ? {
          ...done,
          answer: {
            ...answer,
            status: "needs_more_info",
            sections: [],
            followup: ["胃口如何？", "睡眠如何？", "大便如何？"],
          },
        }
        : done);
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "我不舒服{Enter}");

    const intake = await screen.findByTestId("intake-card");
    const appetite = within(intake).getByRole("radiogroup", { name: "胃口" });
    await userEvent.click(within(appetite).getByRole("radio", { name: "正常" }));
    await userEvent.click(within(intake).getByRole("button", { name: "提交主诉补充" }));

    await waitFor(() => expect(mockedStream).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId("intake-card")).not.toBeInTheDocument();
    expect(screen.queryByTestId("intake-skip-note")).not.toBeInTheDocument();
    expect(mockedStream.mock.calls[1]?.[0]).toMatch(/^主诉补充（问诊卡）：/);
    // M6：摘要轮的第五个参数必须是 intake=true，服务端才带原始主诉重查且不二次追问。
    expect(mockedStream.mock.calls[1]?.[4]).toBe(true);
    // 上屏展示的是被补充的原始主诉（带「已补充问诊」标记），不是整段摘要。
    // 两轮用户消息并存：getByTestId 会因「Found multiple elements」抛错，取末条用
    // getAllByTestId().at(-1)（等价于 brief 示意里的 .last()，断言强度不变）。
    expect(screen.getAllByTestId("message-user").at(-1))
      .toHaveTextContent("我不舒服（已补充问诊）");
  });

  // M6 Task 6：拒答卡上的「补充问诊再查」入口 → 展开 IntakeCard → 提交走 intake 契约，
  // 上屏口径与 needs_more_info 路径一致（原始主诉 +「（已补充问诊）」）。
  it("opens the intake card from the refusal card and submits it as an intake turn", async () => {
    mockedStream.mockImplementation(async (_q, _sid, handlers: SseHandlers) => {
      handlers.onDone?.({
        ...done,
        answer: { ...answer, intent: "A", status: "refused", sections: [], prose: "",
                  followup: ["部位？", "寒热汗出？", "二便？"] },
      });
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "常年喝牛奶 小腿肿痛{Enter}");

    await userEvent.click(await screen.findByTestId("intake-entry"));
    const intake = await screen.findByTestId("intake-card");
    // 主诉「常年喝牛奶 小腿肿痛」命不中 prefillIntake 的任何关键词，IntakeCard 的提交按钮
    // 是 disabled={!hasAny}——必须先点一个三态项让表单可提交（与上面「clears the intake
    // card」用例同一接法）。brief 原文直接点提交在该状态下永远不会发出请求。
    const appetite = within(intake).getByRole("radiogroup", { name: "胃口" });
    await userEvent.click(within(appetite).getByRole("radio", { name: "正常" }));
    await userEvent.click(within(intake).getByRole("button", { name: "提交主诉补充" }));

    await waitFor(() => expect(mockedStream).toHaveBeenCalledTimes(2));
    expect(mockedStream.mock.calls[1]?.[4]).toBe(true);
    // 两轮用户消息并存，取末条同前例：getByTestId(...).last() 是 Playwright locator API，
    // vitest 侧惯用 getAllByTestId(...).at(-1)，断言强度不变。
    expect(screen.getAllByTestId("message-user").at(-1))
      .toHaveTextContent("常年喝牛奶 小腿肿痛（已补充问诊）");
  });

  // M6 Task 6 修复轮 1（Important，评审裁决 1/2/3）：refused 轮从拒答卡展开问诊卡后点「跳过」，
  // 状态必须收口成一张拒答卡。brief Step 6 的旧 JSX 里 IntakeCard 只看 intakeOpen、skip 兜底
  // 拒答卡与「基于不完整信息」提示条都不看 status，于是同一轮会叠出「原拒答卡 + 提示条 +
  // 兜底第二张拒答卡」且表单常开——spec §4.3 的兜底渲染本来只服务 needs_more_info 轮。
  it("collapses back to a single refusal card when the refusal-card intake is skipped", async () => {
    mockedStream.mockImplementation(async (_q, _sid, handlers: SseHandlers) => {
      handlers.onDone?.({
        ...done,
        answer: { ...answer, intent: "A", status: "refused", sections: [], prose: "",
                  followup: ["部位？", "寒热汗出？", "二便？"],
                  candidates: [{ ref_type: "case", ref_id: 99, title: "问99", anchor: "a", snippet: "" }] },
      });
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "常年喝牛奶 小腿肿痛{Enter}");

    await userEvent.click(await screen.findByTestId("intake-entry"));
    expect(await screen.findByTestId("intake-card")).toBeInTheDocument();
    await userEvent.click(within(screen.getByTestId("intake-card"))
      .getByRole("button", { name: "跳过，直接看回答" }));

    // 只有一张拒答卡：skip 兜底分支不得为 refused 轮再画一张。
    expect(screen.getAllByTestId("refusal-card")).toHaveLength(1);
    // 表单收起，且 refused 轮下面没有辨证，故不得出现「基于不完整信息」提示条。
    expect(screen.queryByTestId("intake-card")).not.toBeInTheDocument();
    expect(screen.queryByTestId("intake-skip-note")).not.toBeInTheDocument();
    // M6 终审 Important 1（裁决：隐藏，不是禁用）：skip 后问诊卡被渲染门收起，
    // 「补充问诊再查」入口必须一并撤下——留着就是点了 dispatch open_intake 但
    // 什么都不发生的静默死控件；隐藏与 spec §4.2「不点击不产生额外请求」一致。
    expect(screen.queryByTestId("intake-entry")).not.toBeInTheDocument();
  });

  // 同一条收口口径的提交路径：onSubmit 必须 dispatch submit_intake，否则旧轮问诊卡永远挂在
  // 拒答卡下方（intakeOpen 无人复位）。
  it("collapses the refusal-card intake once the summary is submitted", async () => {
    let calls = 0;
    mockedStream.mockImplementation(async (_q, _sid, handlers: SseHandlers) => {
      calls += 1;
      handlers.onDone?.(calls === 1
        ? {
          ...done,
          answer: { ...answer, intent: "A", status: "refused", sections: [], prose: "",
                    followup: ["部位？", "寒热汗出？", "二便？"],
                    candidates: [{ ref_type: "case", ref_id: 99, title: "问99", anchor: "a", snippet: "" }] },
        }
        : done);
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "常年喝牛奶 小腿肿痛{Enter}");

    await userEvent.click(await screen.findByTestId("intake-entry"));
    const intake = await screen.findByTestId("intake-card");
    const appetite = within(intake).getByRole("radiogroup", { name: "胃口" });
    await userEvent.click(within(appetite).getByRole("radio", { name: "正常" }));
    await userEvent.click(within(intake).getByRole("button", { name: "提交主诉补充" }));

    await waitFor(() => expect(mockedStream).toHaveBeenCalledTimes(2));
    expect(mockedStream.mock.calls[1]?.[4]).toBe(true);
    expect(screen.queryByTestId("intake-card")).not.toBeInTheDocument();
    expect(screen.getAllByTestId("refusal-card")).toHaveLength(1);
    // M6 终审 Important 1：提交路径同样要撤下入口（intakeSubmitted 与 intakeSkipped 同门）。
    expect(screen.queryByTestId("intake-entry")).not.toBeInTheDocument();
  });

  // M6 终审 Important 3（同根因的未记账本缺陷）：intake 轮仍拒答时，用户主动从拒答卡
  // 再补一轮问诊是允许的（spec 非目标禁的是「自动」多轮追问），但上屏 display 必须基于
  // 本轮原始问题 turn.question，而不是在已带「（已补充问诊）」的 displayQuestion 上再叠
  // 第二层后缀；拿不到原始主诉时宁可显示摘要。
  it("does not stack a second 「（已补充问诊）」 suffix when the intake turn is refused again", async () => {
    mockedStream.mockImplementation(async (_q, _sid, handlers: SseHandlers) => {
      handlers.onDone?.({
        ...done,
        answer: { ...answer, intent: "A", status: "refused", sections: [], prose: "",
                  followup: ["部位？", "寒热汗出？", "二便？"],
                  candidates: [{ ref_type: "case", ref_id: 99, title: "问99", anchor: "a", snippet: "" }] },
      });
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "常年喝牛奶 小腿肿痛{Enter}");

    // 第一次进入：冷拒答轮 → 展开问诊卡 → 提交（上屏 原始主诉（已补充问诊））。
    await userEvent.click(await screen.findByTestId("intake-entry"));
    let intake = await screen.findByTestId("intake-card");
    let appetite = within(intake).getByRole("radiogroup", { name: "胃口" });
    await userEvent.click(within(appetite).getByRole("radio", { name: "正常" }));
    await userEvent.click(within(intake).getByRole("button", { name: "提交主诉补充" }));
    await waitFor(() => expect(mockedStream).toHaveBeenCalledTimes(2));
    expect(screen.getAllByTestId("message-user").at(-1))
      .toHaveTextContent("常年喝牛奶 小腿肿痛（已补充问诊）");

    // 第二次进入：intake 轮仍拒答 → 再展开、再提交。入口取末条：
    // 修复后旧轮入口已撤下，修复前多条并存时 .at(-1) 也指向最新一轮，用例两态稳定。
    const entries = await screen.findAllByTestId("intake-entry");
    await userEvent.click(entries[entries.length - 1]);
    intake = await screen.findByTestId("intake-card");
    appetite = within(intake).getByRole("radiogroup", { name: "胃口" });
    await userEvent.click(within(appetite).getByRole("radio", { name: "正常" }));
    await userEvent.click(within(intake).getByRole("button", { name: "提交主诉补充" }));
    await waitFor(() => expect(mockedStream).toHaveBeenCalledTimes(3));

    const onScreen = screen.getAllByTestId("message-user").map((node) => node.textContent ?? "");
    expect(onScreen.some((text) => text.includes("（已补充问诊）（已补充问诊）"))).toBe(false);
    // 第三轮 display：基于本轮原始问题（摘要）+ 单层后缀，而不是在上一轮 display 上拼接。
    expect(onScreen[onScreen.length - 1]).toContain("主诉补充（问诊卡）");
    expect(onScreen[onScreen.length - 1]).toContain("（已补充问诊）");
  });

  // M6 评审修复轮 1（Important 1）：手动「重试」必须与自动重试同口径带上本轮的 intake 标记。
  // 摘要轮失败后若重试不带 intake=true，服务端会把整段摘要当新主诉再追问一次——
  // 正是 spec §5.1 引入 intake 要消灭的「二次追问」循环。
  it("keeps intake=true when the failed summary turn is retried manually", async () => {
    let calls = 0;
    mockedStream.mockImplementation(async (_question, _sid, handlers: SseHandlers) => {
      calls += 1;
      if (calls === 1) {
        handlers.onDone?.({
          ...done,
          answer: {
            ...answer,
            status: "needs_more_info",
            sections: [],
            followup: ["胃口如何？", "睡眠如何？", "大便如何？"],
          },
        });
        return;
      }
      // 摘要轮已流出 token 后失败：不自动重发（spec §7.8），只剩手动「重试」按钮。
      handlers.onToken?.("部分");
      throw new Error("network");
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "我不舒服{Enter}");

    const intake = await screen.findByTestId("intake-card");
    const appetite = within(intake).getByRole("radiogroup", { name: "胃口" });
    await userEvent.click(within(appetite).getByRole("radio", { name: "正常" }));
    await userEvent.click(within(intake).getByRole("button", { name: "提交主诉补充" }));

    await waitFor(() => expect(mockedStream).toHaveBeenCalledTimes(2));
    expect(mockedStream.mock.calls[1]?.[4]).toBe(true);

    const retry = await screen.findByRole("button", { name: "重试" });
    await userEvent.click(retry);
    await waitFor(() => expect(mockedStream).toHaveBeenCalledTimes(3));
    // 重试发出的仍是摘要全文，且 intake 必须仍为 true。
    expect(mockedStream.mock.calls[2]?.[0]).toMatch(/^主诉补充（问诊卡）：/);
    expect(mockedStream.mock.calls[2]?.[4]).toBe(true);
  });

  it("renders the retained local evidence when the intake is skipped", async () => {
    mockedStream.mockImplementation(async (_q, _sid, handlers: SseHandlers) => {
      handlers.onDone?.({
        ...done,
        answer: {
          ...answer,
          status: "needs_more_info",
          headline: "信息还不够，先按十问补充：",
          followup: ["部位？", "寒热汗出？", "二便？"],
          formula_resolved: false,
          sections: [{ title: "相关条文（语义近邻，未构成辨证）", lines: ["问99：小腿肿痛"] }],
          prose: "",
        },
      });
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "常年喝牛奶 小腿肿痛{Enter}");

    await userEvent.click(await screen.findByRole("button", { name: "跳过，直接看回答" }));
    expect(screen.getByTestId("intake-skip-note")).toBeInTheDocument();
    expect(screen.getByTestId("answer-body"))
      .toHaveTextContent("相关条文（语义近邻，未构成辨证）");
    expect(screen.queryByTestId("intake-card")).not.toBeInTheDocument();
  });

  // M6 评审修复轮 1（Important 2，plan-mandated）：spec §4.3 的拒答卡兜底条件是
  // 「sections 为空且 candidates 非空」；两者皆空时跳过只剩提示条，不渲染空壳拒答卡。
  it("does not render the refusal card when a skipped intake has no candidates either", async () => {
    mockedStream.mockImplementation(async (_q, _sid, handlers: SseHandlers) => {
      handlers.onDone?.({
        ...done,
        answer: {
          ...answer,
          status: "needs_more_info",
          headline: "信息还不够，先按十问补充：",
          followup: ["部位？", "寒热汗出？", "二便？"],
          sections: [],
          candidates: [],
          prose: "",
        },
      });
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "常年喝牛奶 小腿肿痛{Enter}");

    await userEvent.click(await screen.findByRole("button", { name: "跳过，直接看回答" }));
    expect(screen.getByTestId("intake-skip-note")).toBeInTheDocument();
    expect(screen.queryByTestId("refusal-card")).not.toBeInTheDocument();
    expect(screen.queryByTestId("answer-body")).not.toBeInTheDocument();
  });

  it("renders a zero-hit progress line without the type breakdown", async () => {
    mockedStream.mockImplementation(async (_question, _sid, handlers: SseHandlers) => {
      handlers.onMeta?.({ session_id: "tok_session_000007", intent: "B", status: "answered" });
      handlers.onProgress?.({ total: 0, by_type: {} });
      handlers.onDone?.(done);
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "桂枝汤{Enter}");

    const progress = await screen.findByTestId("progress");
    expect(within(progress).getByText("命中 0 条本地证据")).toBeInTheDocument();
    expect(progress.textContent).not.toContain("（");
  });

  it("dedupes citation events in the reducer and in the progress list", async () => {
    const citation = {
      ref_type: "formula", ref_id: 1, title: "桂枝汤", anchor: "sun-1", snippet: "组成",
    };
    const state = apply(initialChatState,
      { type: "send", id: "t1", question: "桂枝汤" },
      { type: "citation", id: "t1", citation },
      { type: "citation", id: "t1", citation });
    expect(state.turns[0].citations.length).toBe(1);

    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    mockedStream.mockImplementation(async (_question, _sid, handlers: SseHandlers) => {
      handlers.onProgress?.({ total: 1, by_type: { formula: 1 } });
      handlers.onCitation?.(citation);
      handlers.onCitation?.(citation);
      await gate;
      handlers.onDone?.(done);
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "桂枝汤{Enter}");

    const progress = await screen.findByTestId("progress");
    expect(within(progress).getAllByRole("listitem")).toHaveLength(1);
    expect(within(progress).getByRole("listitem")).toHaveTextContent("桂枝汤（sun-1）");
    release();
    await waitFor(() => expect(screen.getByTestId("answer-body")).toBeInTheDocument());
  });

  it("retries once when the network fails before the first token", async () => {
    mockedStream
      .mockRejectedValueOnce(new Error("network"))
      .mockImplementationOnce(async (_question, _sid, handlers: SseHandlers) => {
        handlers.onMeta?.({ session_id: "tok_session_000007", intent: "B", status: "answered" });
        handlers.onDone?.(done);
      });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "桂枝汤{Enter}");
    await waitFor(() => expect(mockedStream).toHaveBeenCalledTimes(2));
    expect(await screen.findByTestId("answer-body")).toBeInTheDocument();
  });

  it("keeps Shift+Enter as a newline", async () => {
    mockedStream.mockImplementation(async () => {});
    render(<ChatPanel />);
    const composer = screen.getByTestId("composer");
    await userEvent.type(composer, "第一行{Shift>}{Enter}{/Shift}第二行");
    expect(composer).toHaveValue("第一行\n第二行");
    expect(mockedStream).not.toHaveBeenCalled();
  });

  // spec §7.7「新建：跳 /chat」——站内回到 /chat 时面板不会重挂载，必须本地复位，
  // 否则「新会话」里仍是上一个会话的轮次、侧栏还高亮着它。
  it("clears the transcript and the current-session highlight for 新会话", async () => {
    server.use(
      http.get("/api/chat/sessions", () => HttpResponse.json({
        total: 1, limit: 50, offset: 0,
        items: [{ id: "tok_session_000007", title: "会话七", last_activity_at: "2026-10-31T10:00:00", message_count: 2 }],
      })),
    );
    mockedStream.mockImplementation(async (_question, _sid, handlers: SseHandlers) => {
      handlers.onMeta?.({ session_id: "tok_session_000007", intent: "B", status: "answered" });
      handlers.onDone?.(done);
    });
    render(<ChatPanel />);
    await userEvent.type(screen.getByTestId("composer"), "桂枝汤{Enter}");
    await waitFor(() => expect(screen.getByTestId("answer-body")).toBeInTheDocument());

    const sidebar = screen.getByTestId("session-sidebar");
    const rowLink = await within(sidebar).findByRole("link", { name: "会话七" });
    expect(rowLink).toHaveAttribute("aria-current", "page");
    expect(within(screen.getByTestId("chat-transcript")).getAllByTestId("message-user")).toHaveLength(1);
    expect(window.location.pathname).toBe("/chat/tok_session_000007");

    await userEvent.click(within(sidebar).getByRole("link", { name: "新会话" }));

    await waitFor(() => expect(
      within(screen.getByTestId("chat-transcript")).queryByTestId("message-user"),
    ).not.toBeInTheDocument());
    expect(rowLink).not.toHaveAttribute("aria-current");
    expect(window.location.pathname).toBe("/chat");
  });
});

describe("E2-③ 风险提示与资质确认", () => {
  it("AnswerBody 仅在 answer.risk_notice 存在时高亮展示", async () => {
    const { AnswerBody } = await import("@/components/chat/AnswerBody");
    const { rerender } = render(
      <AnswerBody answer={{ ...answer, risk_notice: "风险人群提示：孕妇请勿自行照方用药。" }}
        onOpenCitation={() => {}} />);
    expect(screen.getByTestId("risk-notice")).toHaveTextContent("孕妇请勿自行照方用药");
    rerender(<AnswerBody answer={{ ...answer, risk_notice: null }} onOpenCitation={() => {}} />);
    expect(screen.queryByTestId("risk-notice")).not.toBeInTheDocument();
  });

  it("未确认资质前不发送且保留输入；勾选确认后持久化并放行", async () => {
    window.localStorage.removeItem("zhongyi_risk_ack_v1");
    mockedStream.mockImplementation(async () => {});
    render(<ChatPanel />);
    const ack = await screen.findByTestId("risk-ack");
    expect(ack).toBeVisible();

    const composer = screen.getByTestId("composer");
    await userEvent.type(composer, "桂枝汤{Enter}");
    expect(mockedStream).not.toHaveBeenCalled();
    expect(composer).toHaveValue("桂枝汤");
    expect(screen.getByRole("alert")).toHaveTextContent("请先勾选确认");

    expect(screen.getByTestId("risk-ack-submit")).toBeDisabled();
    await userEvent.click(screen.getByTestId("risk-ack-checkbox"));
    await userEvent.click(screen.getByTestId("risk-ack-submit"));
    await waitFor(() => expect(screen.queryByTestId("risk-ack")).not.toBeInTheDocument());
    expect(window.localStorage.getItem("zhongyi_risk_ack_v1")).toBe("1");

    await userEvent.type(composer, "{Enter}");
    await waitFor(() => expect(mockedStream).toHaveBeenCalledTimes(1));
  });
});
