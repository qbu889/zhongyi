import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { RefusalCard } from "@/components/chat/RefusalCard";
import { IntakeCard } from "@/components/intake/IntakeCard";
import type { Answer } from "@/lib/types";

import { server } from "../msw/server";

const refusal: Answer = {
  intent: "B",
  status: "refused",
  headline: "本地库未收录该问题对应的方/药/穴证据。",
  sections: [],
  citations: [],
  dose_complete: null,
  candidates: [
    { ref_type: "formula", ref_id: 1, title: "桂枝汤", anchor: "方#桂枝汤", snippet: "" },
    { ref_type: "herb", ref_id: 2, title: "牡桂", anchor: "药#牡桂", snippet: "" },
  ],
  followup: [],
  general_note: null,
  disclaimer: "本回答基于本地蒸馏语料整理，仅供学习与检索参考；诊断与用药请由执业中医师面诊决定。",
  prose: "",
  top_score: 0.281,
};

describe("RefusalCard", () => {
  it("shows candidates and an enabled raw-text fallback button without prose", () => {
    render(<RefusalCard answer={refusal} question="量子针灸能治癌症吗" onAsk={vi.fn()} />);
    expect(screen.getByTestId("refusal-card"))
      .toHaveTextContent("本地库未收录「量子针灸能治癌症吗」");
    expect(screen.getByTestId("refusal-card")).toHaveTextContent("0.281");
    expect(screen.queryByTestId("answer-body")).not.toBeInTheDocument();
    const originals = screen.getByRole("button", { name: "在原文 text/ 搜一下" });
    expect(originals).toBeEnabled();
    // M6 Task 6：该轮 followup 为空（实体类拒答），补充问诊入口不出现。
    expect(screen.queryByTestId("intake-entry")).not.toBeInTheDocument();
  });

  it("FR-14: opens raw-text drawer with unverified note and hits, without answering in chat", async () => {
    server.use(
      http.get("/api/raw/search", () => HttpResponse.json({
        query: "量子针灸能治癌症吗", total: 1, files_scanned: 18,
        matches: [{ doc: "某原文.txt", line_no: 42, snippet: "量子针灸……原文线索" }],
        note: "原文线索，未经蒸馏校验",
      })),
    );
    render(<RefusalCard answer={refusal} question="量子针灸能治癌症吗" onAsk={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "在原文 text/ 搜一下" }));
    const drawer = await screen.findByTestId("raw-drawer");
    expect(drawer).toHaveTextContent("原文线索，未经蒸馏校验");
    expect(await screen.findByTestId("raw-hit")).toHaveTextContent("某原文.txt 第 42 行");
    expect(drawer).toHaveTextContent("量子针灸……原文线索");
    // 原文线索只进抽屉，不得变成对话正文
    expect(screen.queryByTestId("answer-body")).not.toBeInTheDocument();
    expect(screen.getByTestId("refusal-card")).not.toHaveTextContent("原文线索，未经蒸馏校验");
  });

  it("FR-14: reports failure inside the drawer instead of crashing", async () => {
    server.use(http.get("/api/raw/search", () => HttpResponse.json(
      { detail: { code: "x", message: "boom" } }, { status: 500 })));
    render(<RefusalCard answer={refusal} question="量子针灸能治癌症吗" onAsk={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "在原文 text/ 搜一下" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("原文检索失败"));
  });

  it("sends the candidate title when a chip is clicked", async () => {
    const onAsk = vi.fn();
    render(<RefusalCard answer={refusal} question="量子针灸能治癌症吗" onAsk={onAsk} />);
    await userEvent.click(screen.getByRole("button", { name: "桂枝汤" }));
    expect(onAsk).toHaveBeenCalledWith("桂枝汤");
  });
});

describe("IntakeCard", () => {
  it("prefills from the question and submits a structured summary", async () => {
    const onSubmit = vi.fn();
    render(<IntakeCard followup={["有没有怕冷？"]} initialText="纳差、怕冷、无汗"
      onSubmit={onSubmit} onSkip={vi.fn()} />);

    const stomach = screen.getByRole("radiogroup", { name: "胃口" });
    expect(within(stomach).getByText("已从您的描述提取")).toBeInTheDocument();

    await userEvent.click(within(stomach).getByRole("radio", { name: "异常" }));
    await userEvent.type(screen.getByRole("textbox", { name: "胃口补充说明" }), "饭后胀");
    await userEvent.click(screen.getByRole("button", { name: "提交主诉补充" }));

    const summary = onSubmit.mock.calls[0][0] as string;
    expect(summary).toContain("主诉补充（问诊卡）：");
    expect(summary).toContain("寒热=异常（怕冷）");
    expect(summary).toContain("胃口=异常（饭后胀）");
  });

  it("supports keyboard selection and skip", async () => {
    const onSkip = vi.fn();
    render(<IntakeCard followup={[]} initialText="" onSubmit={vi.fn()} onSkip={onSkip} />);
    const sleep = screen.getByRole("radiogroup", { name: "睡眠" });
    const normal = within(sleep).getByRole("radio", { name: "正常" });
    normal.focus();
    await userEvent.keyboard(" ");
    expect(normal).toHaveAttribute("aria-checked", "true");
    await userEvent.click(screen.getByRole("button", { name: "跳过，直接看回答" }));
    expect(onSkip).toHaveBeenCalled();
  });
});
