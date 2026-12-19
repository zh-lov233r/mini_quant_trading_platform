import type { Plan, PlanInput, ScanInput } from "@/types/signals";
import type { StrategyOut } from "@/types/strategy";

export function signalRecipients(value: string): string[] {
  return [...new Set(value.split(",").map(email => email.trim()).filter(Boolean))];
}
export function switchSignalSelection(selected: string[], strategies: Pick<StrategyOut, "id" | "strategy_key" | "is_current">[], followCurrent: boolean): string[] {
  return [...new Set(selected.map(key => followCurrent
    ? strategies.find(strategy => strategy.id === key)?.strategy_key ?? key
    : strategies.find(strategy => strategy.is_current && strategy.strategy_key === key)?.id ?? key))];
}

export interface SignalForm {
  name: string; market: "US" | "CN"; universe: "market" | "basket"; basket: string;
  policy: "fixed" | "current"; selected: string[]; session: string;
  language: "zh-CN" | "en-US"; recipients: string; retention: number; enabled: boolean;
}
export function newSignalForm(language: SignalForm["language"]): SignalForm {
  return { name: "", market: "US", universe: "market", basket: "", policy: "current", selected: [], session: "", language, recipients: "", retention: 20, enabled: false };
}
export function editSignalForm(plan: Plan): SignalForm {
  return { name: plan.name, market: plan.market, universe: plan.universe_mode, basket: plan.basket_id ?? "", policy: plan.version_policy,
    selected: plan.version_policy === "current" ? plan.strategy_keys : plan.strategies.flatMap(s => s.strategy_id ? [s.strategy_id] : []),
    session: "", language: plan.language, recipients: plan.recipients.join(", "), retention: plan.retention_sessions, enabled: plan.enabled };
}
export function signalScanInput(form: SignalForm): ScanInput {
  return { name: form.name, market: form.market, universe_mode: form.universe, basket_id: form.universe === "basket" ? form.basket : null, strategy_ids: form.selected, session_date: form.session || null };
}
export function signalPlanInput(form: SignalForm): PlanInput {
  return { ...signalScanInput(form), session_date: null, version_policy: form.policy,
    strategy_ids: form.policy === "fixed" ? form.selected : [], strategy_keys: form.policy === "current" ? form.selected : [],
    language: form.language, recipients: signalRecipients(form.recipients), retention_sessions: form.retention, enabled: form.enabled };
}
