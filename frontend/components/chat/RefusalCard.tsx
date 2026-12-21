"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { useState } from "react";

import { searchRawText } from "@/lib/api";
import type { Answer, RawSearchResponse } from "@/lib/types";

import { GeneralNote } from "./GeneralNote";

type RawState =
  | { kind: "loading" }
  | { kind: "ready"; result: RawSearchResponse }
  | { kind: "error"; message: string };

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
  const [rawOpen, setRawOpen] = useState(false);
  const [rawState, setRawState] = useState<RawState>({ kind: "loading" });

  // FR-14：原文兜底检索只进抽屉展示，不进对话正文（维持 distilled 优先纪律）。
  async function openRaw() {
    setRawOpen(true);
    setRawState({ kind: "loading" });
    try {
      const result = await searchRawText(question);
      setRawState({ kind: "ready", result });
    } catch {
      setRawState({ kind: "error", message: "原文检索失败，请重试" });
    }
  }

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
      <button type="button" data-testid="raw-search-entry" onClick={() => void openRaw()}
        className="mt-3 rounded border border-line px-3 py-1 text-sm hover:border-cinnabar">
        在原文 text/ 搜一下
      </button>
      {/* spec §7/D1：intake 轮仍拒答时的灰框只作「非本库内容」标注，不进 sections/citations。 */}
      {answer.general_note && <GeneralNote text={answer.general_note} />}
      <p className="mt-3 text-xs text-ink/70">{answer.disclaimer}</p>

      <Dialog.Root open={rawOpen} onOpenChange={setRawOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-30 bg-ink/30" />
          <Dialog.Content
            data-testid="raw-drawer"
            aria-describedby={undefined}
            className="fixed inset-x-0 bottom-0 z-40 max-h-[85vh] overflow-y-auto rounded-t border-t border-line bg-paper p-4 shadow-xl md:inset-y-0 md:left-auto md:right-0 md:h-full md:max-h-none md:w-full md:max-w-md md:rounded-none md:border-l md:border-t-0"
          >
            <div className="flex items-start justify-between gap-3">
              <Dialog.Title className="font-serif text-lg">原文线索（text/）</Dialog.Title>
              <Dialog.Close asChild>
                <button type="button" aria-label="关闭原文抽屉"
                  className="rounded border border-line px-2 py-1 text-sm">关闭</button>
              </Dialog.Close>
            </div>
            <p data-testid="raw-note" className="mt-1 text-xs text-cinnabar">
              原文线索，未经蒸馏校验
            </p>
            <p className="mt-1 text-xs text-ink/70">检索词：{question}</p>

            {rawState.kind === "loading" && (
              <p role="status" className="mt-4 text-sm text-ink/70">检索原文…</p>
            )}
            {rawState.kind === "error" && (
              <p role="alert" className="mt-4 text-sm text-cinnabar">{rawState.message}</p>
            )}
            {rawState.kind === "ready" && (
              <>
                <p className="mt-3 text-xs text-ink/70">
                  共命中 {rawState.result.total} 行（扫描 {rawState.result.files_scanned} 个原文文件
                  {rawState.result.total > rawState.result.matches.length
                    ? `，仅列前 ${rawState.result.matches.length} 条` : ""}）
                </p>
                {rawState.result.matches.length === 0 ? (
                  <p className="mt-4 text-sm text-ink/70">原文里也没有找到相关线索。</p>
                ) : (
                  <ol className="mt-3 space-y-3">
                    {rawState.result.matches.map((m) => (
                      <li key={`${m.doc}:${m.line_no}`} data-testid="raw-hit"
                        className="rounded border border-line p-2 text-sm">
                        <p className="text-xs text-ink/70">{m.doc} 第 {m.line_no} 行</p>
                        <p className="mt-1 whitespace-pre-wrap font-serif leading-6">{m.snippet}</p>
                      </li>
                    ))}
                  </ol>
                )}
              </>
            )}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </section>
  );
}