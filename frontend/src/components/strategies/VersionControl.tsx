import { useState } from "react";
import Badge from "@/components/Badge";
import { Button, buttonClassName } from "@/components/workspace/Button";
import { SelectControl } from "@/components/workspace/SelectControl";
import { DateRange } from "@/components/workspace/DateRange";
import Link from "@/components/workspace/WorkspaceLink";
import { useI18n } from "@/i18n/provider";
import { versionControlMessages } from "@/i18n/messages/version-control";
import { strategyLibraryMessages } from "@/i18n/messages/strategy-library";
import type { StrategyHistory, StrategyHistoryRun, StrategyOut } from "@/types/strategy";
import { metricName, parameterName, parameterValue } from "@/utils/researchWorkspace";
import { comparableRuns, strategyVersionChanges, versionTree } from "@/utils/strategyVersions";
import { formatDateTime, formatPercent } from "@/utils/strategy";
import VersionActionDialog, { type VersionAction } from "./VersionActionDialog";
import ui from "@/styles/Research.module.css";
import styles from "./StrategyVersions.module.css";

function RunChoice({ runs, current, choose, label }: {
  runs: StrategyHistoryRun[];
  current: StrategyHistoryRun | undefined;
  choose: (id: string) => void;
  label: string;
}) {
  const { locale } = useI18n();
  const copy = versionControlMessages[locale];
  return current ? <div className={styles.field}>
    <SelectControl value={current.id} aria-label={label} onValueChange={choose}
      options={runs.map(run => ({
        value: run.id,
        label: <DateRange start={run.window_start} end={run.window_end} separator="–" suffix={run.id.slice(0, 8)} />,
      }))} />
    <span className={styles.note}>{current.conditions || copy.conditionUnknown}</span>
  </div> : <p>{copy.missing}</p>;
}

function CompareRuns({ version, other, history, open }: {
  version: StrategyOut;
  other?: StrategyOut;
  history: StrategyHistory;
  open: (action: VersionAction) => void;
}) {
  const { locale } = useI18n();
  const copy = versionControlMessages[locale];
  const [leftId, setLeft] = useState("");
  const [rightId, setRight] = useState("");
  const leftRuns = history.runs.filter(run => run.strategy_id === version.id);
  const left = leftRuns.find(r => r.id === leftId) ?? leftRuns[0];
  const rightRuns = history.runs.filter(run => run.strategy_id === other?.id);
  const right = rightRuns.find(r => r.id === rightId) ?? (left && rightRuns.find(r => comparableRuns(left, r))) ?? rightRuns[0];
  const metrics = [...new Set([...Object.keys(left?.metrics ?? {}), ...Object.keys(right?.metrics ?? {})])];
  const metric = (run: StrategyHistoryRun | undefined, key: string) => {
    const value = run?.metrics[key];
    if (typeof value !== "number") return "—";
    return ["total_return", "annualized_return", "max_drawdown"].includes(key)
      ? formatPercent(value, 3) : value.toLocaleString(locale, { maximumFractionDigits: 6 });
  };
  return <div className={styles.stack}>
    <div className={styles.inputs}>
      <div className={styles.field}>
        <strong>{copy.run} · v{version.version}</strong>
        <RunChoice label={copy.run + " v" + version.version} current={left} runs={leftRuns}
          choose={id => { setLeft(id); setRight(""); }} />
        {left && <div className={styles.actions}>
          <Link href={"/backtests/" + left.id}>{copy.run} ↗</Link>
          {left.replayable ? <>
            <Button onClick={() => open({kind: "replay", item: version, run: left})}>{copy.replay}</Button>
            {!version.execution_unavailable_reason && <Button onClick={() => open({kind: "verify", item: version, run: left})}>{copy.verify}</Button>}
          </> : <Badge tone="warning">{copy.noArchive}</Badge>}
        </div>}
      </div>
      {other && <div className={styles.field}>
        <strong>{copy.run} · v{other.version}</strong>
        <RunChoice label={copy.run + " v" + other.version} current={right} runs={rightRuns} choose={setRight} />
        {right && <Link href={"/backtests/" + right.id}>{copy.run} ↗</Link>}
      </div>}
    </div>
    {left && right && !comparableRuns(left, right) && <span role="status" className={styles.warning}>{copy.mismatch}</span>}
    {!!metrics.length && <div className={ui.tableScroll}>
      <table className={ui.table}><thead><tr><th>{copy.metrics}</th><th>v{version.version}</th>{other && <th>v{other.version}</th>}</tr></thead>
        <tbody>{metrics.map(key => <tr key={key}>
          <th>{key === "trade_count" ? copy.trades : key === "total_transaction_cost" ? copy.totalCost : metricName(key, locale)}</th>
          <td>{metric(left, key)}</td>
          {other && <td>{metric(right, key)}</td>}</tr>)}</tbody>
      </table>
    </div>}
  </div>;
}

export default function VersionControl({ history, strategy, revision, refresh, publish }: {
  history: StrategyHistory;
  strategy: StrategyOut;
  revision: number | null;
  refresh: () => void;
  publish: (item: StrategyOut) => void;
}) {
  const { locale } = useI18n();
  const copy = versionControlMessages[locale];
  const library = strategyLibraryMessages[locale];
  const [action, setAction] = useState<VersionAction | null>(null);
  const [comparisonId, setComparison] = useState("");
  const { refs, versions, events } = history;
  const { rows, lineage } = versionTree(history);
  const mainId = refs.find(ref => ref.kind === "branch" && ref.name === "main")?.strategy_id;
  const main = versions.find(v => v.id === mainId);
  const others = versions.filter(v => v.id !== strategy.id);
  const other = others.find(v => v.id === comparisonId) ?? others.find(v => v.id === mainId) ?? others[0];
  const changes = other ? strategyVersionChanges(strategy, other) : [];
  const current = versions.find(v => v.id === history.current_id);
  return <div className={styles.stack}>
    <div className={styles.header}>
      <div className={styles.actions}>
        <h3>{copy.graph}</h3>
        <Badge tone="info">{main ? "main · v" + main.version : copy.pending}</Badge>
        <Badge tone={current ? "success" : "neutral"}>{current ? copy.published + " · v" + current.version : copy.detached}</Badge>
      </div>
      <Button onClick={refresh}>{copy.refresh}</Button>
    </div>
    <div className={styles.actions}>
      <strong>v{strategy.version}</strong>
      {strategy.execution_unavailable_reason && revision !== null && <Button variant="primary"
        onClick={() => setAction({kind: "upgrade", item: strategy, revision})}>{copy.upgrade}</Button>}
      <Button onClick={() => setAction({kind: "branch", item: strategy})}>{copy.branch}</Button>
      <Button onClick={() => setAction({kind: "tag", item: strategy})}>{copy.tag}</Button>
      {main && refs.some(ref => ref.kind === "branch" && !lineage.has(ref.strategy_id)) &&
        <Button onClick={() => setAction({kind: "merge", item: main})}>{copy.merge} → main</Button>}
      {main && main.id !== strategy.id && lineage.has(strategy.id) && !strategy.execution_unavailable_reason &&
        main.strategy_type === strategy.strategy_type && <Button onClick={() => setAction({kind: "revert", item: strategy})}>{copy.revert}</Button>}
    </div>
    <span className={styles.note}>{copy.mainTip}</span>
    <ul className={styles.versionList}>
      {rows.map(({item, depth, parents, direct}) => {
        const verified = history.verified_ids.includes(item.id);
        const admitted = history.released_ids.includes(item.id);
        const unavailable = item.execution_unavailable_reason;
        const itemRefs = refs.filter(r => r.strategy_id === item.id);
        const event = events.find(e => e.strategy_id === item.id && ["commit", "merge", "upgrade", "revert"].includes(e.action));
        const eligible = verified && !unavailable && item.status !== "archived";
        return <li key={item.id} data-current={item.id === strategy.id}
          style={{paddingInlineStart: 10 + Math.min(5, depth) * 12}}>
          <div className={styles.entry} data-child={!!depth}>
            <div className={styles.actions}>
              <Link href={"/strategies/" + item.id} aria-current={item.id === strategy.id ? "page" : undefined}>v{item.version}</Link>
              {!!parents.length && <small>{copy.source} · {parents.map(p => "v" + p.version).join(" + ")}</small>}
              {itemRefs.map(ref => <Badge key={ref.kind + ref.name} tone={ref.kind === "branch" ? "info" : "neutral"}>
                {ref.kind === "tag" ? "#" : "⑂ "}{ref.name}
              </Badge>)}
              {item.id === current?.id && <Badge tone="success">{copy.published}</Badge>}
              {admitted && <Badge>{copy.admitted}</Badge>}
              {verified && <Badge tone="success">{copy.verified}</Badge>}
              <Badge>{locale === "zh-CN" ? ({draft:"草稿",active:"启用",archived:"归档"}[item.status] ?? item.status) : item.status}</Badge>
              {unavailable && <Badge tone="warning">{unavailable === "algorithm_revision_unknown" ? library.unknownAlgorithm : library.unavailable}</Badge>}
            </div>
            {event && <span className={styles.note}>{event.message}</span>}
          </div>
          <div className={styles.actions}>
            {!unavailable && itemRefs.filter(r => r.kind === "branch" && r.name !== "main").map(r =>
              <Link className={buttonClassName()} key={r.name} href={"/strategies/" + item.id + "/edit?branch=" + encodeURIComponent(r.name)}>
                {copy.commit} · {r.name}
              </Link>)}
            {eligible && direct &&
              <Button onClick={() => setAction({kind: "admit", item})}>{copy.admit}</Button>}
            {admitted && eligible && item.id !== current?.id &&
              <Button variant="primary" onClick={() => publish(item)}>{copy.release}</Button>}
          </div>
        </li>;
      })}
    </ul>
    <div className={styles.actions}>
      <h3>{copy.title}</h3>
      {other && <SelectControl value={other.id} aria-label={copy.comparison} onValueChange={setComparison}
        options={others.map(v => ({value: v.id, label: copy.compare + " · v" + strategy.version + " / v" + v.version}))} />}
    </div>
    {other && <details><summary>{copy.code} · {changes.length}</summary>
      {changes.length ? <div className={ui.tableScroll}><table className={ui.table}>
        <thead><tr><th>{copy.parameter}</th><th>v{strategy.version}</th><th>v{other.version}</th></tr></thead>
        <tbody>{changes.map(c => <tr key={c.key}>
          <th>{parameterName(c.key, locale)}</th><td>{parameterValue(c.key, c.before, locale)}</td><td>{parameterValue(c.key, c.after, locale)}</td>
        </tr>)}</tbody>
      </table></div> : <p>{copy.noDifference}</p>}
    </details>}
    <CompareRuns version={strategy} other={other} history={history} open={setAction} />
    {!!events.length && <details><summary>{copy.audit} · {events.length}</summary>
      <ol className={styles.references}>{events.map(e => <li key={e.created_at + e.strategy_id + e.action}>
        {formatDateTime(e.created_at, locale)} · <Link href={"/strategies/" + e.strategy_id}>v{versions.find(v => v.id === e.strategy_id)?.version}</Link>
        {" · "}{e.action} · {e.message}
        {e.run_id && <Link href={"/backtests/" + e.run_id}> · {copy.run} ↗</Link>}
      </li>)}</ol>
    </details>}
    {action && <VersionActionDialog action={action} history={history} lineage={lineage} refresh={refresh} close={() => setAction(null)} />}
  </div>;
}
