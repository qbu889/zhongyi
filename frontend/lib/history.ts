import type { Turn } from "./chatReducer";
import type { Answer, ChatHistoryMessage } from "./types";

// 落库数据里没有 intake 标记（spec §5.1：该字段不落库），只能按 `lib/intake.ts` 的
// formatIntakeSummary 固定前缀反推——这是既有契约，摘要轮的 question 恒以它开头。
const INTAKE_SUMMARY_PREFIX = "主诉补充（问诊卡）：";

export function historyToTurns(messages: ChatHistoryMessage[]): Turn[] {
  const turns: Turn[] = [];
  messages.forEach((message, index) => {
    if (message.role !== "user") return;
    const next = messages[index + 1];
    const answer = next?.role === "assistant"
      ? (next.content as unknown as Answer)
      : null;
    const question = typeof message.content.text === "string" ? message.content.text : "";
    turns.push({
      id: `history-${index}`,
      question,
      displayQuestion: question,
      intake: question.startsWith(INTAKE_SUMMARY_PREFIX),
      intakeOpen: false,
      phase: answer
        ? answer.status === "refused" ? "refused"
          : answer.status === "needs_more_info" ? "needs_more_info" : "done"
        : "interrupted",
      sessionId: null,
      messageId: null,
      intent: answer?.intent ?? "",
      progress: null,
      citations: answer?.citations ?? [],
      streamText: "",
      answer,
      error: null,
      intakeSkipped: false,
      intakeSubmitted: false,
    });
  });
  return turns;
}
