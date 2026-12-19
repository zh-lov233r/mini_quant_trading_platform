export function paperExecutionLabel(status: string | null | undefined, locale: string): string {
  const labels: Record<string, [string, string]> = {
    waiting_open: ["等待开盘", "Waiting for open"],
    pending: ["待执行 / 待确认", "Pending execution / confirmation"],
    closed: ["执行已结束", "Execution finished"],
    attention: ["执行需处理", "Execution needs attention"],
    expired: ["执行已过期", "Execution expired"],
  };
  return status ? labels[status]?.[locale === "zh-CN" ? 0 : 1] ?? status : "—";
}

export function paperExecutionCountsLabel(counts: Record<string, number> | undefined, locale: string): string {
  if (!counts || Object.keys(counts).length === 0) return "—";
  const groups: [string, string, string[]][] = [
    ["待执行", "To execute", ["pending", "blocked"]],
    ["待确认", "Awaiting confirmation", ["submitted", "submitting", "uncertain", "cancel_requested"]],
    ["成交", "Filled", ["filled"]],
    ["失败", "Failed", ["failed", "rejected"]],
    ["过期", "Expired", ["expired"]],
  ];
  return groups.map(([zh, en, states]) => `${locale === "zh-CN" ? zh : en}: ${states.reduce((sum, state) => sum + (counts[state] ?? 0), 0)}`).join(" · ");
}
