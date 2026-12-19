import { afterEach, expect, it, vi } from "vitest";
import { chartColorWithAlpha, readChartTheme } from "./chartTheme";
import { chartColors } from "./chartModels";

afterEach(() => vi.unstubAllGlobals());

it("resolves and caches CSS palette references before passing colors to canvas", () => {
  const getPropertyValue = vi.fn((name: string) => name === "--chart-buy" ? " #34d399 " : "");
  vi.stubGlobal("getComputedStyle", () => ({ getPropertyValue }));
  const theme = readChartTheme({} as HTMLElement);
  getPropertyValue.mockClear();
  expect(theme.resolveColor(chartColors.buy)).toBe("#34d399");
  expect(theme.resolveColor(chartColors.buy)).toBe("#34d399");
  expect(getPropertyValue).toHaveBeenCalledTimes(1);
  expect(theme.resolveColor("#abcdef")).toBe("#abcdef");
  expect(chartColorWithAlpha(theme.resolveColor(chartColors.buy), 0.32)).toBe("rgba(52, 211, 153, 0.32)");
  expect(() => theme.resolveColor("var(--missing)")).toThrow("Missing chart color");
  expect(() => chartColorWithAlpha(chartColors.buy, 0.3)).toThrow("Expected resolved chart hex color");
});
