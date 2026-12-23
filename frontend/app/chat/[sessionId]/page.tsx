import { notFound } from "next/navigation";

import { ChatPanel } from "@/components/chat/ChatPanel";
import { ApiError, serverGet } from "@/lib/api";
import { historyToTurns } from "@/lib/history";
import type { ChatHistory } from "@/lib/types";

export default async function SessionPage({
  params,
}: {
  params: Promise<{ sessionId: string }>;
}) {
  const { sessionId } = await params;
  // E2-①：会话对外只有随机 token（capability URL），不是可枚举数字 id。
  // 先做格式白名单，畸形/旧的数字链接一律 notFound()，不把任意字符串打到后端。
  const token = /^[A-Za-z0-9_-]{16,64}$/.test(sessionId) ? sessionId : null;
  if (!token) notFound();

  let history: ChatHistory;
  try {
    history = await serverGet<ChatHistory>(`/api/chat/${encodeURIComponent(token)}`);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) notFound();
    throw error;
  }

  // 服务端把已存答案重放为完整轮次，绝不重新提问（spec §7.7）。
  return (
    <ChatPanel initialSessionId={token} initialTurns={historyToTurns(history.messages)} />
  );
}
