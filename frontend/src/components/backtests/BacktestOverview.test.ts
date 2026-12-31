import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { MESSAGES } from "@/i18n";
import { useI18n } from "@/i18n/provider";
import type { BacktestSummaryOut } from "@/types/backtest";
import BacktestOverview from "./BacktestOverview";

vi.mock("@/i18n/provider", () => ({ useI18n: vi.fn() }));

const summary: BacktestSummaryOut = {
  strategy_params: {},
  research_context: null,
  event_risk: null,
  id: "summary-without-equity-data",
  market: "CN",
  strategy_id: "strategy-1",
  strategy_name: "Summary Strategy",
  strategy_version: 1,
  mode: "backtest",
  status: "completed",
  persist_level: "full",
  available_details: ["equity", "transactions"],
  summary_metrics: {},
  transaction_count: 2,
  initial_cash: 100000,
  final_equity: 110000,
  latest_snapshot: { ts: "2026-07-31T00:00:00Z", equity: 110000, cash: 25000, drawdown: .03 },
};

it.each(["zh-CN", "en-US"] as const)("keeps metrics visible with separate collapsed run details and snapshot in %s", (locale) => {
  vi.mocked(useI18n).mockReturnValue({ locale, messages: MESSAGES[locale], setLocale: vi.fn(), t: vi.fn() });
  const metrics = [
    { label: locale === "zh-CN" ? "总收益" : "Total Return", value: "10.00%" },
    { label: locale === "zh-CN" ? "最大回撤" : "Max Drawdown", value: "3.00%" },
    { label: locale === "zh-CN" ? "信号数" : "Signals", value: "5" },
    { label: locale === "zh-CN" ? "交易数" : "Transactions", value: "2" },
  ];
  const html = renderToStaticMarkup(createElement(BacktestOverview, { run: summary, metrics }));
  expect(html).toContain(locale === "zh-CN" ? "回测概览" : "Backtest Overview");
  expect(html).toContain(summary.id);
  expect(html).toContain("110,000");
  expect(html).toContain("10.00%");
  expect(html.match(/<article\b/g)).toHaveLength(4);
  for (const metric of metrics) {
    expect(html).toContain(metric.label);
    expect(html).toContain(metric.value);
  }
  expect(html).not.toContain("<button");
  expect(html).toContain(`<summary>${locale === "zh-CN" ? "回测详情" : "Run Details"}</summary>`);
  expect(html).toContain(`<summary>${locale === "zh-CN" ? "最新快照" : "Latest Snapshot"}</summary>`);
  expect(html.match(/<details\b/g)).toHaveLength(2);
  expect(html.indexOf("</article>")).toBeLessThan(html.indexOf("<details"));
  const details = html.slice(html.indexOf("<details"), html.indexOf("</details>"));
  for (const label of locale === "zh-CN"
    ? ["Run ID", "策略", "区间", "股票组合", "初始资金", "期末权益", "完成时间", "总耗时"]
    : ["Run ID", "Strategy", "Window", "Basket", "Initial Cash", "Final Equity", "Completed At", "Runtime"]) {
    expect(details).toContain(label);
  }
  expect(details).toContain(summary.status);
  expect(details).toContain(`v${summary.strategy_version}`);
  expect(html).not.toMatch(/<details[^>]*\sopen(?:[\s=>])/);
});

it("omits an unavailable snapshot while keeping summary and error information", () => {
  vi.mocked(useI18n).mockReturnValue({ locale: "en-US", messages: MESSAGES["en-US"], setLocale: vi.fn(), t: vi.fn() });
  const html = renderToStaticMarkup(createElement(BacktestOverview, {
    run: { ...summary, latest_snapshot: null, error_message: "Details unavailable" },
    metrics: [],
  }));
  expect(html.match(/<details\b/g)).toHaveLength(1);
  expect(html).toContain("<summary>Run Details</summary>");
  expect(html).not.toContain("Latest Snapshot");
  expect(html).toContain(summary.id);
  expect(html).toContain("Details unavailable");
});
