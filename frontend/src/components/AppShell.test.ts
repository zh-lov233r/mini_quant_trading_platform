import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { FrontendBuild } from "./AppShell";

it("shows the running browser build only when Pages Router has provided it", () => {
  const render = () => renderToStaticMarkup(createElement(FrontendBuild, { label: "Frontend build" }));
  expect(render()).toBe("");
  try {
    vi.stubGlobal("window", { __NEXT_DATA__: { buildId: "abc12345-long-full-id" } });
    expect(render()).toContain('title="abc12345-long-full-id"');
    expect(render()).toContain("Frontend build <code>abc12345</code>");
  } finally {
    vi.unstubAllGlobals();
  }
});
