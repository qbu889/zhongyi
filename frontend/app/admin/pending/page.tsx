"use client";

import { useCallback, useEffect, useState } from "react";

import { AdminShell, useAdminReauth } from "@/components/admin/AdminShell";
import { PendingTable } from "@/components/admin/PendingTable";
import {
  PENDING_PATH, adminErrorLabel, adminGet, isAdminUnauthorized, type PendingList,
} from "@/lib/admin";
import { useLatestRequest } from "@/lib/useLatestRequest";

const REASONS = ["", "no_formula_name", "multi_name_row", "no_composition", "pair_without_composition"];
/** 指针 §5：`GET /api/admin/pending` 缺省只回 `decision=pending` 的行，显式传值按该值过滤。
 * 本页只发这里列出的具体值，永不发空串（"看已判定"是一条条判定值看，不是把全表捞回来）。 */
const PAGE_LIMIT = 200;

const DECISIONS = [
  { value: "pending", label: "待审（pending）" },
  { value: "merged", label: "已归并（merged）" },
  { value: "confirmed_new", label: "已确认独立方（confirmed_new）" },
  { value: "noise", label: "已判噪声（noise）" },
];

export default function AdminPendingPage() {
  return (
    <AdminShell title="候选方名审核" path="/admin/pending">
      <PendingBody />
    </AdminShell>
  );
}

function PendingBody() {
  const reprobe = useAdminReauth();
  const [reason, setReason] = useState("");
  const [decision, setDecision] = useState("pending");
  const [data, setData] = useState<PendingList | null>(null);
  const [error, setError] = useState("");
  const [nonce, setNonce] = useState(0);
  // issue #12：分页游标。后端 limit 上限 200，超出的行用上一页/下一页翻（offset 回显在响应里）。
  const [offset, setOffset] = useState(0);
  /** 修复轮 3：陈旧响应守卫（自增序号制，不选 AbortController——理由记在 task-15-report.md「修复轮 3」）。
   *
   * 缺陷本体：`load()` 每次先 `setData(null)`（收起上一屏的行），PendingTable 随之整棵卸载，而上一张
   * 列表的 GET 还在途。真实网络下那条旧 GET（`decision=pending` 全量 63 行、limit=200）常常比新筛选的
   * 小响应**晚 15–21ms** 落地，`.then(setData)` 不分先后、后到者赢 ⇒ 筛选框停在「已归并」、屏上却是
   * 待审队列，且这个覆盖是持久的（e2e #35「归并即时生效」间歇翻红的根因即此）。维护者看到的就是
   * "数据不见了"，所以这是产品缺陷，不该由 e2e 的等待策略长期掩盖。
   *
   * 修法：发出请求前取一个自增序号，响应落地（成功或失败）时先比对"这还是最新那次请求吗"，
   * 不是就整条丢弃。两个入口——筛选变更（decision/reason → 新的 load）与 `onChanged()` 触发的
   * nonce 重取——都汇聚到本函数，所以一处守卫同时管住。
   * 不用 `setTimeout`/固定延时去"等旧请求过去"：那只是把一种竞态换成另一种竞态。 */
  const { begin, isLatest } = useLatestRequest();
  const load = useCallback(() => {
    const current = begin();
    setError("");
    // 换筛选/重新加载时先收起上一屏的行：加载中、失败、空、有数据是四面，不同时出现。
    setData(null);
    const params = new URLSearchParams({ decision });
    if (reason) params.set("reason", reason);
    // F-3（规格 §9:123 截断面）：显式要 `limit=200`（端点钳制到 [1,200] 并回显，admin.py:130-139 /
    // list_pending 的 max 常量），让 pending 队列一次就装得下当前全量（真实基线 64 行、单原因筛选仍 >50）。
    // 缺省 limit=50 时「请用筛选缩小范围」是给不到剩余行的建议；真超过 200 时的分页 UI 登记 T16。
    params.set("limit", String(PAGE_LIMIT));
    if (offset > 0) params.set("offset", String(offset));
    adminGet<PendingList>(`${PENDING_PATH}?${params.toString()}`)
      .then((payload) => {
        // 陈旧响应丢弃：晚到的旧筛选结果不许覆盖最新一次的视图。
        if (!isLatest(current)) return;
        setData(payload);
      })
      .catch((caught: unknown) => {
        if (!isLatest(current)) return;
        // 指针 §1/§4：数据端点 401 = 会话过期，交回 AdminShell 重新探针，不查标签表。
        if (isAdminUnauthorized(caught)) { reprobe(); return; }
        setError(adminErrorLabel(caught));
      });
  }, [decision, reason, offset, reprobe, begin, isLatest]);
  useEffect(load, [load, nonce]);

  return (
    <>
      <div className="flex flex-wrap gap-3">
        <div>
          <label className="block text-sm" htmlFor="pending-decision">按判定筛选</label>
          <select id="pending-decision" value={decision}
            onChange={(event) => { setDecision(event.target.value); setOffset(0); }}
            className="mt-1 w-full max-w-xs rounded border border-line bg-paper px-2 py-1">
            {DECISIONS.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
          </select>
        </div>
        <div>
          <label className="block text-sm" htmlFor="pending-reason">按原因筛选</label>
          <select id="pending-reason" value={reason}
            onChange={(event) => { setReason(event.target.value); setOffset(0); }}
            className="mt-1 w-full max-w-xs rounded border border-line bg-paper px-2 py-1">
            {REASONS.map((value) => <option key={value || "all"} value={value}>{value || "全部"}</option>)}
          </select>
        </div>
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-cinnabar">队列加载失败：{error}
          <button type="button" onClick={load} className="ml-2 underline">重试</button></p>
      )}
      {!error && !data && <p role="status" className="mt-3 text-sm text-ink/70">读取候选队列…</p>}
      {!error && data && (data.items.length === 0
        ? <p className="mt-2 text-sm text-ink/70">{data.offset > 0 ? "本页没有更多候选行，请回上一页。" : "该筛选下没有候选行。"}</p>
        : <>
          {/* limit 由后端钳制到 [1,200] 并回显实际生效值；本屏装不下整条队列时说明白截断，
            * 并用下方分页翻看余量（issue #12：不再只丢一句「请用筛选缩小范围」）。 */}
          {data.items.length < data.total && (
            <p className="mt-2 text-xs text-ink/70">后端 limit 上限 200：共 {data.total} 条，此屏载入前 {data.items.length} 条（limit {data.limit}）。</p>
          )}
          <div className="mt-2 overflow-x-auto">
            <PendingTable items={data.items} total={data.total}
              onChanged={() => setNonce((n) => n + 1)} />
          </div>
          {data.total > data.limit && (
            <nav aria-label="候选队列分页" className="mt-2 flex flex-wrap items-center gap-3 text-sm">
              <button type="button" disabled={data.offset <= 0}
                onClick={() => setOffset(Math.max(0, data.offset - data.limit))}
                className="rounded border border-line px-3 py-1 disabled:opacity-50">上一页</button>
              <span className="text-ink/70">
                第 {data.offset + 1}–{data.offset + data.items.length} 条 / 共 {data.total} 条
              </span>
              <button type="button" disabled={data.offset + data.limit >= data.total}
                onClick={() => setOffset(data.offset + data.limit)}
                className="rounded border border-line px-3 py-1 disabled:opacity-50">下一页</button>
            </nav>
          )}
        </>)}
    </>
  );
}
