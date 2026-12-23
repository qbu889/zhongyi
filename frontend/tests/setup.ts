import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach } from "vitest";

import { server } from "./msw/server";

// jsdom 未实现 ResizeObserver，Radix Tooltip（react-use-size）在挂载时依赖它。
// 仅在测试环境打桩，生产行为不受影响。
if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
}

beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
// E2-③ 使用前资质确认：既有交互用例默认视为已确认；专项用例自行 clear 后验证门禁。
beforeEach(() => {
  window.localStorage.setItem("zhongyi_risk_ack_v1", "1");
});
afterEach(() => {
  cleanup();
  server.resetHandlers();
});
afterAll(() => server.close());
