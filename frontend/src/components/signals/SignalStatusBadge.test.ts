import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { I18nProvider } from "@/i18n/provider";
import badgeStyles from "@/components/Badge.module.css";
import { SignalStatusBadge } from "./SignalStatusBadge";

it("keeps scan completion neutral while showing delivery success and execution problems distinctly", () => {
  for (const [status, tone] of [
    ["completed", "neutral"], ["sent", "success"], ["running", "info"],
    ["failed", "danger"], ["partial", "warning"],
  ] as const) {
    const html = renderToStaticMarkup(createElement(I18nProvider, null, createElement(SignalStatusBadge, { status })));
    expect(html).toContain(`class="${badgeStyles.badge} ${badgeStyles[tone]} `);
  }
});
