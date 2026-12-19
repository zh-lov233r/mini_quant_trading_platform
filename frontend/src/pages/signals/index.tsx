import { useWorkspaceActive } from "@/components/workspace/WorkspaceTabContext";
import { Button } from "@/components/workspace/Button";
import Link from "@/components/workspace/WorkspaceLink";
import { useCallback, useEffect, useRef, useState } from "react";
import AppShell from "@/components/AppShell";
import { SignalStatusBadge } from "@/components/signals/SignalStatusBadge";
import { SignalStrategyChoiceCard } from "@/components/signals/SignalStrategyChoiceCard";
import { SignalRecipients } from "@/components/signals/SignalRecipients";
import { StrategyInstanceLabel } from "@/components/signals/StrategyInstanceLabel";
import { newSignalForm, editSignalForm, signalPlanInput, signalScanInput, switchSignalSelection, type SignalForm } from "@/components/signals/signalPlanForm";
import { SearchableSelect } from "@/components/workspace/SearchableSelect";
import { SelectControl } from "@/components/workspace/SelectControl";
import { useI18n } from "@/i18n/provider";
import { signalMessages } from "@/i18n/messages/signals";
import { listStrategies, getStrategyCatalog } from "@/api/strategies";
import { listStockBaskets } from "@/api/stock-baskets";
import * as api from "@/api/signals";
import type { Plan, Report, Page } from "@/types/signals";
import type { StrategyOut } from "@/types/strategy";
import { getStrategyCategoryPresentation } from "@/utils/strategy";
import styles from "@/components/signals/Signals.module.css";

export default function SignalsPage() {
  const workspaceActive = useWorkspaceActive();
  const { locale } = useI18n(); const t = signalMessages[locale];
  const [strategies, setStrategies] = useState<StrategyOut[]>([]);
  const [supported, setSupported] = useState<string[]>([]);
  const [baskets, setBaskets] = useState<{ id: string; name: string }[]>([]);
  const [form, setForm] = useState(() => newSignalForm(locale));
  const [scheduled, setScheduled] = useState(false); const [editing, setEditing] = useState<string>();
  const [strategyType, setStrategyType] = useState("all");
  const [plans, setPlans] = useState<Plan[]>([]); const [reports, setReports] = useState<Page<Report>>({ items: [], total: 0 });
  const [latest, setLatest] = useState<{ US: Report | null; CN: Report | null }>({ US: null, CN: null });
  const [reportOffset, setReportOffset] = useState(0); const [reportMarket, setReportMarket] = useState("");
  const [reportDate, setReportDate] = useState(""); const [reportPlan, setReportPlan] = useState("");
  const [error, setError] = useState(""); const [busy, setBusy] = useState(false); const [notice, setNotice] = useState("");
  const generation = useRef(0);
  const invalidateRequests = useCallback(() => { generation.current++; }, []);
  const update = (value: Partial<SignalForm>) => setForm(old => ({ ...old, ...value }));
  const refresh = useCallback(async () => {
    const ticket = ++generation.current;
    const [p, r, us, cn] = await Promise.all([api.listSignalPlans(), api.listSignalReports({ offset: reportOffset, market: reportMarket, session_date: reportDate, plan_id: reportPlan }), api.listSignalReports({ market: "US", limit: 1, available: true }), api.listSignalReports({ market: "CN", limit: 1, available: true })]);
    if (ticket !== generation.current) return;
    setPlans(p.items); setReports(r); setLatest({ US: us.items[0] ?? null, CN: cn.items[0] ?? null }); setError("");
  }, [reportOffset, reportMarket, reportDate, reportPlan]);
  useEffect(() => {
    if (!workspaceActive) return;
    let active = true;
    Promise.all([listStrategies(), listStockBaskets(), getStrategyCatalog()]).then(([s, b, c]) => {
      if (active) { setStrategies(s); setBaskets(b); setSupported(c.map(x => x.strategy_type)); }
    }).catch(e => { if (active) setError(String(e)); });
    return () => { active = false; };
  }, [workspaceActive]);
  useEffect(() => {
    if (!workspaceActive) return;
    let active = true;
    const load = () => refresh().catch(e => { if (active) setError(String(e)); });
    void load(); const timer = setInterval(load, 5000);
    return () => { active = false; invalidateRequests(); clearInterval(timer); };
  }, [refresh, workspaceActive, invalidateRequests]);
  async function action(fn: () => Promise<unknown>) {
    setBusy(true); setError(""); setNotice("");
    try { await fn(); await refresh(); } catch (e) { setError(String(e)); } finally { setBusy(false); }
  }
  function edit(plan: Plan) { setEditing(plan.id); setScheduled(true); setStrategyType("all"); setForm(editSignalForm(plan)); window.scrollTo({ top: 0, behavior: "auto" }); }
  function mode(isScheduled: boolean) {
    const nextFollow = isScheduled && form.policy === "current";
    update({ selected: nextFollow === follow ? form.selected : switchSignalSelection(form.selected, strategies, nextFollow), ...(editing ? { enabled: false } : {}) });
    setScheduled(isScheduled); setEditing(undefined); setNotice("");
  }
  function policy(value: "current" | "fixed") {
    update({ policy: value, selected: value === form.policy ? form.selected : switchSignalSelection(form.selected, strategies, value === "current") });
  }
  const follow = scheduled && form.policy === "current";
  const choices = follow ? [...new Map(strategies.filter(s => s.is_current).map(s => [s.strategy_key, s])).values()] : strategies;
  const visibleChoices = choices.filter(strategy => strategyType === "all" || strategy.strategy_type === strategyType);
  const missing = form.selected.filter(key => !choices.some(s => (follow ? s.strategy_key : s.id) === key));
  return <AppShell title={t.title} actions={<Button variant="secondary" onClick={() => void refresh().catch(e => setError(String(e)))}>{t.refresh}</Button>}>
    <p className={styles.intro}>{t.overview}</p>
    <section className={styles.section}><h2>{t.latestReports}</h2><div className={styles.latestReports}>{(["US", "CN"] as const).map(market => {
      const report = latest[market];
      return <div className={styles.latestReport} key={market}><strong>{market === "US" ? t.usMarket : t.cnMarket}</strong>{report
        ? <><Link href={`/signals/reports/${report.id}`}>{report.summary.session_date} · {report.summary.name}</Link><span>{t.buyStocks}: {report.summary.buy_stock_count ?? "—"} · {t.buySignals}: {report.summary.buy_signal_count ?? "—"}</span><SignalStatusBadge status={report.summary.status}/></>
        : <span className={styles.hint}>{t.emptyReports}</span>}</div>;
    })}</div></section>
    <section className={styles.section}>
      <label className={styles.scheduleToggle}><input type="checkbox" checked={scheduled} disabled={busy} onChange={event => mode(event.target.checked)}/>{t.create}</label>
      <h2>{scheduled ? editing ? t.edit : t.scheduled : t.manual}</h2><p className={styles.hint}>{scheduled ? t.scheduledHint : t.manualHint}</p>
      <form onSubmit={e => { e.preventDefault(); void action(async () => {
        if (scheduled) { await api.saveSignalPlan(signalPlanInput(form), editing); setNotice(t.planSaved); }
        else { await api.startSignalScan(signalScanInput(form)); setNotice(t.scanQueued); }
      }); }}>
        <div className={styles.form}>
          <label>{t.name}<input value={form.name} onChange={e => update({ name: e.target.value })} required maxLength={128}/></label>
          <label>{t.market}<SelectControl value={form.market} onValueChange={v => update({ market: v === "CN" ? "CN" : "US" })} options={[{ value: "US", label: t.usMarket }, { value: "CN", label: t.cnMarket }]}/></label>
          <label>{t.universe}<SelectControl value={form.universe} onValueChange={v => update({ universe: v === "basket" ? "basket" : "market" })} options={[{ value: "market", label: t.marketUniverse }, { value: "basket", label: t.basket }]}/></label>
          {form.universe === "basket" && <label>{t.basket}<SearchableSelect value={form.basket} onValueChange={basket => update({ basket })} ariaLabel={t.basket} options={baskets.map(b => ({ value: b.id, label: b.name }))} placeholder={t.basket} searchPlaceholder={t.searchBasket} emptyText={t.empty}/></label>}
          {scheduled ? <label>{t.versionPolicy}<SelectControl value={form.policy} onValueChange={v => policy(v === "fixed" ? "fixed" : "current")} options={[{ value: "current", label: t.followCurrent }, { value: "fixed", label: t.fixedVersion }]}/></label>
            : <label>{t.session}<input type="date" value={form.session} onChange={e => update({ session: e.target.value })}/></label>}
          <fieldset className={styles.strategies}><legend>{follow ? t.strategyFamilies : t.strategies} · {t.selected} {form.selected.length}</legend>
            {follow && <p className={styles.hint}>{t.followHint}</p>}
            <div className={styles.toolbar}><SelectControl aria-label={t.strategyType} value={strategyType} onValueChange={setStrategyType}
              options={[{ value: "all", label: t.allTypes }, ...[...new Set(strategies.map(strategy => strategy.strategy_type))].map(type => {
                const category = getStrategyCategoryPresentation(type, locale);
                return { value: type, label: category.label, accent: category.accent };
              })]}/><span className={styles.recipientHint}>{t.strategyFilterHint}</span></div>
            {missing.map(key => <p key={key} className={styles.error}>{t.unavailableSelection}: {key} <Button onClick={() => update({ selected: form.selected.filter(value => value !== key) })}>{t.remove}</Button></p>)}
            <div className={styles.strategyOptions}>{visibleChoices.map(s => {
              const key = follow ? s.strategy_key : s.id; const selected = form.selected.includes(key);
              const isSupported = supported.includes(s.strategy_type) && s.status !== "archived" && !s.execution_unavailable_reason;
              return <SignalStrategyChoiceCard key={key} strategy={s} locale={locale} selected={selected} supported={isSupported} supportedLabel={t.scannable} unsupportedLabel={t.unsupported} onChange={checked => update({ selected: checked ? [...form.selected, key] : form.selected.filter(id => id !== key) })}/>;
            })}{visibleChoices.length === 0 && <p className={styles.empty}>{t.empty}</p>}</div>
          </fieldset>
          {scheduled && <><label>{t.language}<SelectControl value={form.language} onValueChange={v => update({ language: v === "zh-CN" ? "zh-CN" : "en-US" })} options={[{ value: "zh-CN", label: "中文" }, { value: "en-US", label: "English" }]}/></label><SignalRecipients value={form.recipients} onChange={recipients => update({ recipients })}/><label>{t.retention}<input type="number" min={1} max={365} value={form.retention} onChange={e => update({ retention: Number(e.target.value) })}/></label></>}
        </div><div className={`${styles.toolbar} ${styles.submitBar}`}>{scheduled && <label><input type="checkbox" checked={form.enabled} onChange={e => update({ enabled: e.target.checked })}/>{t.enableAfterSave}</label>}<Button type="submit" variant="primary" disabled={busy || (form.universe === "basket" && !form.basket) || !form.selected.length}>{busy ? t.loading : scheduled ? t.save : t.scan}</Button></div>
      </form>{error && <p role="alert" className={styles.error}>{error}</p>}{notice && <p className={styles.notice} role="status">{notice}</p>}
    </section>
    <section className={styles.section}><div className={styles.sectionHeading}><h2>{t.scheduled}</h2><span className={styles.count}>{plans.length}</span></div><div className={styles.scroll}><table className={styles.table}><thead><tr><th>{t.name}</th><th>{t.strategies}</th><th>{t.retention}</th><th>{t.status}</th><th/></tr></thead><tbody>{!plans.length && <tr><td colSpan={5}><p className={styles.empty}>{t.emptyPlans}</p></td></tr>}{plans.map(p => <tr key={p.id}><td><div className={styles.identity}><strong>{p.name}</strong><small>{p.market} · {p.universe_mode === "market" ? t.marketUniverse : t.basket}</small><small>{p.version_policy === "current" ? t.followCurrent : t.fixedVersion}</small></div></td><td><div className={styles.instanceList}>{p.strategies.map((s, index) => s.strategy_type && s.version !== undefined ? <StrategyInstanceLabel key={s.strategy_id ?? s.strategy_key} name={s.name || s.strategy_key} version={s.version} type={s.strategy_type}/> : <span key={s.strategy_key || index}>{s.name || s.strategy_key}</span>)}</div></td><td>{p.retention_sessions}</td><td><SignalStatusBadge status={p.runtime_status}/>{p.last_session_date && <p className={styles.hint}>{p.last_session_date}</p>}{p.runtime_reason && <p className={styles.error}>{p.runtime_reason}</p>}</td><td><div className={styles.actions}><Button variant="secondary" onClick={() => edit(p)}>{t.edit}</Button><Button variant="secondary" disabled={busy} onClick={() => void action(() => api.toggleSignalPlan(p.id, !p.enabled))}>{p.enabled ? t.disable : t.enable}</Button></div></td></tr>)}</tbody></table></div></section>
    <section className={styles.section}><div className={styles.sectionHeading}><h2>{t.reports}</h2><span className={styles.count}>{reports.total}</span></div>
      <div className={styles.toolbar}><SelectControl aria-label={t.market} value={reportMarket || "all"} onValueChange={v => { setReportMarket(v === "all" ? "" : v); setReportOffset(0); }} options={[{ value: "all", label: t.allMarkets }, { value: "US", label: t.usMarket }, { value: "CN", label: t.cnMarket }]}/><label>{t.date}<input type="date" value={reportDate} onChange={e => { setReportDate(e.target.value); setReportOffset(0); }}/></label><SelectControl aria-label={t.scheduled} value={reportPlan || "all"} onValueChange={v => { setReportPlan(v === "all" ? "" : v); setReportOffset(0); }} options={[{ value: "all", label: t.allPlans }, ...plans.map(p => ({ value: p.id, label: p.name }))]}/></div>
      <div className={styles.scroll}><table className={styles.table}><thead><tr><th>{t.name}</th><th>{t.market}</th><th>{t.date}</th><th>{t.status}</th><th>{t.buyStocks}</th><th>{t.buySignals}</th><th>{t.expires}</th></tr></thead><tbody>{!reports.items.length && <tr><td colSpan={7}><p className={styles.empty}>{t.emptyReports}</p></td></tr>}{reports.items.map(r => <tr key={r.id}><td>{r.expired_at ? r.summary.name : <Link href={`/signals/reports/${r.id}`}>{r.summary.name || r.id.slice(0, 8)}</Link>}</td><td>{r.summary.market}</td><td>{r.summary.session_date}</td><td><SignalStatusBadge status={r.summary.status}/></td><td>{r.summary.buy_stock_count ?? "—"}</td><td>{r.summary.buy_signal_count ?? "—"}</td><td>{r.expired_at ? t.expired : r.expires_at ? new Date(r.expires_at).toLocaleString(locale) : r.retention_reason ? t.calendar : "—"}</td></tr>)}</tbody></table></div>
      <div className={styles.pagination}><span>{reports.total ? reportOffset + 1 : 0}–{Math.min(reportOffset + 20, reports.total)} / {reports.total}</span><Button variant="secondary" disabled={!reportOffset} onClick={() => setReportOffset(Math.max(0, reportOffset - 20))}>{t.previous}</Button><Button variant="secondary" disabled={reportOffset + 20 >= reports.total} onClick={() => setReportOffset(reportOffset + 20)}>{t.next}</Button></div>
    </section>
  </AppShell>;
}
