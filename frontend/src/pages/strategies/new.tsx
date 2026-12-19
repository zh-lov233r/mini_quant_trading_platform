import surface from "./new.module.css";
import { Button } from "@/components/workspace/Button";
import Link from "@/components/workspace/WorkspaceLink";
import { useWorkspaceRouter as useRouter } from "@/components/workspace/WorkspaceTabContext";
import { useEffect, useState } from "react";

import { getStrategy } from "@/api/strategies";
import AppShell, { PageActionLink } from "@/components/AppShell";
import GuidedStrategyCreate from "@/components/GuidedStrategyCreate";
import { DialogGroup as ContextGroup, DialogLink as ContextLink, DialogLinks as ContextLinks, DialogNote as ContextNote, DialogStack as ContextStack, WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import { useI18n } from "@/i18n/provider";
import type { StrategyOut } from "@/types/strategy";
import { strategyLibraryMessages } from "@/i18n/messages/strategy-library";

export default function NewStrategyPage() {
  const router = useRouter();
  const { locale, messages } = useI18n();
  const isZh = locale === "zh-CN";
  const copy = messages.strategyCreate;
  const cloneFrom = Array.isArray(router.query.cloneFrom)
    ? router.query.cloneFrom[0]
    : router.query.cloneFrom;
  const [cloneSource, setCloneSource] = useState<StrategyOut | null>(null);
  const [cloneLoading, setCloneLoading] = useState(false);
  const [cloneError, setCloneError] = useState<string | null>(null);
  const [cloneReloadKey, setCloneReloadKey] = useState(0);

  useEffect(() => {
    if (!router.isReady) return;
    if (!cloneFrom) {
      setCloneSource(null);
      setCloneLoading(false);
      setCloneError(null);
      return;
    }

    let cancelled = false;
    setCloneLoading(true);
    setCloneError(null);
    getStrategy(cloneFrom)
      .then((strategy) => {
        if (!cancelled) setCloneSource(strategy);
      })
      .catch((error: Error) => {
        if (!cancelled) {
          setCloneSource(null);
          setCloneError(error.message || copy.clone.loadFailed);
        }
      })
      .finally(() => {
        if (!cancelled) setCloneLoading(false);
      });
    return () => { cancelled = true; };
  }, [cloneFrom, cloneReloadKey, copy.clone.loadFailed, router.isReady]);

  const projectId = !cloneFrom && typeof router.query.projectId === "string" ? router.query.projectId : undefined;
  const cloning = Boolean(cloneFrom);
  return (
    <AppShell
      title={cloning ? copy.clone.pageTitle : copy.page.title}
      subtitle={cloning ? copy.clone.pageSubtitle : copy.page.subtitle}
      actions={
        <>
          <PageActionLink href={projectId?`/research/projects/${projectId}?project_tab=strategies`:"/strategies"}>{projectId?(isZh?"返回项目策略":"Back to project strategies"):copy.page.back}</PageActionLink>
          <WorkspaceDialog triggerLabel={isZh ? "创建指引" : "Creation Guide"} title={isZh ? "创建指引" : "Creation Guide"}>
            <ContextStack>
              <ContextGroup title={isZh ? "安全边界" : "Safety Boundary"}><ContextNote>{isZh ? "新策略保存为 Draft；参数校验成功不代表数据完整或已获准交易。" : "New strategies are saved as drafts; parameter validation does not establish data completeness or trading permission."}</ContextNote></ContextGroup>
              <ContextGroup title={isZh ? "相关入口" : "Related Workspaces"}><ContextLinks><ContextLink href={projectId?`/research/new?project_id=${encodeURIComponent(projectId)}`:"/research"}>{isZh ? "打开 Agent 研究" : "Open agent research"}</ContextLink><ContextLink href="/strategies">{isZh ? "查看策略库" : "View strategy library"}</ContextLink></ContextLinks></ContextGroup>
            </ContextStack>
          </WorkspaceDialog>
        </>
      }
    >
      {cloneLoading ? <p>{copy.clone.loading}</p> : null}
      {cloneSource?.execution_unavailable_reason && !cloneLoading && <p role="status">{strategyLibraryMessages[locale].legacyCopyNote}</p>}
      {cloneError ? (
        <section className={surface.surface1}>
          <strong>{copy.clone.loadFailed}</strong>
          <p>{cloneError}</p>
          <div className={surface.surface2}>
            <Button variant="danger" type="button" onClick={() => setCloneReloadKey((current) => current + 1)} className={surface.surface3}>{copy.catalog.retry}</Button>
            <Link href="/strategies" className={surface.surface4}>{copy.page.back}</Link>
          </div>
        </section>
      ) : null}
      {!cloneLoading && !cloneError && (!cloning || cloneSource) ? (
        <GuidedStrategyCreate cloneSource={cloneSource} projectId={projectId} />
      ) : null}
    </AppShell>
  );
}
