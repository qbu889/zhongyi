import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AnswerBody } from "@/components/chat/AnswerBody";
import { RefusalCard } from "@/components/chat/RefusalCard";
import type { Answer } from "@/lib/types";

const base: Answer = {
  intent: "A",
  status: "answered",
  headline: "常年喝牛奶 小腿肿痛",
  sections: [
    { title: "相关条文（语义近邻，未构成辨证）", lines: ["问99：小腿肿痛"] },
    { title: "定方", lines: ["本地库未定出对应经方"] },
  ],
  // 本用例只验横幅与灰框：citations 留空，避免 AnswerBody 在 answered 时回填实体卡
  // 而去请求 /api/cases/99（那需要 msw 桩，见 tests/unit/evidence.test.tsx 的接法）。
  citations: [],
  dose_complete: null,
  candidates: [],
  followup: ["部位？"],
  general_note: null,
  disclaimer: "本回答基于本地蒸馏语料整理，仅供学习与检索参考；诊断与用药请由执业中医师面诊决定。",
  prose: "",
  top_score: 0.58,
  formula_resolved: false,
};

describe("无定方回答", () => {
  it("挂出未定出经方的横幅", () => {
    render(<AnswerBody answer={base} onOpenCitation={vi.fn()} />);
    expect(screen.getByTestId("no-formula-note")).toHaveTextContent("本地库未定出对应经方");
  });

  it("定出方时不挂横幅，旧数据缺字段也不挂", () => {
    render(<AnswerBody answer={{ ...base, formula_resolved: true }} onOpenCitation={vi.fn()} />);
    expect(screen.queryByTestId("no-formula-note")).not.toBeInTheDocument();

    const legacy = { ...base };
    delete legacy.formula_resolved;
    render(<AnswerBody answer={legacy} onOpenCitation={vi.fn()} />);
    expect(screen.queryByTestId("no-formula-note")).not.toBeInTheDocument();
  });

  it("灰框只以非本库标注出现", () => {
    render(<AnswerBody answer={{ ...base, general_note: "还需观察汗出与二便。" }}
      onOpenCitation={vi.fn()} />);
    const note = screen.getByText(/通用框架说明（非本库内容）/);
    expect(note.tagName).toBe("ASIDE");
    expect(note).toHaveTextContent("还需观察汗出与二便。");
  });
});

describe("拒答卡的问诊入口", () => {
  const refusal: Answer = { ...base, status: "refused", sections: [],
    candidates: [{ ref_type: "case", ref_id: 99, title: "问99", anchor: "a", snippet: "" }] };

  it("有 followup 时提供「补充问诊再查」", async () => {
    const onOpenIntake = vi.fn();
    render(<RefusalCard answer={refusal} question="常年喝牛奶 小腿肿痛"
      onAsk={vi.fn()} onOpenIntake={onOpenIntake} />);
    await userEvent.click(screen.getByTestId("intake-entry"));
    expect(onOpenIntake).toHaveBeenCalled();
  });

  it("没有 followup（实体类拒答）时不出现入口", () => {
    render(<RefusalCard answer={{ ...refusal, followup: [] }} question="桂枝汤"
      onAsk={vi.fn()} />);
    expect(screen.queryByTestId("intake-entry")).not.toBeInTheDocument();
  });

  it("候选 chips 用 data-testid 计数，与入口按钮互不干扰", () => {
    render(<RefusalCard answer={refusal} question="q" onAsk={vi.fn()}
      onOpenIntake={vi.fn()} />);
    expect(screen.getAllByTestId("candidate-chip")).toHaveLength(1);
  });

  it("intake 轮拒答也渲染灰框", () => {
    render(<RefusalCard answer={{ ...refusal, general_note: "通用思路" }} question="q"
      onAsk={vi.fn()} />);
    expect(screen.getByText(/通用框架说明（非本库内容）/)).toBeInTheDocument();
  });
});
