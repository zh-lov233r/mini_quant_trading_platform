import { Button } from "@/components/workspace/Button";
import Head from "next/head";
import Link from "@/components/workspace/WorkspaceLink";
import Badge from "@/components/Badge";
import { WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import { SelectControl } from "@/components/workspace/SelectControl";
import * as Tabs from "radix-ui/tabs";
import { useEffect, useRef, useState } from "react";

import { useI18n } from "@/i18n/provider";
import { designPreviewMessages } from "@/i18n/messages/design-preview";
import styles from "@/styles/DesignPreview.module.css";

type Phase = "planning" | "testing" | "review";
type RunStatus = "idle" | "running" | "completed" | "failed";
type Evidence = "pending" | "insufficient" | "available";
type Category = "support" | "momentum" | "trend" | "reversal" | "mean";
type SortKey = "name" | "category" | "phase" | "status" | "evidence" | "updated";
interface Topic { id: number; category: Category; phase: Phase; status: RunStatus; evidence: Evidence; updated: string; customName?: string }
const initialTopics: Topic[] = [
  { id: 1, category: "support", phase: "review", status: "completed", evidence: "available", updated: "2026-09-18 14:32" },
  { id: 2, category: "momentum", phase: "testing", status: "running", evidence: "pending", updated: "2026-09-18 14:28" },
  { id: 3, category: "trend", phase: "planning", status: "idle", evidence: "pending", updated: "2026-09-18 13:50" },
  { id: 4, category: "reversal", phase: "review", status: "completed", evidence: "insufficient", updated: "2026-09-18 12:15" },
  { id: 5, category: "mean", phase: "testing", status: "failed", evidence: "pending", updated: "2026-09-18 11:40" },
  { id: 6, category: "momentum", phase: "testing", status: "running", evidence: "pending", updated: "2026-09-18 10:20" },
  { id: 7, category: "support", phase: "planning", status: "idle", evidence: "pending", updated: "2026-09-17 16:05" },
  { id: 8, category: "trend", phase: "review", status: "completed", evidence: "available", updated: "2026-09-17 15:10" },
];
const phases: Phase[] = ["planning", "testing", "review"];
const sortKeys: SortKey[] = ["name", "category", "phase", "status", "evidence", "updated"];
const surfaces = ["#0B1016", "#111923", "#182330", "#293646", "#22D3EE"];
export default function DesignPreview() {
  const { locale, setLocale } = useI18n();
  const m = designPreviewMessages[locale];
  const [topics, setTopics] = useState(initialTopics);
  const [query, setQuery] = useState("");
  const [market, setMarket] = useState("us");
  const [phase, setPhase] = useState("");
  const [selectedId, setSelectedId] = useState(1);
  const [sort, setSort] = useState<{ key: SortKey; ascending: boolean }>({ key: "updated", ascending: false });
  const [dialog, setDialog] = useState<"create" | "record" | "danger" | null>(null);
  const [name, setName] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [notice, setNotice] = useState<{ key: "saved" | "actionDone"; serial: number } | null>(null);
  const [feedback, setFeedback] = useState("normal");
  const nameRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 3200);
    return () => window.clearTimeout(timer);
  }, [notice]);
  const notify = (key: "saved" | "actionDone") => setNotice({ key, serial: Date.now() });
  const topicName = (topic: Topic) => topic.customName ?? m.names[topic.id - 1];
  const sortValue = (topic: Topic, key: SortKey) => key === "name" ? topicName(topic) : key === "category" ? m.categories[topic.category] : key === "phase" ? m.phases[topic.phase] : key === "status" ? m.statuses[topic.status] : key === "evidence" ? m.evidences[topic.evidence] : topic.updated;
  const visible = topics.filter(topic => topicName(topic).toLocaleLowerCase(locale).includes(query.trim().toLocaleLowerCase(locale)) && (!phase || topic.phase === phase))
    .sort((a, b) => (sortValue(a, sort.key).localeCompare(sortValue(b, sort.key), locale) || a.id - b.id) * (sort.ascending ? 1 : -1));
  const selected = visible.find(topic => topic.id === selectedId) ?? visible[0];
  const openDialog = (kind: "create" | "record" | "danger") => {
    setName(""); setInvalid(false); setDialog(kind);
  };
  const statusTone = (status: RunStatus) => status === "failed" ? "danger" : status === "running" ? "info" : "neutral";
  const metrics = [
    [m.total, topics.length], [m.running, topics.filter(t => t.status === "running").length],
    [m.attention, topics.filter(t => t.phase === "planning" || t.status === "failed").length],
    [m.evidenceCount, topics.filter(t => t.evidence === "available").length],
  ];
  return (
    <div className={`${styles.theme} ${styles.page}`}>
      <Head><title>{m.title} · {m.preview}</title></Head>
      <a href="#workspace" className={styles.skip}>{m.workspace}</a>
      <aside className={styles.sidebar}>
        <div className={styles.brand}><span className={styles.brandMark}>Q</span>{m.brand}</div>
        <span className={styles.eyebrow}>{m.version}</span>
        <nav aria-label={m.preview}>
          {(["workspace", "components", "feedback", "foundations"] as const).map((id, index) => <a key={id} href={`#${id}`}><span className={styles.mono}>0{index + 1}</span>{m[id]}</a>)}
        </nav>
        <div className={styles.sidebarBottom}><span className={styles.localDot} />{m.preview}<p>{m.local}</p><Link href="/research">← {m.back}</Link></div>
      </aside>
      <main className={styles.main}>
        <header className={styles.header}>
          <div><div className={styles.eyebrow}>QUANT RESEARCH / DESIGN STUDY 01</div><h1>{m.title}<Badge tone="info">{m.sample}</Badge></h1><p>{m.subtitle}</p></div>
          <div className={styles.actions}><Button type="submit" variant="secondary" onClick={() => setLocale(locale === "zh-CN" ? "en-US" : "zh-CN")} aria-label={locale === "zh-CN" ? "Switch to English" : "切换到中文"}>{locale === "zh-CN" ? "EN / 中文" : "中文 / EN"}</Button><Button type="submit" variant="primary" onClick={() => openDialog("create")}>＋ {m.create}</Button></div>
        </header>
        <section id="workspace" className={styles.section} aria-label={m.workspace}>
          <div className={styles.sectionHeading}><h2><span className={styles.sectionNumber}>01</span>{m.workspace}</h2><span className={styles.muted}>{m.fixedTime}</span></div>
          <div className={styles.metrics} aria-label={m.overview}>{metrics.map(([label, value]) => <div key={label}><span>{label}</span><strong>{String(value).padStart(2, "0")}</strong></div>)}</div>
          <div className={styles.workbench}>
            <div className={styles.panel}>
              <div className={styles.panelHeading}><h3>{m.list}</h3><span className={styles.muted}>{visible.length} / {topics.length} {m.rows}</span></div>
              <div className={styles.filters}><input aria-label={m.search} placeholder={m.search} value={query} onChange={event => setQuery(event.target.value)} /><SelectControl aria-label={m.phaseFilter} value={phase} onValueChange={setPhase} options={[{value: "", label: m.all}, ...phases.map(key => ({value: key, label: m.phases[key]}))]} /></div>
              <div className={styles.tableScroll} tabIndex={0} role="region" aria-label={m.list}>
                <table className={styles.table}>
                  <thead><tr>{sortKeys.map(key => <th key={key} scope="col" aria-sort={sort.key === key ? sort.ascending ? "ascending" : "descending" : "none"}><Button type="submit" variant="secondary" aria-label={`${m.sort}: ${m[key]}`} onClick={() => setSort({ key, ascending: sort.key === key ? !sort.ascending : true })}>{m[key]}<span aria-hidden="true">{sort.key === key ? sort.ascending ? "↑" : "↓" : "↕"}</span></Button></th>)}</tr></thead>
                  <tbody>{visible.map(topic => <tr key={topic.id} data-selected={selected?.id === topic.id} onClick={() => setSelectedId(topic.id)}>
                    <td><Button type="submit" variant="secondary" className={styles.topicButton} aria-pressed={selected?.id === topic.id} onClick={() => setSelectedId(topic.id)}><span className={styles.rowId}>{String(topic.id).padStart(2, "0")}</span><span>{topicName(topic)}</span></Button></td><td>{m.categories[topic.category]}</td><td>{m.phases[topic.phase]}</td><td><Badge tone={statusTone(topic.status)}>{m.statuses[topic.status]}</Badge></td><td><Badge tone={topic.evidence === "insufficient" ? "warning" : "neutral"}>{m.evidences[topic.evidence]}</Badge></td><td className={styles.mono}>{topic.updated}</td>
                  </tr>)}</tbody>
                </table>
              </div>
              {!visible.length && <div className={styles.empty}><p>{m.empty}</p><Button type="submit" variant="secondary" onClick={() => { setQuery(""); setPhase(""); }}>{m.clear}</Button></div>}
              <div className={styles.tableFooter}><span className={styles.localDot} />{m.local}</div>
            </div>
            <aside className={`${styles.panel} ${styles.summary}`} aria-label={m.selected}>
              <div className={styles.panelHeading}><h3>{m.selected}</h3><span className={styles.mono}>{selected ? `R-${String(selected.id).padStart(3, "0")}` : "—"}</span></div>
              {selected ? <div className={styles.summaryBody}><h3>{topicName(selected)}</h3><div className={styles.statusLine}><Badge>{m.phases[selected.phase]}</Badge><Badge tone={statusTone(selected.status)}>{m.statuses[selected.status]}</Badge></div><dl><dt>{m.question}</dt><dd>{selected.customName ? m.draftQuestion : m.questions[selected.id - 1]}</dd><dt>{m.evidence}</dt><dd>{m.evidences[selected.evidence]}</dd><dt>{m.next}</dt><dd>{selected.phase === "planning" ? m.draftQuestion : m.review}</dd></dl><p className={styles.callout}>{m.note}</p><Button type="submit" variant="secondary" onClick={() => openDialog("record")}>{m.view} ↗</Button></div> : <p className={styles.empty}>{m.empty}</p>}
            </aside>
          </div>
        </section>
        <section id="components" className={styles.section} aria-labelledby="controls-title">
          <div className={styles.sectionHeading}><h2 id="controls-title"><span className={styles.sectionNumber}>02</span>{m.components}</h2><span className={styles.muted}>{m.controlsIntro}</span></div>
          <div className={styles.controlGrid}>
            <div className={styles.specimen}><h3>{m.buttons}</h3><div className={styles.buttonSamples}><Button type="submit" variant="primary" onClick={() => notify("actionDone")}>{m.primary}</Button><Button type="submit" variant="secondary" onClick={() => notify("actionDone")}>{m.secondary}</Button><Button type="submit" variant="ghost" onClick={() => notify("actionDone")}>{m.text}</Button><Button type="submit" variant="danger" onClick={() => openDialog("danger")}>{m.danger}</Button><Button type="submit" variant="secondary" disabled>{m.disabled}</Button></div></div>
            <div className={styles.specimen}><h3>{m.fields}</h3><div className={styles.fieldGrid}><label>{m.input}<input placeholder={m.sampleName} /></label><label>{m.select}<SelectControl aria-label={m.select} value={market} onValueChange={setMarket} options={[{value: "us", label: m.us}, {value: "cn", label: m.cn}]} /></label></div></div>
            <div className={styles.specimen}><h3>{m.badges}</h3><div className={styles.statusLine}><Badge>{m.phases.planning}</Badge><Badge tone="info">{m.statuses.running}</Badge><Badge>{m.statuses.completed}</Badge><Badge tone="danger">{m.statuses.failed}</Badge><Badge tone="warning">{m.evidences.insufficient}</Badge></div><p className={styles.muted}>{m.badgesNote}</p></div>
          </div>
        </section>
        <section id="feedback" className={styles.section} aria-labelledby="feedback-title">
          <div className={styles.sectionHeading}><h2 id="feedback-title"><span className={styles.sectionNumber}>03</span>{m.feedback}</h2><span className={styles.muted}>{m.feedbackIntro}</span></div>
          <Tabs.Root className={styles.panel} value={feedback} onValueChange={setFeedback}>
            <Tabs.List className={styles.tabs} aria-label={m.feedback}>{(["normal", "loading", "empty", "failed"] as const).map(key => <Tabs.Trigger key={key} value={key}>{key === "empty" ? m.emptyState : m[key]}</Tabs.Trigger>)}</Tabs.List>
            {(["normal", "loading", "empty", "failed"] as const).map(key => <Tabs.Content key={key} value={key} className={styles.feedbackPanel}><div className={styles.feedbackIcon} data-state={key} aria-hidden="true">{key === "normal" ? "✓" : key === "loading" ? "◌" : key === "empty" ? "—" : "!"}</div><div role="status"><h3>{m[`${key}Title`]}</h3><p className={styles.muted}>{m[`${key}Body`]}</p>{key === "loading" && <div className={styles.skeleton} aria-hidden="true" />}</div>{key === "failed" && <Button type="submit" variant="secondary" onClick={() => setFeedback("normal")}>{m.retry}</Button>}</Tabs.Content>)}
          </Tabs.Root>
        </section>
        <section id="foundations" className={styles.section} aria-labelledby="foundations-title">
          <div className={styles.sectionHeading}><h2 id="foundations-title"><span className={styles.sectionNumber}>04</span>{m.foundations}</h2><span className={styles.muted}>TERMINAL / 01</span></div>
          <div className={styles.foundationGrid}><div className={styles.specimen}><h3>{m.palette}</h3><div className={styles.swatches}>{surfaces.map((color, index) => <div key={color}><span style={{ background: `var(--${["canvas", "panel", "raised", "line", "accent"][index]})` }} /><span>{m.surfaceLabels[index]}</span><code>{color}</code></div>)}</div></div><div className={styles.specimen}><h3>{m.typography}</h3><div className={styles.numeric}>0123456789 <span>+12.48%</span></div><p className={styles.muted}>{m.typographyBody}</p><p className={styles.muted}>{m.density}</p><p className={styles.muted}>{m.geometry}</p></div></div>
        </section>
        <footer className={styles.footer}><span>{m.preview}</span><span>{m.local}</span></footer>
      </main>
      <WorkspaceDialog open={dialog !== null} onOpenChange={open => { if (!open) setDialog(null); }}
        initialFocusRef={dialog === "create" ? nameRef : undefined}
        title={dialog === "create" ? m.newTitle : dialog === "danger" ? m.destructiveTitle : m.records}
        description={dialog === "create" ? m.newDescription : dialog === "danger" ? m.destructiveBody : m.recordsBody}>
          {dialog === "create" ? <form noValidate onSubmit={event => { event.preventDefault(); if (!name.trim()) { setInvalid(true); nameRef.current?.focus(); return; } const id = topics.length + 1; setTopics([...topics, { id, customName: name.trim(), category: "support", phase: "planning", status: "idle", evidence: "pending", updated: "2026-09-19 09:00" }]); setSelectedId(id); setQuery(""); setPhase(""); setSort({ key: "updated", ascending: false }); setDialog(null); notify("saved"); }}>
            <label>{m.name}<input ref={nameRef} value={name} placeholder={m.placeholder} required aria-invalid={invalid || undefined} aria-describedby={invalid ? "name-error" : undefined} onChange={event => { setName(event.target.value); setInvalid(false); }} /></label>
            {invalid && <p id="name-error" className={styles.errorText} role="alert">{m.required}</p>}
            <div className={styles.dialogActions}><Button variant="secondary" type="button" onClick={() => setDialog(null)}>{m.cancel}</Button><Button variant="primary" type="submit">{m.save}</Button></div>
          </form> : <div className={styles.dialogActions}><Button type="button" variant="secondary" onClick={() => setDialog(null)}>{m.close}</Button>{dialog === "danger" && <Button type="submit" variant="danger" onClick={() => { setDialog(null); notify("actionDone"); }}>{m.confirm}</Button>}</div>}
      </WorkspaceDialog>
      <div className={styles.notice} role="status" aria-live="polite">{notice && <span>✓ {m[notice.key]}</span>}</div>
    </div>
  );
}
