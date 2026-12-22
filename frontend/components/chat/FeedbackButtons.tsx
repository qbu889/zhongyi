"use client";

import { useState } from "react";

import { sendFeedback, type FeedbackVote } from "@/lib/api";
import type { FeedbackInfo } from "@/lib/types";

/**
 * FR-15：一条 assistant 回答的 👍/👎（+可选一句话原因）。
 * - 点 👍 立即提交（并清掉旧原因）；点 👎 立即提交并展开原因输入，提交原因走同一接口 upsert；
 * - 再次点击即改判；不点击不发任何请求；
 * - 失败时保留上一次已成功的状态并提示可重试。
 */
export function FeedbackButtons({
  sessionId,
  messageId,
  initial = null,
}: {
  sessionId: number;
  messageId: number;
  initial?: FeedbackInfo | null;
}) {
  const initialVote: FeedbackVote | null =
    initial && (initial.vote === "up" || initial.vote === "down") ? initial.vote : null;
  const [vote, setVote] = useState<FeedbackVote | null>(initialVote);
  const [reason, setReason] = useState(initial?.reason ?? "");
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [saved, setSaved] = useState(false);

  async function submit(next: FeedbackVote, nextReason: string) {
    setBusy(true);
    setError(false);
    try {
      await sendFeedback(sessionId, messageId, next, nextReason.trim() || undefined);
      setVote(next);
      setReason(next === "down" ? nextReason.trim() : "");
      setEditing(next === "down");
      setSaved(true);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  const base = "rounded-full border px-2.5 py-1 transition disabled:opacity-50";
  const on = "border-cinnabar bg-cinnabar/10 text-cinnabar";
  const off = "border-line text-ink/70 hover:border-ink/40";

  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 text-xs" data-testid="feedback-buttons">
      <span className="text-ink/70">这条回答有帮助吗？</span>
      <button type="button" data-testid="feedback-up" aria-pressed={vote === "up"}
        disabled={busy} onClick={() => submit("up", "")}
        className={`${base} ${vote === "up" ? on : off}`}>
        👍 有用
      </button>
      <button type="button" data-testid="feedback-down" aria-pressed={vote === "down"}
        disabled={busy} onClick={() => submit("down", reason)}
        className={`${base} ${vote === "down" ? on : off}`}>
        👎 没帮上
      </button>
      {saved && !error && (
        <span data-testid="feedback-saved" className="text-ink/70">已记录，谢谢</span>
      )}
      {error && (
        <span data-testid="feedback-error" role="alert" className="text-cinnabar">
          提交失败，请再点一次
        </span>
      )}
      {editing && vote === "down" && (
        <div className="mt-1 flex w-full items-center gap-2">
          <input data-testid="feedback-reason" value={reason} maxLength={500}
            onChange={(event) => setReason(event.target.value)}
            placeholder="哪里不对？（可选，一句话）"
            className="min-w-0 flex-1 rounded border border-line bg-transparent px-2 py-1 placeholder:text-ink/70" />
          <button type="button" data-testid="feedback-reason-submit" disabled={busy}
            onClick={() => submit("down", reason)} className="shrink-0 underline">
            提交原因
          </button>
        </div>
      )}
    </div>
  );
}