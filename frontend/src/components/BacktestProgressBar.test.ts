import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import BacktestProgressBar from "./BacktestProgressBar";
import type { BacktestProgressPhase } from "@/types/backtest";

it('labels preparation without inventing a denominator', () => {
  const html = renderToStaticMarkup(createElement(BacktestProgressBar, {
    progress: {phase:'preparing', preparing_stage:'input_loading', percent:0, attempt:1, max_attempts:1, updated_at:'2026-10-04T00:00:00Z'},
    isZh:true,
  }));
  expect(html).toContain('读取行情与特征');
  expect(html).toContain('进行中');
  expect(html).not.toContain('aria-valuenow');
  expect(html).not.toContain('0.0%');
});

it.each<BacktestProgressPhase>(["running", "completed", "failed", "cancelled"])(
  "preserves the actual percentage and exposes %s for motion styling",
  (phase) => {
    const html = renderToStaticMarkup(createElement(BacktestProgressBar, {
      progress: { phase, percent: 42.6, completed_days: 20, total_days: 100, attempt: 1, max_attempts: 3, updated_at: "2026-09-03T00:00:00Z" },
      isZh: false,
    }));
    expect(html).toContain('aria-valuenow="42.6"');
    expect(html).toContain('width:42.6%');
    expect(html).toContain('42.6%');
    expect(html).toContain(`data-phase="${phase}"`);
  },
);

it('does not treat the currently read chunk as the full running denominator', () => {
  const html = renderToStaticMarkup(createElement(BacktestProgressBar, {
    progress: {phase:'running', percent:37.5, completed_days:111, total_days:null, attempt:1, max_attempts:1, updated_at:'2026-10-04T00:00:00Z'},
    isZh:true, showDetails:true,
  }));
  expect(html).toContain('进行中');
  expect(html).toContain('已处理 111 个交易日，总数待确认');
  expect(html).not.toContain('aria-valuenow');
  expect(html).not.toContain('尚未开始');
});
