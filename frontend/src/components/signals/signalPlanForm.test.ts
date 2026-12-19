import { describe, expect, it } from "vitest";
import { editSignalForm, newSignalForm, signalPlanInput, signalScanInput, switchSignalSelection, signalRecipients } from "./signalPlanForm";
import type { Plan } from "@/types/signals";
const fixedPlan: Plan = { id: "plan", name: "Existing", market: "US", universe_mode: "basket", basket_id: "basket", version_policy: "fixed", strategy_keys: [], strategies: [{ strategy_id: "version-1", strategy_key: "family", name: "Older version", strategy_type: "trend", version: 1 }], recipients: ["a@example.com"], retention_sessions: 3, language: "en-US", enabled: true, runtime_status: "waiting_data", runtime_reason: null, last_scan_id: null, last_session_date: null };
describe("daily signal configuration", () => {
  it("deduplicates trimmed recipient addresses without changing case semantics", () => {
    expect(signalRecipients(" saved@example.com, new@example.com,,saved@example.com , New@example.com "))
      .toEqual(["saved@example.com", "new@example.com", "New@example.com"]);
  });
  it("switches between frozen versions and current families while retaining unavailable selections", () => {
    const rows = [{ id: "v1", strategy_key: "family", is_current: false }, { id: "v2", strategy_key: "family", is_current: true }];
    expect(switchSignalSelection(["v1", "v2", "missing"], rows, true)).toEqual(["family", "missing"]);
    expect(switchSignalSelection(["family", "missing"], rows, false)).toEqual(["v2", "missing"]);
  });
  it("defaults to market/current/20 and sends family keys only", () => {
    const form = { ...newSignalForm("zh-CN"), name: "Daily", selected: ["family"], basket: "unused" };
    expect(signalPlanInput(form)).toEqual({ name: "Daily", market: "US", universe_mode: "market", basket_id: null, version_policy: "current", strategy_ids: [], strategy_keys: ["family"], session_date: null, language: "zh-CN", recipients: [], retention_sessions: 20, enabled: false });
  });
  it("preserves existing basket and fixed versions when renaming", () => {
    const form = { ...editSignalForm(fixedPlan), name: "Renamed" };
    expect(signalPlanInput(form)).toMatchObject({ name: "Renamed", universe_mode: "basket", basket_id: "basket", version_policy: "fixed", strategy_ids: ["version-1"], strategy_keys: [], retention_sessions: 3, enabled: true });
  });
  it("retains unavailable current family identity so edits do not silently remove it", () => {
    const plan = { ...fixedPlan, universe_mode: "market" as const, basket_id: null, version_policy: "current" as const, strategy_keys: ["missing-family"], strategies: [{ name: "missing-family", strategy_key: "missing-family" }] };
    expect(signalPlanInput(editSignalForm(plan)).strategy_keys).toEqual(["missing-family"]);
  });
  it("manual scans freeze selected strategy ids and the requested date", () => {
    expect(signalScanInput({ ...newSignalForm("en-US"), selected: ["version-2"], session: "2026-10-16" })).toMatchObject({ strategy_ids: ["version-2"], session_date: "2026-10-16", universe_mode: "market", basket_id: null });
  });
});
