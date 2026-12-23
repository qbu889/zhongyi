"use client";

import { useCallback, useEffect, useReducer, useRef, useState } from "react";

import { AnswerBody } from "@/components/chat/AnswerBody";
import { Composer } from "@/components/chat/Composer";
import { FeedbackButtons } from "@/components/chat/FeedbackButtons";
import { IntentBadge } from "@/components/chat/IntentBadge";
import { MessageBubble } from "@/components/chat/MessageBubble";
import { RetrievalProgress } from "@/components/chat/RetrievalProgress";
import { EvidenceDrawer } from "@/components/drawer/EvidenceDrawer";
import { IntakeCard } from "@/components/intake/IntakeCard";
import { RefusalCard } from "@/components/chat/RefusalCard";
import { SessionSidebar } from "@/components/chat/SessionSidebar";
import { useChatTurn } from "@/components/chat/useChatTurn";
import {
  chatReducer, initialChatState, type ChatState, type Turn,
} from "@/lib/chatReducer";
import { RISK_ACK_KEY, RISK_ACK_TEXT } from "@/lib/constants";
import type { Citation } from "@/lib/types";

function announcementFor(turn: Turn | undefined): string {
  switch (turn?.phase) {
    case "done": return "回答已完成";
    case "refused": return "已按证据门禁拒答";
    case "needs_more_info": return "需要补充问诊信息";
    case "error": return "生成失败";
    case "interrupted": return "回答已中断";
    default: return "";
  }
}

function historyState(): unknown {
  // replaceState 必须带上 Next 写在 history entry 上的路由数据；传 null 会把它抹掉，
  // 于是地址栏与 router.state 脱钩，站内「新会话」退化成同树导航。
  return { ...(window.history.state ?? {}) };
}

export function ChatPanel({
  initialSessionId = null,
  initialTurns = [],
  initialQuestion = "",
}: {
  initialSessionId?: string | null;
  initialTurns?: Turn[];
  initialQuestion?: string;
}) {
  const [state, dispatch] = useReducer(chatReducer, {
    ...initialChatState,
    sessionId: initialSessionId,
    turns: initialTurns,
  } satisfies ChatState);
  const [activeCitation, setActiveCitation] = useState<Citation | null>(null);
  // E2-③：首次使用必须完成资质/风险确认（勾选 + 确认按钮），本地持久化。
  const [riskAcked, setRiskAcked] = useState(false);
  const [riskChecked, setRiskChecked] = useState(false);
  const [riskAckHint, setRiskAckHint] = useState(false);
  const [sidebarKey, setSidebarKey] = useState(0);
  const nextId = useRef(0);
  const refreshSessions = useCallback(() => setSidebarKey((key) => key + 1), []);
  const { run, stop } = useChatTurn(dispatch, refreshSessions);

  useEffect(() => {
    try {
      setRiskAcked(window.localStorage.getItem(RISK_ACK_KEY) === "1");
    } catch {
      // 隐私模式/禁用 storage：保持未确认态，仅本次会话内确认。
    }
  }, []);

  const sendQuestion = useCallback((
    question: string,
    options?: { intake?: boolean; display?: string },
  ) => {
    if (state.pending) return false;
    if (!riskAcked) {
      setRiskAckHint(true);
      return false;
    }
    const id = `turn-${Date.now()}-${nextId.current++}`;
    dispatch({
      type: "send", id, question,
      displayQuestion: options?.display ?? question,
      intake: options?.intake ?? false,
    });
    void run(id, question, state.sessionId, options?.intake ?? false);
    return true;
  }, [run, state.pending, state.sessionId, riskAcked]);

  useEffect(() => {
    const pathname = window.location.pathname;
    if (state.sessionId === null) {
      // 复位到「新会话」后地址栏已是 /chat：什么也不做（不写回、不刷 history）。
      if (pathname === "/chat") return;
      // 仍停在 /chat/<id>（侧栏与 router 状态脱钩的兜底）：写回 /chat。
      // 有轮次在飞时绝不改 URL，也绝不动这一轮的数据。
      if (state.pending || !/^\/chat\/[A-Za-z0-9_-]+$/.test(pathname)) return;
      window.history.replaceState(historyState(), "", "/chat");
      return;
    }
    const path = `/chat/${encodeURIComponent(state.sessionId)}`;
    if (pathname !== path) {
      window.history.replaceState(historyState(), "", path);
    }
  }, [state.pending, state.sessionId]);

  // 侧栏「新会话」的本地复位：站内跳转不会重挂载面板，reducer 会留着上一个会话的轮次
  // 与 sessionId（spec §7.7 的「新建」要求空转录 + 侧栏取消高亮）。
  const startNewSession = useCallback(() => {
    if (state.pending) return;
    dispatch({ type: "hydrate", sessionId: null, turns: [] });
    const pathname = window.location.pathname;
    if (/^\/chat\/[A-Za-z0-9_-]+$/.test(pathname)) {
      window.history.replaceState(historyState(), "", "/chat");
    }
  }, [state.pending]);

  const lastTurn = state.turns[state.turns.length - 1];
  const announcement = announcementFor(lastTurn);

  return (
    <div className="mx-auto grid max-w-7xl gap-6 px-4 py-4 md:grid-cols-[240px_1fr]">
      <SessionSidebar currentId={state.sessionId} refreshKey={sidebarKey}
        onNewSession={startNewSession} />
      <div>
        <h1 className="sr-only">对话</h1>
        <div data-testid="chat-transcript">
          {state.turns.map((turn) => (
            <div key={turn.id}>
              <MessageBubble role="user">{turn.displayQuestion}</MessageBubble>
              <MessageBubble role="assistant">
                <div className="flex flex-wrap items-center gap-2">
                  <IntentBadge intent={turn.intent} />
                  {turn.phase === "sending" && (
                    <span data-testid="sending" className="text-xs text-ink/70">正在检索本地语料…</span>
                  )}
                </div>
                {turn.progress && (
                  <RetrievalProgress progress={turn.progress} citations={turn.citations} />
                )}
                {!turn.answer && (turn.phase === "streaming"
                  || turn.phase === "interrupted"
                  || turn.phase === "error") && (
                  <p data-testid="stream-text" className="mt-2 whitespace-pre-wrap text-sm">{turn.streamText}</p>
                )}
                {turn.answer?.status === "refused" && (
                  <>
                    {/* M6 Task 6：拒答卡标题用 displayQuestion（摘要轮显示原始主诉，
                        spec §5.1）；A/F 冷拒答 followup 非空时挂显式问诊入口，
                        不点击不产生任何额外请求（spec §4.2）。 */}
                    {/* M6 终审 Important 1（裁决：隐藏，不是禁用）：skip/提交后问诊卡
                        被渲染门收起，入口必须同门撤下——留着就是点了 dispatch
                        open_intake 却什么都不发生的静默死控件；隐藏与 §4.2
                        「不点击不产生额外请求」的语义一致。 */}
                    <RefusalCard answer={turn.answer} question={turn.displayQuestion}
                      onAsk={sendQuestion}
                      onOpenIntake={turn.answer.followup.length > 0
                        && !turn.intakeSkipped && !turn.intakeSubmitted
                        ? () => dispatch({ type: "open_intake", id: turn.id })
                        : undefined} />
                    {/* M6 Task 6 修复轮 1（评审裁决 1）：skip/submit 只置 intakeSkipped/intakeSubmitted
                        而不复位 intakeOpen，故本卡必须自己收起——否则 refused 轮的表单常开，
                        「补充问诊再查」还能重复 open_intake。 */}
                    {/* M6 终审 Important 3：二次入口不禁止——spec 的非目标禁的是「自动」多轮追问，
                        用户主动从仍拒答的 intake 轮再补一轮问诊是允许路径。但 display 一律基于
                        本轮原始问题 turn.question（needs_more_info 分支同口径），不是在已带
                        「（已补充问诊）」的 displayQuestion 上再叠第二层后缀；拿不到原始主诉时
                        宁可显示摘要。 */}
                    {turn.intakeOpen && !turn.intakeSkipped && !turn.intakeSubmitted && (
                      <IntakeCard followup={turn.answer.followup}
                        initialText={turn.displayQuestion}
                        onSubmit={(summary) => {
                          dispatch({ type: "submit_intake", id: turn.id });
                          sendQuestion(summary, {
                            intake: true, display: `${turn.question}（已补充问诊）`,
                          });
                        }}
                        onSkip={() => dispatch({ type: "skip_intake", id: turn.id })} />
                    )}
                  </>
                )}
                {turn.answer?.status === "needs_more_info"
                  && !turn.intakeSkipped && !turn.intakeSubmitted && (
                  <>
                  {turn.answer.risk_notice && (
                    <p data-testid="risk-notice" role="note"
                      className="mt-2 rounded border border-amber-500/60 bg-amber-50 p-2 text-sm text-amber-900">
                      {turn.answer.risk_notice}
                    </p>
                  )}
                  <IntakeCard followup={turn.answer.followup} initialText={turn.displayQuestion}
                    onSubmit={(summary) => {
                      // 提交后清空卡片，摘要作为新的用户消息重新进入辨证链（spec §8.4）。
                      dispatch({ type: "submit_intake", id: turn.id });
                      // 摘要进服务端，原始主诉留在屏幕上（spec §5.1）；intake=true 让
                      // 服务端带原始主诉重查且不再二次追问。
                      sendQuestion(summary, {
                        intake: true, display: `${turn.question}（已补充问诊）`,
                      });
                    }}
                    onSkip={() => dispatch({ type: "skip_intake", id: turn.id })} />
                  </>
                )}
                {/* M6 Task 6 修复轮 1（评审裁决 2/3）：skip 兜底渲染（提示条 + 第二张拒答卡）
                    按 spec §4.3 只服务 needs_more_info 轮——refused 轮上面已经有自己的拒答卡，
                    再补一张就是双卡；而那句「以下辨证仅供参考」在 refused 轮下面根本没有辨证，
                    挂上去是假陈述。文案本身逐字不动。 */}
                {turn.intakeSkipped && turn.answer && turn.answer.status === "needs_more_info" && (
                  <p data-testid="intake-skip-note"
                    className="mt-2 rounded border border-dashed border-line bg-ink/5 p-2 text-xs text-ink/70">
                    基于不完整信息，以下辨证仅供参考
                  </p>
                )}
                {/* 跳过问诊且 sections 为空才退回拒答卡（spec §4.3 兜底条件）。 */}
                {turn.intakeSkipped && turn.answer && turn.answer.status === "needs_more_info"
                  && turn.answer.sections.length === 0
                  && turn.answer.candidates.length > 0 && (
                  <RefusalCard answer={turn.answer} question={turn.displayQuestion}
                    onAsk={sendQuestion} />
                )}
                {/* 单一正文块（Task 5 deferred minor 合并）：正常 answered 轮，以及跳过问诊时
                    如实渲染后端保留的本地结果（门禁未过但载荷带 sections），而不是一片空白。 */}
                {turn.answer && (turn.answer.status === "answered"
                  || (turn.intakeSkipped && turn.answer.sections.length > 0)) && (
                  <AnswerBody answer={turn.answer} onOpenCitation={setActiveCitation} />
                )}
                {/* FR-15：已落库的 assistant 回答（有 messageId）挂 👍/👎；不点击不发请求 */}
                {turn.messageId !== null && state.sessionId !== null && turn.answer
                  && (turn.phase === "done" || turn.phase === "refused"
                    || turn.phase === "needs_more_info") && (
                  <FeedbackButtons key={`${state.sessionId}-${turn.messageId}`}
                    sessionId={state.sessionId} messageId={turn.messageId}
                    initial={turn.feedback ?? null} />
                )}
                {turn.phase === "error" && (
                  <div className="mt-2 flex items-center gap-2 text-sm text-cinnabar">
                    {/* §6.3：服务端 detail.message（如 index_not_ready 的「索引尚未构建…」）
                        必须跟着静态文案一起上屏，否则错误码契约在前端被丢掉。 */}
                    生成失败{turn.error ? `：${turn.error}` : ""}
                    {/* M6 评审修复轮 1：手动重试与 useChatTurn 的自动重试同口径带上
                        turn.intake，摘要轮断线重发才不会被服务端当新主诉二次追问（spec §5.1）。 */}
                    <button type="button" onClick={() => sendQuestion(turn.question, { intake: turn.intake })}
                      className="underline">重试</button>
                  </div>
                )}
                {turn.phase === "interrupted" && (
                  <div className="mt-2 flex items-center gap-2 text-sm text-ink/70">
                    已中断
                    <button type="button" onClick={() => sendQuestion(turn.question, { intake: turn.intake })}
                      className="underline">重试</button>
                  </div>
                )}
              </MessageBubble>
            </div>
          ))}
        </div>
        {!riskAcked && (
          <section data-testid="risk-ack" aria-label="使用前资质与风险确认"
            className="mt-4 rounded border border-amber-500/60 bg-amber-50 p-3 text-sm text-amber-900">
            <h2 className="font-semibold">使用前确认（资质与风险人群提示）</h2>
            <p className="mt-1 text-xs leading-relaxed">{RISK_ACK_TEXT}</p>
            <label className="mt-2 flex items-start gap-2">
              <input type="checkbox" data-testid="risk-ack-checkbox"
                checked={riskChecked}
                onChange={(event) => {
                  setRiskChecked(event.target.checked);
                  if (event.target.checked) setRiskAckHint(false);
                }}
                className="mt-0.5" />
              <span>我已阅读并理解上述内容，仅将本系统用于学习与研究参考，不替代执业中医师面诊</span>
            </label>
            <button type="button" data-testid="risk-ack-submit" disabled={!riskChecked}
              onClick={() => {
                if (!riskChecked) { setRiskAckHint(true); return; }
                try { window.localStorage.setItem(RISK_ACK_KEY, "1"); } catch { /* 同读 */ }
                setRiskAcked(true);
              }}
              className="mt-2 rounded bg-cinnabar px-3 py-1 text-sm text-paper disabled:opacity-40">
              确认并继续
            </button>
            {riskAckHint && !riskChecked && (
              <p role="alert" className="mt-2 text-xs text-cinnabar">请先勾选确认后再提问。</p>
            )}
          </section>
        )}
        <Composer pending={state.pending} initialValue={initialQuestion}
          onSend={sendQuestion} onStop={stop} />
        <div data-testid="chat-live" role="status" aria-live="polite" className="sr-only">{announcement}</div>
        <EvidenceDrawer citation={activeCitation} onClose={() => setActiveCitation(null)} />
      </div>
    </div>
  );
}
