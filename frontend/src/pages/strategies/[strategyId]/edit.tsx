import surface from "./edit.module.css";
import { useWorkspaceRouter as useRouter } from "@/components/workspace/WorkspaceTabContext";
import { useEffect, useState } from "react";

import { getStrategy } from "@/api/strategies";
import AppShell, { PageActionLink } from "@/components/AppShell";
import StrategyForm from "@/components/StrategyForm";
import { DialogGroup as ContextGroup, DialogLink as ContextLink, DialogLinks as ContextLinks, DialogNote as ContextNote, DialogStack as ContextStack, DialogStat as ContextStat, DialogStats as ContextStats, WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import { useI18n } from "@/i18n/provider";
import type { StrategyOut } from "@/types/strategy";
import { strategyLibraryMessages } from "@/i18n/messages/strategy-library";

export default function EditStrategyPage() {
  const router = useRouter();
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const strategyId = Array.isArray(router.query.strategyId)
    ? router.query.strategyId[0]
    : router.query.strategyId;

  const [strategy, setStrategy] = useState<StrategyOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!router.isReady || !strategyId) {
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);

    getStrategy(strategyId)
      .then((item) => {
        if (!cancelled) {
          setStrategy(item);
          setLoading(false);
        }
      })
      .catch((err: any) => {
        if (!cancelled) {
          setStrategy(null);
          setError(err?.message || (isZh ? "加载策略失败" : "Failed to load strategy"));
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [isZh, router.isReady, strategyId]);

  return (
    <AppShell
      title={isZh ? "创建策略新版本" : "Create Strategy Version"}
      subtitle={
        isZh
          ? "修改参数并保存为同一策略的新草稿版本；原版和已有运行引用保持不变。"
          : "Save changed parameters as a new draft version in the same family. The original and existing run references remain unchanged."
      }
      actions={
        <>
          <PageActionLink href={strategy ? `/strategies/${encodeURIComponent(strategy.id)}` : "/strategies"}>
            {isZh ? "返回详情" : "Back To Detail"}
          </PageActionLink>
          <PageActionLink href="/strategies">{isZh ? "返回策略库" : "Back To Strategies"}</PageActionLink>
          {strategy ? (
            <WorkspaceDialog triggerLabel={isZh ? "策略摘要" : "Strategy Summary"} title={isZh ? "策略上下文" : "Strategy Context"}>
              <ContextStack>
                <ContextGroup title={strategy.name}><ContextStats><ContextStat label={isZh ? "技术类型" : "Technical type"} value={strategy.strategy_type} /><ContextStat label={isZh ? "版本" : "Version"} value={`v${strategy.version}`} /><ContextStat label={isZh ? "状态" : "Status"} value={strategy.status} /></ContextStats></ContextGroup>
                <ContextGroup title={isZh ? "保存影响" : "Save Impact"}><ContextNote>{isZh ? "新版本不会自动设为当前，也不会替换已有回测、信号或 Paper 配置。" : "The new version does not automatically become current or replace existing backtest, signal or Paper configurations."}</ContextNote></ContextGroup>
                <ContextGroup title={isZh ? "快速入口" : "Quick Links"}><ContextLinks><ContextLink href={`/strategies/${encodeURIComponent(strategy.id)}`}>{isZh ? "策略详情" : "Strategy detail"}</ContextLink><ContextLink href="/backtests">{isZh ? "回测工作台" : "Backtest workspace"}</ContextLink></ContextLinks></ContextGroup>
              </ContextStack>
            </WorkspaceDialog>
          ) : null}
        </>
      }
    >
      {loading ? <p>{isZh ? "加载中..." : "Loading..."}</p> : null}
      {error ? <p className={surface.surface1}>{error}</p> : null}
      {!loading && !error && strategy ? (
        strategy.execution_unavailable_reason ? <p role="alert">{strategy.execution_unavailable_reason === "algorithm_revision_unknown" ? strategyLibraryMessages[locale].unknownExplanation : strategyLibraryMessages[locale].unavailableExplanation}</p> : <StrategyForm mode="edit" initialStrategy={strategy} />
      ) : null}
    </AppShell>
  );
}
