"use client";

import { Cards } from "@/components/cards/Cards";
import { citationKey, numberCitations, numbersForLine, unmatchedCitations } from "@/lib/citations";
import type { Answer, Citation } from "@/lib/types";

import { AnswerActions } from "./AnswerActions";
import { CitationSup } from "./CitationSup";
import { GeneralNote } from "./GeneralNote";

export function AnswerBody({
  answer,
  onOpenCitation,
}: {
  answer: Answer;
  onOpenCitation: (citation: Citation) => void;
}) {
  const numbers = numberCitations(answer.citations);
  const unmatched = unmatchedCitations(answer.sections, answer.citations);
  // 编号 → 引用只建一次；重复 ref 保留首个，与原先 find 的结果一致。
  const citationsByNumber = new Map<number, Citation>();
  for (const citation of answer.citations) {
    const number = numbers.get(citationKey(citation));
    if (number !== undefined && !citationsByNumber.has(number)) {
      citationsByNumber.set(number, citation);
    }
  }

  return (
    <div data-testid="answer-body">
      <h3 className="font-serif text-lg font-semibold">{answer.headline}</h3>
      {/* 固定文案（spec §7）：只在后端显式下发 formula_resolved=false 时出现；
          旧数据 null/undefined 绝不挂横幅（严格 === false 判定）。 */}
      {answer.formula_resolved === false && (
        <p data-testid="no-formula-note"
          className="mt-2 rounded border border-cinnabar/40 bg-cinnabar/5 p-2 text-sm text-cinnabar">
          本地库未定出对应经方
        </p>
      )}
      {/* E2-③：A/F 辨证/定方/克数链路的风险人群提示（服务端仅对 A/F 非拒答轮下发）。 */}
      {answer.risk_notice && (
        <p data-testid="risk-notice" role="note"
          className="mt-2 rounded border border-amber-500/60 bg-amber-50 p-2 text-sm text-amber-900">
          {answer.risk_notice}
        </p>
      )}
      {answer.sections.map((section) => (
        <section key={section.title} className="mt-3">
          <h4 className="text-sm font-semibold text-cinnabar">{section.title}</h4>
          <ul className="mt-1 space-y-1">
            {section.lines.map((line, index) => (
              <li key={`${section.title}-${index}`}>
                {line}
                {numbersForLine(line, answer.citations, numbers).map((n) => {
                  const citation = citationsByNumber.get(n)!;
                  return (
                    <CitationSup key={`${n}-${citationKey(citation)}`} n={n}
                      citation={citation} onOpen={onOpenCitation} />
                  );
                })}
              </li>
            ))}
          </ul>
        </section>
      ))}
      {unmatched.length > 0 && (
        <p className="mt-2 text-xs text-ink/70">
          出处：
          {unmatched.map((citation) => (
            <CitationSup key={citationKey(citation)}
              n={numbers.get(citationKey(citation))!}
              citation={citation} onOpen={onOpenCitation} />
          ))}
        </p>
      )}
      {answer.general_note && <GeneralNote text={answer.general_note} />}
      {answer.status === "answered" && <Cards citations={answer.citations} />}
      <AnswerActions answer={answer} />
      <p className="mt-3 text-xs text-ink/70">{answer.disclaimer}</p>
    </div>
  );
}
