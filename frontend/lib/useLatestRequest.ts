"use client";

import { useCallback, useMemo, useRef } from "react";

/**
 * 陈旧响应守卫（issue #11）：把 `/admin/pending` 与 `/admin/logs` 各写一份的「自增序号」
 * 收成一处。发请求前 `begin()` 取令牌，响应落地（成功或失败）先 `isLatest(token)` 判定，
 * 不是最新那次就整条丢弃。
 *
 * 不用 `AbortController`、不用 `setTimeout`/固定延时（同一份裁决，理由见
 * docs/M4-裁决与遗留清单.md 与 task-15-report.md「修复轮 3」）：前者在响应已到达时
 * 无意义，后者只是把一种竞态换成另一种竞态。
 */
export function useLatestRequest(): { begin: () => number; isLatest: (token: number) => boolean } {
  const generation = useRef(0);
  const begin = useCallback(() => {
    generation.current += 1;
    return generation.current;
  }, []);
  const isLatest = useCallback((token: number) => token === generation.current, []);
  // 返回值本身必须引用稳定：调用方会把它放进 useCallback/useEffect 依赖
  return useMemo(() => ({ begin, isLatest }), [begin, isLatest]);
}