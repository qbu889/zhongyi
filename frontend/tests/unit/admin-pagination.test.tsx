import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import AdminPendingPage from "@/app/admin/pending/page";
import { LogsDashboard } from "@/components/admin/LogsDashboard";
import type { LogItem, PendingItem } from "@/lib/admin";

import { server } from "../msw/server";

const signedIn = () => HttpResponse.json(
  { enabled: true, authenticated: true, expires_at: null });

const pendingItem: PendingItem = {
  id: 1, raw_name: "甲", doc: "03-金匮/方剂库.md", source_row_no: 12, suggested_parent: null,
  confidence: 0.4, evidence_text: "出自《金匮》…", reason: "multi_name_row",
  decision: "pending", decided_by: null, decided_at: null, decided_name: null, decision_note: null,
};

const logItem: LogItem = {
  id: 1, created_at: "2026-12-22T10:00:00+08:00", session_id: null, query: "桂枝汤",
  intent: "B", refused: false, top_score: 1, hit_count: 3, vote: null,
};

describe("候选队列分页（issue #12）", () => {
  it("total > limit 时渲染上一页/下一页，翻页发 offset=200，换筛选重置 offset", async () => {
    const urls: string[] = [];
    server.use(
      http.get("/api/admin/session", signedIn),
      http.get("/api/admin/pending", ({ request }) => {
        const url = new URL(request.url);
        urls.push(url.search);
        const offset = Number(url.searchParams.get("offset") ?? "0");
        const decision = url.searchParams.get("decision") ?? "pending";
        const count = offset === 0 ? 200 : 60;
        return HttpResponse.json({
          total: 260, limit: 200, offset, decision,
          items: Array.from({ length: count }, (_, i) => ({
            ...pendingItem, id: offset + i + 1 })),
        });
      }),
    );
    render(<AdminPendingPage />);
    await screen.findByTestId("pending-table");
    const nav = screen.getByRole("navigation", { name: "候选队列分页" });
    expect(within(nav).getByText("第 1–200 条 / 共 260 条")).toBeInTheDocument();
    expect(within(nav).getByRole("button", { name: "上一页" })).toBeDisabled();

    await userEvent.click(within(nav).getByRole("button", { name: "下一页" }));
    await waitFor(() =>
      expect(screen.getByText("第 201–260 条 / 共 260 条")).toBeInTheDocument());
    expect(urls[urls.length - 1]).toContain("offset=200");
    expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "上一页" })).toBeEnabled();

    // 换判定筛选：offset 归零，请求里不再带 offset
    await userEvent.selectOptions(screen.getByLabelText("按判定筛选"), "merged");
    await waitFor(() =>
      expect(screen.getByText("第 1–200 条 / 共 260 条")).toBeInTheDocument());
    const last = urls[urls.length - 1];
    expect(last).toContain("decision=merged");
    expect(last).not.toContain("offset=");
  });
});

describe("日志明细 refused 筛选与分页（issue #12）", () => {
  it("选「仅拒答」发 refused=true；total > limit 时可翻页并回显区间", async () => {
    const logUrls: string[] = [];
    server.use(
      http.get("/api/admin/logs/summary", () => HttpResponse.json(
        { queries_total: 120, queries_recent: 120, refusal_rate: 0.2, avg_hit_count: 2,
          intent_distribution: [], window_days: 7 })),
      http.get("/api/admin/logs/refusals", () => HttpResponse.json(
        { window_days: 7, limit: 50, items: [] })),
      http.get("/api/admin/logs", ({ request }) => {
        const url = new URL(request.url);
        logUrls.push(url.search);
        const offset = Number(url.searchParams.get("offset") ?? "0");
        return HttpResponse.json({
          total: 120, limit: 50, offset,
          items: Array.from({ length: 50 }, (_, i) => ({ ...logItem, id: offset + i + 1 })),
        });
      }),
    );
    render(<LogsDashboard />);
    await screen.findByText("第 1–50 条 / 共 120 条");
    expect(logUrls[0]).toBe("?limit=50");

    await userEvent.selectOptions(screen.getByLabelText("按是否拒答筛选"), "true");
    await waitFor(() => expect(logUrls[logUrls.length - 1]).toContain("refused=true"));
    expect(logUrls[logUrls.length - 1]).not.toContain("offset=");

    await screen.findByText("第 1–50 条 / 共 120 条");
    await userEvent.click(screen.getByRole("button", { name: "下一页" }));
    await screen.findByText("第 51–100 条 / 共 120 条");
    expect(logUrls[logUrls.length - 1]).toContain("offset=50");
    expect(logUrls[logUrls.length - 1]).toContain("refused=true");
  });
});