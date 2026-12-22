"""HTTP 压测基线（NFR-1 / NFR-2）。

用法（先起服务，例如 DATABASE_URL=...zhongyi_e2e uvicorn --factory app.main:create_app --port 8010）：
    .venv/bin/python scripts/bench_http.py --base http://127.0.0.1:8010 \\
        --search-n 200 --chat-n 20

口径：
- search：从 evals/retrieval_gold.jsonl 循环取真实查询，POST /api/search {query, top:10}，顺序单客户端；
- chat_stream：POST /api/chat/stream（SSE），测「首事件」（第一个 event: meta）与「完整回答」（收到 event: done）；
  每个问题新开一个会话（session_id 不传）。
输出 JSON 摘要（p50/p95/p99/max，毫秒）。
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import httpx

GOLD = Path(__file__).resolve().parents[1] / "evals" / "retrieval_gold.jsonl"
CHAT_QUESTIONS = [
    "桂枝汤",
    "小柴胡汤",
    "咳嗽气喘痰白不能平躺",
    "发烧怕冷头痛颈项强急脉浮按什么穴",
    "乳腺癌靶向药有哪些",          # 拒答路径
    "量子针灸能治癌症吗",          # 拒答路径
    "五苓散",
    "真武汤",
]


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    idx = max(0, math.ceil(p / 100 * len(ordered)) - 1)
    return ordered[idx]


def summarize(ms: list[float]) -> dict:
    return {"n": len(ms), "p50": round(pct(ms, 50), 1), "p95": round(pct(ms, 95), 1),
            "p99": round(pct(ms, 99), 1), "max": round(max(ms), 1)}


def load_queries() -> list[str]:
    rows = [json.loads(line) for line in GOLD.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r["query"] for r in rows]


def bench_search(base: str, n: int) -> dict:
    queries = load_queries()
    lat: list[float] = []
    with httpx.Client(base_url=base, timeout=60.0) as client:
        for i in range(n):
            q = queries[i % len(queries)]
            t0 = time.perf_counter()
            resp = client.post("/api/search", json={"query": q, "top": 10})
            lat.append((time.perf_counter() - t0) * 1000)
            resp.raise_for_status()
    return summarize(lat)


def bench_chat_stream(base: str, n: int) -> dict:
    first: list[float] = []
    total: list[float] = []
    with httpx.Client(base_url=base, timeout=120.0) as client:
        for i in range(n):
            q = CHAT_QUESTIONS[i % len(CHAT_QUESTIONS)]
            t0 = time.perf_counter()
            t_first = None
            with client.stream("POST", "/api/chat/stream", json={"question": q}) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if t_first is None and line.startswith("event:"):
                        t_first = (time.perf_counter() - t0) * 1000
                total.append((time.perf_counter() - t0) * 1000)
            if t_first is not None:
                first.append(t_first)
    return {"first_event": summarize(first), "total": summarize(total)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8010")
    ap.add_argument("--search-n", type=int, default=200)
    ap.add_argument("--chat-n", type=int, default=16)
    args = ap.parse_args()

    out = {"base": args.base, "search": bench_search(args.base, args.search_n),
           "chat_stream": bench_chat_stream(args.base, args.chat_n)}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())