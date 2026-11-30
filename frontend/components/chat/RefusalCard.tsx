"use client";

import type { Answer } from "@/lib/types";

import { GeneralNote } from "./GeneralNote";

export function RefusalCard({
  answer,
  question,
  onAsk,
  onOpenIntake,
}: {
  answer: Answer;
  question: string;
  onAsk: (text: string) => void;
  onOpenIntake?: () => void;
}) {
  return (
    <section data-testid="refusal-card"
      className="mt-3 rounded border border-cinnabar/40 bg-cinnabar/5 p-3">
      <h3 className="font-serif text-lg">本地库未收录「{question}」</h3>
      <p className="mt-1 text-sm text-ink/70">{answer.headline}</p>
      {answer.top_score !== null && (
        <p className="mt-1 text-xs text-ink/70">最高相关度 {answer.top_score.toFixed(3)}</p>
      )}
      {answer.candidates.length > 0 && (
        <div className="mt-3">
          <p className="text-xs text-ink/70">也许是这些？（点击直接提问）</p>
          <div className="mt-1 flex flex-wrap gap-2">
            {answer.candidates.map((candidate) => (
              <button key={`${candidate.ref_type}:${candidate.ref_id}`} type="button"
                data-testid="candidate-chip"
                onClick={() => onAsk(candidate.title)}
                className="rounded-full border border-line px-3 py-1 text-sm hover:border-cinnabar">
                {candidate.title}
              </button>
            ))}
          </div>
        </div>
      )}
      {/* M6 spec §4.2：A/F 冷拒答的显式问诊入口。followup 由服务端只在 A/F 冷拒答时填充
          （实体类为空数组），入口的有无完全由它决定；不点击不产生任何额外请求。 */}
      {onOpenIntake && answer.followup.length > 0 && (
        <button type="button" data-testid="intake-entry" onClick={onOpenIntake}
          className="mt-3 mr-2 rounded border border-cinnabar px-3 py-1 text-sm text-cinnabar">
          补充问诊再查
        </button>
      )}
      <button type="button" disabled title="原文检索 FR-14 将在 M5 开放"
        className="mt-3 cursor-not-allowed rounded border border-line px-3 py-1 text-sm text-ink/70">
        在原文 text/ 搜一下
      </button>
      {/* spec §7/D1：intake 轮仍拒答时的灰框只作「非本库内容」标注，不进 sections/citations。 */}
      {answer.general_note && <GeneralNote text={answer.general_note} />}
      <p className="mt-3 text-xs text-ink/70">{answer.disclaimer}</p>
    </section>
  );
}
