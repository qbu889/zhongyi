import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useLatestRequest } from "@/lib/useLatestRequest";

describe("useLatestRequest (issue #11)", () => {
  it("begin 自增取令牌，只有最新令牌 isLatest=true；重新挂载从零开始", () => {
    const { result, unmount } = renderHook(() => useLatestRequest());
    let first = 0;
    let second = 0;
    act(() => { first = result.current.begin(); });
    act(() => { second = result.current.begin(); });
    expect(second).toBeGreaterThan(first);
    expect(result.current.isLatest(first)).toBe(false);
    expect(result.current.isLatest(second)).toBe(true);
    unmount();

    const fresh = renderHook(() => useLatestRequest());
    expect(fresh.result.current.isLatest(second)).toBe(false);   // 实例隔离
    expect(fresh.result.current.begin()).toBe(1);
  });
});
