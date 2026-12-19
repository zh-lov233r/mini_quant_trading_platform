import surface from "./BacktestWorkerCapacity.module.css";
import type { BacktestWorkerStatus } from "@/types/backtest";
import { formatBacktestWorkerCapacity } from "@/utils/backtestWorkerStatus";

interface BacktestWorkerCapacityProps {
  status: BacktestWorkerStatus;
  isZh: boolean;
}

export default function BacktestWorkerCapacity({ status, isZh }: BacktestWorkerCapacityProps) {
  return (
    <div
      role="status"
      className={surface.surface1}
    >
      {formatBacktestWorkerCapacity(status, isZh)}
    </div>
  );
}
