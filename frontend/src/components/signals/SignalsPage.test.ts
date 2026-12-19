import { createElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/i18n/provider", () => ({ useI18n: () => ({ locale: "en-US" }) }));
vi.mock("@/components/AppShell", () => ({ default: ({ children }: { children: ReactNode }) => createElement("main", null, children) }));
import SignalsPage from "@/pages/signals";

describe("signal center page", () => {
  it("defaults to manual scans and exposes an unchecked scheduling control", () => {
    const markup = renderToStaticMarkup(createElement(SignalsPage));
    expect(markup).toContain("Manual scan");
    expect(markup).toContain("Create scheduled task");
    expect(markup).not.toContain('type="checkbox" checked');
    expect(markup).toContain("Start scan");
    expect(markup).toContain("Strategy type");
    expect(markup).toContain("All ordinary shares");
    expect(markup).not.toContain('value="20"');
    expect(markup).toContain("Signal reports");
    expect(markup).not.toContain(">Scans<");
    expect(markup).not.toContain("Generate report");
  });
});
