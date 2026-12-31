import BacktestDetail from "@/components/backtests/BacktestDetail";
import {useWorkspaceRouter} from "@/components/workspace/WorkspaceTabContext";

export default function BacktestDetailPage() {
  const {query}=useWorkspaceRouter();
  return <BacktestDetail runId={String(query.runId||"")}/>;
}
