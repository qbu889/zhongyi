import type {
  ChatHistory,
  ChatResponse,
  EvidenceRef,
  RawSearchResponse,
  SearchResponse,
  SessionListResponse,
} from "./types";

const SERVER_BASE = process.env.BACKEND_ORIGIN ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(public code: string, message: string, public status: number) {
    super(message);
    this.name = "ApiError";
  }
}

export async function parseApiError(res: Response): Promise<ApiError> {
  let code = "http_error";
  let message = `HTTP ${res.status}`;
  try {
    const body = (await res.json()) as { detail?: { code?: string; message?: string } };
    code = body.detail?.code ?? code;
    message = body.detail?.message ?? message;
  } catch {
    // 非 JSON 错误体保持默认文案
  }
  return new ApiError(code, message, res.status);
}

export async function serverGet<T>(path: string): Promise<T> {
  const res = await fetch(`${SERVER_BASE}${path}`, { cache: "no-store" });
  if (!res.ok) throw await parseApiError(res);
  return (await res.json()) as T;
}

export async function apiGet<T>(path: string): Promise<T> {
  const res = await fetch(path, { cache: "no-store" });
  if (!res.ok) throw await parseApiError(res);
  return (await res.json()) as T;
}

export async function apiPost<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw await parseApiError(res);
  return (await res.json()) as T;
}

export async function getSessions(limit = 50): Promise<SessionListResponse> {
  return apiGet(`/api/chat/sessions?limit=${limit}`);
}

export async function getHistory(sessionId: string): Promise<ChatHistory> {
  return apiGet(`/api/chat/${encodeURIComponent(sessionId)}`);
}

export async function deleteSession(sessionId: string): Promise<void> {
  const res = await fetch(`/api/chat/${encodeURIComponent(sessionId)}`, { method: "DELETE" });
  if (!res.ok) throw await parseApiError(res);
}

export async function getEvidence(refType: string, refId: number): Promise<EvidenceRef> {
  return apiGet(`/api/evidence/${refType}:${refId}`);
}

export async function search(query: string, kinds: string[] = [], top = 8): Promise<SearchResponse> {
  // 后端 SearchRequest 的字段是单数 `kind`
  return apiPost("/api/search", { query, kind: kinds.length ? kinds : null, top });
}

/** FR-14 原文兜底检索（text/*.txt）；结果只进抽屉，不进对话正文。 */
export async function searchRawText(query: string, limit = 10): Promise<RawSearchResponse> {
  return apiGet(`/api/raw/search?q=${encodeURIComponent(query)}&limit=${limit}`);
}

export async function createChat(payload: {
  question: string;
  session_id?: number | null;
}): Promise<ChatResponse> {
  return apiPost("/api/chat", payload);
}

/** FR-15：对一条 assistant 回答投 👍/👎（可选一句话原因）；同消息重复提交为改判。 */
export type FeedbackVote = "up" | "down";

export async function sendFeedback(
  sessionId: string,
  messageId: number,
  vote: FeedbackVote,
  reason?: string,
): Promise<{ message_id: number; vote: FeedbackVote; reason: string | null }> {
  return apiPost(`/api/chat/${encodeURIComponent(sessionId)}/messages/${messageId}/feedback`, { vote, reason });
}
