import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { LogsDashboard } from "@/components/admin/LogsDashboard";
import { FeedbackButtons } from "@/components/chat/FeedbackButtons";
import { historyToTurns } from "@/lib/history";
import type { Answer, ChatHistoryMessage } from "@/lib/types";

import { server } from "../msw/server";

const answer: Answer = {
  intent: "B", status: "answered", headline: "桂枝汤", sections: [], citations: [],
  dose_complete: null, candidates: [], followup: [], general_note: null,
  disclaimer: "免责", prose: "", top_score: 1,
};

describe("FeedbackButtons (FR-15)", () => {
  it("👍 立即提交 {vote:'up'} 并标记已选", async () => {
    let body: unknown = null;
    server.use(
      http.post("/api/chat/tok_session_000005/messages/9/feedback", async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ message_id: 9, vote: "up", reason: null });
      }),
    );
    render(<FeedbackButtons sessionId="tok_session_000005" messageId={9} />);
    const up = screen.getByTestId("feedback-up");
    expect(up).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(up);
    await waitFor(() => expect(screen.getByTestId("feedback-saved")).toBeInTheDocument());
    expect(body).toEqual({ vote: "up" });
    expect(up).toHaveAttribute("aria-pressed", "true");
    // 👍 不展开原因输入
    expect(screen.queryByTestId("feedback-reason")).not.toBeInTheDocument();
  });

  it("👎 立即提交并展开原因输入，提交原因走同一接口（改判/带原因）", async () => {
    const bodies: unknown[] = [];
    server.use(
      http.post("/api/chat/tok_session_000005/messages/9/feedback", async ({ request }) => {
        const json = await request.json() as { vote: string; reason?: string };
        bodies.push(json);
        return HttpResponse.json({ message_id: 9, vote: json.vote, reason: json.reason ?? null });
      }),
    );
    render(<FeedbackButtons sessionId="tok_session_000005" messageId={9} />);
    await userEvent.click(screen.getByTestId("feedback-down"));
    const input = await screen.findByTestId("feedback-reason");
    await userEvent.type(input, "剂量不对");
    await userEvent.click(screen.getByTestId("feedback-reason-submit"));
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[0]).toEqual({ vote: "down" });
    expect(bodies[1]).toEqual({ vote: "down", reason: "剂量不对" });
    expect(screen.getByTestId("feedback-down")).toHaveAttribute("aria-pressed", "true");
  });

  it("失败时提示重试且不把按钮标成已选", async () => {
    server.use(
      http.post("/api/chat/tok_session_000005/messages/9/feedback", () =>
        HttpResponse.json({ detail: { code: "x", message: "boom" } }, { status: 500 })),
    );
    render(<FeedbackButtons sessionId="tok_session_000005" messageId={9} />);
    await userEvent.click(screen.getByTestId("feedback-up"));
    expect(await screen.findByTestId("feedback-error")).toBeInTheDocument();
    expect(screen.getByTestId("feedback-up")).toHaveAttribute("aria-pressed", "false");
  });

  it("已投票的历史消息回显选中态与原因", () => {
    render(<FeedbackButtons sessionId="tok_session_000005" messageId={9}
      initial={{ vote: "down", reason: "方向错了" }} />);
    expect(screen.getByTestId("feedback-down")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("feedback-up")).toHaveAttribute("aria-pressed", "false");
  });
});

describe("history replay feedback", () => {
  it("historyToTurns 带出 messageId 与已投反馈；缺 id 的旧数据 messageId 为 null", () => {
    const messages: ChatHistoryMessage[] = [
      { id: 1, role: "user", content: { text: "桂枝汤" }, created_at: "2026-12-22T10:00:00" },
      { id: 2, role: "assistant", content: answer as unknown as Record<string, unknown>,
        created_at: "2026-12-22T10:00:01", feedback: { vote: "down", reason: "剂量" } },
      { role: "user", content: { text: "风池" }, created_at: "2026-12-22T10:00:02" },
      { role: "assistant", content: answer as unknown as Record<string, unknown>,
        created_at: "2026-12-22T10:00:03" },
    ];
    const turns = historyToTurns(messages);
    expect(turns[0].messageId).toBe(2);
    expect(turns[0].feedback).toEqual({ vote: "down", reason: "剂量" });
    expect(turns[1].messageId).toBeNull();
    expect(turns[1].feedback).toBeNull();
  });
});

describe("LogsDashboard feedback panel", () => {
  it("点「加载反馈」才请求 /api/admin/feedback?vote=down 并渲染点踩明细", async () => {
    const urls: string[] = [];
    server.use(
      http.get("/api/admin/logs/summary", () => HttpResponse.json(
        { queries_total: 1, queries_recent: 1, refusal_rate: 0, avg_hit_count: 1,
          intent_distribution: [], window_days: 7 })),
      http.get("/api/admin/logs/refusals", () => HttpResponse.json(
        { window_days: 7, limit: 50, items: [] })),
      http.get("/api/admin/logs", () => HttpResponse.json(
        { total: 0, limit: 50, offset: 0, items: [] })),
      http.get("/api/admin/feedback", ({ request }) => {
        urls.push(new URL(request.url).pathname + new URL(request.url).search);
        return HttpResponse.json({ total: 1, limit: 50, offset: 0, items: [{
          id: 3, created_at: "2026-12-22T10:00:00+08:00", session_id: 5, message_id: 9,
          query: "桂枝汤", intent: "B", refused: false, vote: "down", reason: "剂量不对",
        }] });
      }),
    );
    render(<LogsDashboard />);
    const panel = screen.getByTestId("feedback-panel");
    expect(urls).toEqual([]);                       // 不随挂载白跑
    await userEvent.click(within(panel).getByRole("button", { name: "加载反馈" }));
    expect(await within(panel).findByText("剂量不对")).toBeInTheDocument();
    expect(within(panel).getByText("桂枝汤")).toBeInTheDocument();
    expect(within(panel).getByText("👎")).toBeInTheDocument();
    expect(urls).toEqual(["/api/admin/feedback?limit=50&vote=down"]);
    expect(within(panel).getByText(/共 1 条/)).toBeInTheDocument();
  });
});