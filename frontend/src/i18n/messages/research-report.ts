export const reportMessages = {
  'zh-CN': { open: '阅读完整报告', close: '收起报告', chapters: '报告目录', report: '研究报告', spec: '实验规格', manifest: '数据与执行清单', loading: '加载本节…', retry: '重试', empty: '本节暂无记录。', previous: '上一页', next: '下一页', read: '查看', items: '项', fields: '字段', details: '详细记录', back: '返回上级', hint: '按章节阅读；长表格分页展示。', missing: '未提供', yes: '是', no: '否', text: '字符' },
  'en-US': { open: 'Read full report', close: 'Close report', chapters: 'Report contents', report: 'Research report', spec: 'Experiment specification', manifest: 'Data and execution manifest', loading: 'Loading section…', retry: 'Retry', empty: 'No records in this section.', previous: 'Previous', next: 'Next', read: 'Read', items: 'items', fields: 'fields', details: 'Record details', back: 'Back to parent', hint: 'Read by chapter; long tables are paginated.', missing: 'Not provided', yes: 'Yes', no: 'No', text: 'characters' },
};

const labels: Record<string, [string, string]> = {
  disclaimer: ['适用范围说明', 'Scope and limitations'], status: ['状态', 'Status'], decision: ['最终判定', 'Final decision'],
  hypothesis: ['研究假设', 'Hypothesis'], generatedAt: ['生成时间', 'Generated at'], termination: ['停止原因', 'Termination'], counts: ['执行数量', 'Execution counts'],
  bestOutOfSampleTrial: ['最佳样本外记录', 'Best out-of-sample trial'], outOfSampleRanking: ['样本外结果', 'Out-of-sample results'],
  sampleGeneralization: ['样本内外差异', 'Sample generalization'], costDecay: ['成本敏感性', 'Cost sensitivity'],
  adjacentParameterStability: ['相邻参数稳定性', 'Adjacent parameter stability'], parameterSensitivity: ['参数敏感性概览', 'Parameter sensitivity overview'],
  parameterSets: ['参数组合', 'Parameter sets'], adaptiveResearch: ['自适应研究', 'Adaptive research'], lineage: ['来源与回测', 'Lineage and backtests'],
  finalCandidates: ['最终候选与验证证据', 'Final candidates and evidence'], charts: ['图表数据', 'Chart data'], limitations: ['局限与未验证事项', 'Limitations and open questions'],
  strategy: ['策略身份', 'Strategy identity'], protocol: ['预注册验证协议', 'Pre-registered protocol'], protocolHash: ['协议指纹', 'Protocol fingerprint'],
  universe: ['股票池', 'Universe'], backtestBudget: ['回测预算', 'Backtest budget'], sealedHoldout: ['留出样本', 'Holdout'],
  children: ['子实验', 'Child experiments'], modeChampions: ['各模式候选', 'Mode champions'], frozenChampion: ['冻结候选', 'Frozen champion'],
  rounds: ['研究轮次', 'Research rounds'], candidates: ['候选', 'Candidates'], metrics: ['指标', 'Metrics'], params: ['策略参数', 'Parameters'], overrides: ['参数调整', 'Parameter overrides'],
  inSampleReturn: ['样本内收益率', 'In-sample return'], outOfSampleReturn: ['样本外收益率', 'Out-of-sample return'], outMinusIn: ['样本外减样本内', 'OOS minus in-sample'],
  baseReturn: ['基础成本收益率', 'Base return'], stressReturn: ['压力成本收益率', 'Stress return'], decay: ['收益率变化', 'Return change'], returnDifference: ['收益率差异', 'Return difference'],
  totalReturn: ['总收益率', 'Total return'], maxDrawdown: ['最大回撤', 'Maximum drawdown'], excessReturn: ['超额收益率', 'Excess return'],
  paramsHash: ['参数指纹', 'Parameter fingerprint'], leftParamsHash: ['左侧参数指纹', 'Left parameter fingerprint'], rightParamsHash: ['右侧参数指纹', 'Right parameter fingerprint'],
  trialId: ['运行记录', 'Trial'], backtestRunId: ['回测', 'Backtest'], costScenario: ['成本场景', 'Cost scenario'], scenario: ['成本场景', 'Cost scenario'],
  rationale: ['候选说明', 'Rationale'], acceptanceGates: ['预注册条件检查', 'Pre-registered gates'], annualFolds: ['年度样本外结果', 'Annual out-of-sample folds'],
  eventStudy: ['事件研究', 'Event study'], regimeAudit: ['市场状态覆盖', 'Regime coverage'], equityDrawdown: ['权益与回撤', 'Equity and drawdown'],
  total_return: ['总收益率', 'Total return'], max_drawdown: ['最大回撤', 'Maximum drawdown'], excess_return: ['超额收益率', 'Excess return'], trade_count: ['交易样本数', 'Trade sample size'],
  completed: ['已完成', 'Completed'], total: ['总数', 'Total'], failed: ['失败', 'Failed'], reason: ['原因', 'Reason'], earlyStopped: ['提前停止', 'Stopped early'],
  inSample: ['样本内窗口', 'In-sample window'], outOfSample: ['样本外窗口', 'Out-of-sample window'], costScenarios: ['成本场景', 'Cost scenarios'],
  baseParams: ['冻结基线参数', 'Frozen baseline parameters'], strategyVersion: ['策略版本', 'Strategy version'], algorithmRevision: ['算法版本', 'Algorithm revision'],
};
export function reportLabel(key: string, locale: keyof typeof reportMessages): string {
  return labels[key]?.[locale === 'zh-CN' ? 0 : 1] || key.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/_/g, ' ');
}
