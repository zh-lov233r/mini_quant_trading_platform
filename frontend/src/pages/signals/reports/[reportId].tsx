import { useWorkspaceActive, useWorkspaceDomId, useWorkspaceRouter as useRouter } from "@/components/workspace/WorkspaceTabContext";
import { Button } from "@/components/workspace/Button";
import Link from "@/components/workspace/WorkspaceLink";
import { Fragment, useEffect, useState } from "react";
import AppShell from "@/components/AppShell";
import { SignalRecipients } from "@/components/signals/SignalRecipients";
import { signalRecipients } from "@/components/signals/signalPlanForm";
import { SignalStatusBadge } from "@/components/signals/SignalStatusBadge";
import { StrategyInstanceLabel } from "@/components/signals/StrategyInstanceLabel";
import { useI18n } from "@/i18n/provider";
import { signalMessages, signalStatus } from "@/i18n/messages/signals";
import { SelectControl } from "@/components/workspace/SelectControl";
import { SignalChartWorkspace } from "@/components/signals/SignalChartWorkspace";
import * as api from "@/api/signals";
import { ApiError } from "@/api/client";
import type { Page, Observation, Report, SignalStock } from "@/types/signals";
import styles from "@/components/signals/Signals.module.css";

export default function SignalReportPage() {
  const workspaceActive = useWorkspaceActive(); const domId = useWorkspaceDomId();
  const router = useRouter(); const id = String(router.query.reportId || "");
  const { locale } = useI18n(); const t = signalMessages[locale];
  const [report, setReport] = useState<Report | null>(null);
  const [rows, setRows] = useState<Page<Observation>>({ items: [], total: 0 });
  const [stocks, setStocks] = useState<Page<SignalStock>>({ items: [], total: 0 });
  const [events, setEvents] = useState<Page<Observation>>({ items: [], total: 0 });
  const [error, setError] = useState(""); const [reportError, setReportError] = useState("");
  const [loading, setLoading] = useState(true); const [eventsLoading, setEventsLoading] = useState(false);
  const [expired, setExpired] = useState(false); const [reload, setReload] = useState(0); const [recipients, setRecipients] = useState("");
  const offset = Number(router.query.offset || 0); const q = String(router.query.q || "");
  const filter = String(router.query.strategy || ""); const audit = router.query.view === "audit";
  const pass = String(router.query.passes ?? "all"); const grouped = router.query.group === "instrument";
  const selected = String(router.query.signal_id || ""); const instrument = Number(router.query.instrument_id || 0);
  const strategy = String(router.query.strategy_run_id || ""); const eventOffset = Number(router.query.event_offset || 0);
  function failure(e: unknown): string { if (e instanceof ApiError && e.status === 410) setExpired(true); return String(e); }
  useEffect(() => {
    if (!workspaceActive || !id) return;
    let active = true; let timer: ReturnType<typeof setTimeout>;
    const load = async () => {
      let poll = true;
      try { const value = await api.getSignalReport(id); if (active) { setReport(value); setReportError(""); setExpired(false); } }
      catch (e) { if (active) { setReportError(String(e)); if (e instanceof ApiError) { if (e.status === 410) setExpired(true); poll = e.status >= 500; } } }
      if (active && poll) timer = setTimeout(load, 5000);
    };
    void load(); return () => { active = false; clearTimeout(timer); };
  }, [id, reload, workspaceActive]);
  useEffect(() => {
    if (!workspaceActive || !id || expired) return;
    let active = true; setLoading(true); setError("");
    const params = new URLSearchParams({ limit: "50", offset: String(offset), q, ...(filter ? { strategy_run_id: filter } : {}) });
    const request = audit
      ? api.getSignalObservations(id, new URLSearchParams({ ...Object.fromEntries(params), passes: pass, group: grouped ? "instrument" : "strategy" }).toString()).then(r => { if (active) setRows(r); })
      : api.getSignalStocks(id, params.toString()).then(r => { if (active) setStocks(r); });
    request.catch(e => { if (active) setError(failure(e)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [id, offset, q, filter, pass, grouped, audit, reload, workspaceActive, expired]);
  useEffect(() => {
    if (!workspaceActive || !id || !instrument || audit || expired) return;
    let active = true; setEventsLoading(true); setEvents({ items: [], total: 0 });
    const params = new URLSearchParams({ instrument_id: String(instrument), passes: "true", direction: "bullish", limit: "50", offset: String(eventOffset), ...(filter ? { strategy_run_id: filter } : {}) });
    api.getSignalObservations(id, params.toString()).then(r => { if (active) { setEvents(r); setError(""); } }).catch(e => { if (active) setError(failure(e)); }).finally(() => { if (active) setEventsLoading(false); });
    return () => { active = false; };
  }, [id, instrument, filter, eventOffset, audit, reload, workspaceActive, expired]);
  const ordered = audit ? rows.items : events.items; const total = audit ? rows.total : stocks.total;
  const index = ordered.findIndex(o => o.id === selected);
  function query(values: Record<string, string>) { void router.push({ pathname: router.pathname, query: { ...router.query, ...values } }, undefined, { shallow: true, scroll: false }); }
  const cleared = { signal_id: "", instrument_id: "", strategy_run_id: "", event_offset: "0" };
  function choose(o: Observation) { query({ signal_id: o.id, instrument_id: String(o.instrument_id), strategy_run_id: o.strategy_run_id }); }
  function chooseStock(stock: SignalStock) {
    const first = stock.strategies[0];
    query(instrument === stock.instrument_id ? cleared : { signal_id: first.signal_id, instrument_id: String(stock.instrument_id), strategy_run_id: first.strategy_run_id, event_offset: "0" });
  }
  async function adjacent(direction: number) {
    const next = index + direction;
    if (next >= 0 && next < ordered.length) { choose(ordered[next]); return; }
    const currentOffset = audit ? offset : eventOffset; const pageOffset = currentOffset + direction * 50;
    if (pageOffset < 0 || pageOffset >= (audit ? rows.total : events.total)) return;
    const params = new URLSearchParams({ limit: "50", offset: String(pageOffset), ...(filter ? { strategy_run_id: filter } : {}), ...(audit ? { q, passes: pass, group: grouped ? "instrument" : "strategy" } : { instrument_id: String(instrument), passes: "true", direction: "bullish" }) });
    try { const page = await api.getSignalObservations(id, params.toString()); const item = direction > 0 ? page.items[0] : page.items.at(-1); if (item) query({ [audit ? "offset" : "event_offset"]: String(pageOffset), signal_id: item.id, instrument_id: String(item.instrument_id), strategy_run_id: item.strategy_run_id }); }
    catch (e) { setError(failure(e)); }
  }
  async function act(fn: () => Promise<unknown>) { try { setError(""); await fn(); setReport(await api.getSignalReport(id)); } catch (e) { setError(failure(e)); } }
  if (expired) return <AppShell title={t.expired} actions={<Link className={styles.button} href="/signals">{t.back}</Link>}><p role="status">{t.expired}</p></AppShell>;
  const chart = report && selected && instrument > 0 && strategy ? <section className={styles.section}><div className={styles.toolbar}><Button disabled={index < 0 || (index === 0 && (audit ? offset : eventOffset) === 0)} onClick={() => void adjacent(-1)}>{t.previousSignal}</Button><Button disabled={index < 0 || (audit ? offset + index + 1 >= rows.total : eventOffset + index + 1 >= events.total)} onClick={() => void adjacent(1)}>{t.nextSignal}</Button></div><SignalChartWorkspace sourceId={id} instrument={instrument} strategy={strategy} signal={selected}/></section> : null;
  const noResults = q || filter ? t.empty : report?.summary.status === "completed" ? t.noBuySignals : t.incompleteNoBuy;
  return <AppShell title={report?.summary.name || t.report} actions={<Link className={styles.button} href="/signals">{t.back}</Link>}>
    {(error || reportError) && <p className={styles.error} role="alert">{error || reportError} <Button onClick={() => setReload(n => n + 1)}>{t.retry}</Button></p>}
    {!report && !reportError && <p role="status">{t.loading}</p>}
    {report && <section className={styles.section}><div className={styles.toolbar}><span>{report.summary.market} · {report.summary.session_date}</span><SignalStatusBadge status={report.status}/><span>{t.coverage}: {signalStatus(report.summary.status, locale)}</span>{report.formats?.map(fmt => <a className={styles.button} key={fmt} href={api.signalExportUrl(id, fmt)}>{t.export} {fmt.toUpperCase()}</a>)}</div>
      <div className={styles.metrics}><div className={styles.metric}><small>{t.buySignals}</small><strong>{report.summary.buy_signal_count ?? "—"}</strong><span>{t.passed}</span></div><div className={styles.metric}><small>{t.buyStocks}</small><strong>{report.summary.buy_stock_count ?? "—"}</strong><span>{t.coverage}</span></div><div className={styles.metric}><small>{t.strategies}</small><strong>{report.summary.completed_strategies}/{report.summary.strategy_count}</strong><span>{t.coverage}</span></div></div>
      <p className={styles.hint}>{t.expires}: {report.expires_at ? new Date(report.expires_at).toLocaleString(locale) : report.retention_reason ? t.calendar : "—"}</p>
      {report.document?.strategy_sections?.map(s => <p key={s.id} className={styles.hint}><StrategyInstanceLabel name={s.name} version={s.version} type={s.strategy_type}/> · {signalStatus(s.status, locale)} · {t.coverage} {s.coverage.evaluated}/{s.coverage.expected} · {Object.keys(s.coverage.reasons).length > 0 && JSON.stringify(s.coverage.reasons)} {s.error}</p>)}
      {report.render_status && <div className={styles.toolbar} role="status"><span className={styles.hint}>{t.rendering}</span><SignalStatusBadge status={report.render_status}/></div>}
      {(Object.keys(report.render_errors).length > 0 || report.render_status === "failed" || report.status === "failed") && <div className={styles.error}>{report.error} {report.render_error} {JSON.stringify(report.render_errors)} <Button variant="secondary" disabled={report.render_status === "running" || report.render_status === "queued"} onClick={() => void act(() => api.retrySignalRendering(id))}>{t.retry}</Button></div>}
      <div className={styles.toolbar}><SignalRecipients value={recipients} onChange={setRecipients}/><Button variant="primary" disabled={!recipients || report.status !== "completed"} onClick={() => void act(() => api.deliverSignalReport(id, signalRecipients(recipients)))}>{t.send}</Button></div>
      {report.deliveries?.map(d => <p key={d.id} className={styles.hint}>{d.recipient} · <SignalStatusBadge status={d.status}/> {d.error} {d.status === "failed" && <Button variant="secondary" onClick={() => void act(() => api.retrySignalDelivery(id, d.id))}>{t.retry}</Button>}</p>)}
    </section>}
    <section className={styles.section}><div className={styles.modeSwitch}><Button aria-pressed={!audit} onClick={() => query({ view: "buy", offset: "0", ...cleared })}>{t.buyView}</Button><Button aria-pressed={audit} onClick={() => query({ view: "audit", passes: "all", offset: "0", ...cleared })}>{t.auditView}</Button></div>
      <div className={styles.toolbar}><input aria-label={t.search} placeholder={t.search} value={q} onChange={e => query({ q: e.target.value, offset: "0", ...cleared })}/>
        <SelectControl aria-label={t.strategies} value={filter || "all"} onValueChange={v => query({ strategy: v === "all" ? "" : v, offset: "0", ...cleared })} options={[{ value: "all", label: t.all }, ...(report?.document?.strategy_sections || []).map(s => ({ value: s.id, label: `${s.name} · v${s.version}` }))]}/>
        {audit && <><SelectControl aria-label={t.status} value={pass} onValueChange={v => query({ passes: v, offset: "0", ...cleared })} options={[{ value: "true", label: t.passed }, { value: "false", label: t.filtered }, { value: "all", label: t.audit }]}/><Button onClick={() => query({ group: grouped ? "strategy" : "instrument", offset: "0", ...cleared })}>{grouped ? t.byStrategy : t.grouped}</Button></>}
      </div>{loading && <p role="status">{t.loading}</p>}
      <div className={styles.scroll}><table className={`${styles.table} ${!audit ? styles.stockTable : ""}`}><thead><tr><th>{t.stocks}</th>{!audit && <th>{t.stockName}</th>}<th>{t.strategies}</th><th>{audit ? t.signals : t.buySignals}</th>{audit && <th>{t.evidence}</th>}</tr></thead><tbody>{audit ? rows.items.map(o => <tr key={o.id} className={`${styles.interactiveRow} ${selected === o.id ? styles.selected : ""}`} onClick={() => choose(o)}><td className={styles.stockCell}><Button className={styles.stockToggle} aria-expanded={selected === o.id} aria-controls={domId("signal-chart")} onClick={e => { e.stopPropagation(); choose(o); }}>{o.symbol_as_of}</Button></td><td><StrategyInstanceLabel name={o.strategy_name} version={o.strategy_version} type={o.strategy_type}/></td><td>{o.event_type}<br/>{o.strength?.score.toFixed(1) ?? "—"}</td><td>{o.reason}</td></tr>)
        : stocks.items.map(stock => <Fragment key={stock.instrument_id}><tr data-signal-stock={stock.instrument_id} className={instrument === stock.instrument_id ? styles.selected : ""}><td className={styles.stockCell}><Button className={styles.stockToggle} aria-expanded={instrument === stock.instrument_id} aria-controls={domId(`events-${stock.instrument_id}`)} onClick={() => chooseStock(stock)}><span>{stock.symbol}</span><span aria-hidden="true">{instrument === stock.instrument_id ? "−" : "+"}</span></Button></td><td>{stock.name || "—"}</td><td><div className={styles.instanceList}>{stock.strategies.map(s => <StrategyInstanceLabel key={s.strategy_run_id} name={s.name} version={s.version} type={s.strategy_type}/>)}</div></td><td>{stock.signal_count}</td></tr>
          {instrument === stock.instrument_id && <tr><td colSpan={4}><div id={domId(`events-${stock.instrument_id}`)} className={styles.signalEvents} aria-label={t.signalEvents}>{eventsLoading ? <p role="status">{t.loading}</p> : events.items.map(event => <Button key={event.id} aria-pressed={selected === event.id} onClick={() => choose(event)}><StrategyInstanceLabel name={event.strategy_name} version={event.strategy_version} type={event.strategy_type}/> · {event.event_type} · {event.strength?.score.toFixed(1) ?? "—"}</Button>)}{events.total > 50 && <div className={styles.pagination}><Button disabled={!eventOffset} onClick={() => query({ event_offset: String(Math.max(0, eventOffset - 50)) })}>{t.previous}</Button><span>{eventOffset + 1}–{Math.min(eventOffset + 50, events.total)} / {events.total}</span><Button disabled={eventOffset + 50 >= events.total} onClick={() => query({ event_offset: String(eventOffset + 50) })}>{t.next}</Button></div>}</div>{chart}</td></tr>}
        </Fragment>)}</tbody></table>{!loading && !error && !total && <p className={styles.empty}>{audit ? t.empty : noResults}</p>}</div>
      <div className={styles.pagination}><Button disabled={!offset || loading} onClick={() => query({ offset: String(Math.max(0, offset - 50)), ...cleared })}>{t.previous}</Button><span>{total ? offset + 1 : 0}–{Math.min(offset + 50, total)} / {total}</span><Button disabled={offset + 50 >= total || loading} onClick={() => query({ offset: String(offset + 50), ...cleared })}>{t.next}</Button></div>
    </section>
    {(audit || !stocks.items.some(stock => stock.instrument_id === instrument)) && chart}
  </AppShell>;
}
