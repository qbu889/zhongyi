import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { LoginCard } from "@/components/admin/LoginCard";
import { PendingTable } from "@/components/admin/PendingTable";
import { ReindexPanel } from "@/components/admin/ReindexPanel";
import { SearchSuggest } from "@/components/library/SearchSuggest";
import type { PendingItem, ReindexPreview, ReindexReport } from "@/lib/admin";

import { server } from "../msw/server";

const pendingItem: PendingItem = {
  id: 1, raw_name: "甲", doc: "03-金匮/方剂库.md", source_row_no: 12, suggested_parent: null,
  confidence: 0.4, evidence_text: "出自《金匮》…", reason: "multi_name_row",
  decision: "pending", decided_by: null, decided_at: null, decided_name: null, decision_note: null,
};

const preview: ReindexPreview = {
  changed: true, will_reuse: false, target_commit_hash: "abc123def456",
  corpus_counts: { herbs: 379 }, current: null,
};

const report: ReindexReport = {
  version_id: 8, commit_hash: "abc123def456", status: "ready", reused: false,
  embedding_model_version: "hashing", counts: {}, skipped: {}, chunks: 10,
  noise_tokens: 0, dangling_herb_items: 0, elapsed_ms: 5,
};

describe("issue #13：写操作终态焦点与 useId", () => {
  it("重建：键盘（Enter/Space）走完 预览→勾选 force→确认，终态焦点落在状态消息", async () => {
    let posted: unknown = null;
    server.use(
      http.get("/api/admin/reindex/preview", () => HttpResponse.json(preview)),
      http.post("/api/admin/reindex", async ({ request }) => {
        posted = await request.json();
        return HttpResponse.json(report);
      }),
    );
    render(<ReindexPanel onDone={() => {}} />);
    const previewBtn = screen.getByRole("button", { name: "预览重建影响" });
    previewBtn.focus();
    await userEvent.keyboard("{Enter}");
    const checkbox = await screen.findByLabelText("强制重建（即使语料与规则未变化）");
    checkbox.focus();
    await userEvent.keyboard(" ");
    expect(checkbox).toBeChecked();
    const confirm = screen.getByRole("button", { name: "确认重建" });
    confirm.focus();
    await userEvent.keyboard("{Enter}");
    const status = await screen.findByText(/重建完成：版本 #8/);
    await waitFor(() => expect(document.activeElement).toBe(status));
    expect(status).toHaveAttribute("tabindex", "-1");
    expect(posted).toEqual({ force: true });
  });

  it("候选判定：键盘确认「判噪声」后终态焦点落在状态消息（不是 body）", async () => {
    server.use(
      http.post("/api/admin/pending/1/decision", () =>
        HttpResponse.json({ item: { ...pendingItem, decision: "noise" }, alias_created: null })),
    );
    render(<PendingTable items={[pendingItem]} total={1} onChanged={() => {}} />);
    const noise = screen.getByRole("button", { name: "判为噪声" });
    noise.focus();
    await userEvent.keyboard("{Enter}");
    const confirm = await screen.findByRole("button", { name: "确认判噪声" });
    confirm.focus();
    await userEvent.keyboard("{Enter}");
    const status = await screen.findByText("已记录判定。");
    await waitFor(() => expect(document.activeElement).toBe(status));
    expect(status).toHaveAttribute("tabindex", "-1");
  });

  it("同屏两个 SearchSuggest / 两个 LoginCard 的 id 互不相同，label 各自关联", () => {
    render(<><SearchSuggest kinds={[]} initialQuery="" onCommit={() => {}} /><SearchSuggest kinds={[]} initialQuery="" onCommit={() => {}} /></>);
    const inputs = screen.getAllByRole("searchbox");
    expect(inputs).toHaveLength(2);
    expect(inputs[0].id).not.toBe(inputs[1].id);
    expect(inputs[0].id).not.toBe("");
    for (const input of inputs) {
      expect(document.querySelector(`label[for="${input.id}"]`)).toHaveTextContent("检索");
    }

    render(<><LoginCard onSignedIn={() => {}} /><LoginCard onSignedIn={() => {}} /></>);
    const passwords = screen.getAllByRole("textbox").filter(
      (el) => (el as HTMLInputElement).type === "password");
    expect(passwords).toHaveLength(2);
    expect(passwords[0].id).not.toBe(passwords[1].id);
  });
});