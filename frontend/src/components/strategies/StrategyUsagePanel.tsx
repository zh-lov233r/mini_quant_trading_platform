import { useCallback } from "react";
import { getStrategyUsage } from "@/api/strategies";
import Badge from "@/components/Badge";
import { Button } from "@/components/workspace/Button";
import Link from "@/components/workspace/WorkspaceLink";
import { useResearchQuery } from "@/hooks/useResearchQuery";
import { strategyLibraryMessages } from "@/i18n/messages/strategy-library";
import { useI18n } from "@/i18n/provider";
import type { StrategyOriginKind, StrategyUsage } from "@/types/strategy";
import styles from "@/styles/Research.module.css";
import layout from "./StrategyVersions.module.css";

export function strategyOriginLabel(kind: StrategyOriginKind, locale: "zh-CN" | "en-US") {
  const copy = strategyLibraryMessages[locale];
  return { research: copy.researchDraft, adopted: copy.researchAdoption, unknown: copy.unknownOrigin }[kind];
}

export function StrategyUsageContent({ usage, showOrigin = true }: { usage: StrategyUsage; showOrigin?: boolean }) {
  const { locale } = useI18n();
  const copy = strategyLibraryMessages[locale];
  const origin = usage.origin;
  const proposalHref = origin.topic_id && origin.plan_id
    ? `/research/${encodeURIComponent(origin.topic_id)}?tab=plan&plan_id=${encodeURIComponent(origin.plan_id)}`
    : origin.href;
  const following = usage.following_signal_plans;
  const labels = {
    backtests: copy.backtests, research: copy.researchReferences, paper_allocations: copy.paperAllocations,
    signal_plans: copy.fixedSignalPlans, signal_scans: copy.signalScans,
  };
  return <div className={layout.stack}>
    {showOrigin && <section aria-label={copy.source}>
      <h3>{copy.source}</h3>
      <Badge>{strategyOriginLabel(origin.kind, locale)}</Badge>
      {origin.visibility === "unavailable" && <p role="status">{copy.sourceMissing}</p>}
      {origin.visibility === "visible" && <div className={layout.links}>
        {origin.topic_id && <Link href={`/research/${encodeURIComponent(origin.topic_id)}`}>{origin.topic_title || copy.openResearch}</Link>}
        {proposalHref && <Link href={proposalHref}>{origin.plan_id ? copy.openProposal : strategyOriginLabel(origin.kind, locale)}{origin.plan_revision != null ? ` · v${origin.plan_revision}` : ""}</Link>}
        {origin.verification_run_id && <Link href={`/backtests/${encodeURIComponent(origin.verification_run_id)}`}>{copy.openVerification}</Link>}
      </div>}
    </section>}
    <section aria-label={locale==='zh-CN'?'关联项目':'Linked projects'}>
      <h3>{locale==='zh-CN'?'关联项目':'Linked projects'} · {usage.projects.total}</h3>
      <ul className={layout.references}>{usage.projects.items.map(project=><li key={project.id}><Link href={project.href}>{project.title}</Link> · {project.status}</li>)}</ul>
      {usage.projects.unavailable_count>0&&<p>{copy.unavailableReferences}: {usage.projects.unavailable_count}</p>}
      {usage.projects.total>usage.projects.items.length+usage.projects.unavailable_count&&<p>{locale==='zh-CN'?'显示前20个可访问项目。':'Showing the first 20 accessible projects.'}</p>}
    </section>
    <section aria-label={copy.followCurrent}>
      <h3>{copy.followCurrent} · {following.total}</h3>
      <p>{copy.enabled}: {following.enabled_count} · {copy.paused}: {following.paused_count}</p>
      {following.items.length > 0 && <ul className={layout.references}>{following.items.map((plan) => <li key={plan.id}>
        <Link href="/signals">{plan.name}</Link> · <Badge tone={plan.enabled ? "info" : "neutral"}>{plan.enabled ? copy.enabled : copy.paused}</Badge>
      </li>)}</ul>}
    </section>
    <section aria-label={copy.fixedVersions}>
      <h3>{copy.fixedVersions} · v{usage.version}</h3>
      {Object.entries(labels).map(([key, label]) => {
        const refs = usage.fixed_references[key as keyof StrategyUsage["fixed_references"]];
        return <details key={key}>
          <summary>{label} · {refs.total}</summary>
          {refs.unavailable_count > 0 && <p>{copy.unavailableReferences}: {refs.unavailable_count}</p>}
          <ul className={layout.references}>{refs.items.map((ref) => <li key={ref.id}><Link href={ref.href}>{ref.title}</Link>{ref.status && <> · {ref.status}</>}</li>)}</ul>
          {refs.total > refs.items.length + refs.unavailable_count && <p className={styles.muted}>{locale === "zh-CN" ? `显示前 ${refs.items.length} 条可访问记录。` : `Showing the first ${refs.items.length} accessible records.`}</p>}
        </details>;
      })}
    </section>
  </div>;
}

export default function StrategyUsagePanel({ strategyId }: { strategyId: string }) {
  const { locale } = useI18n();
  const copy = strategyLibraryMessages[locale];
  const fetcher = useCallback(() => getStrategyUsage(strategyId), [strategyId]);
  const query = useResearchQuery(fetcher, () => true);
  return <section className={styles.panel} aria-label={copy.usage}>
    <h2>{copy.usage}</h2>
    {query.loading && !query.data && <p role="status">{copy.usageLoading}</p>}
    {query.error && <p role="alert" className={styles.error}>{query.error}</p>}
    {query.data && <StrategyUsageContent usage={query.data} />}
    <Button variant="secondary" disabled={query.loading} onClick={() => void query.refresh()}>{query.error ? copy.retry : locale === "zh-CN" ? "刷新使用记录" : "Refresh usage"}</Button>
  </section>;
}
