export const researchPersistenceMessages={
 'zh-CN':{
  title:'结果保存级别',summary:'快速摘要（summary）',trades:'成交分析（trades）',full:'完整复盘（full）',
  summaryNote:'保存指标、净值快照及汇总计数；不保存逐笔成交、信号及每日逐股持仓。',
  tradesNote:'在摘要基础上保存逐笔成交；不保存信号及每日逐股持仓。',
  fullNote:'保存信号、成交及每日逐股持仓，支持入场和卖出前后的生命周期图形复盘；写入量与磁盘占用更高。',
  behavior:'保存级别只影响留存明细，不改变信号、成交、成本或收益计算。',
  artifact:'三档保存级别仅适用于平台原生回测。此方案使用工程运行产物，沿用产物的独立证据路径，不提供原生逐笔成交和生命周期明细。',
  save:'保存为新方案版本',saving:'正在保存…',proposal:'修改后保存新版本，再按原流程批准；保存本身不会启动回测。',
  frozen:'此版本已批准，保存级别已冻结；修改需另存新方案并重新批准。',
 },
 'en-US':{
  title:'Result persistence',summary:'Fast summary (summary)',trades:'Trade analysis (trades)',full:'Full review (full)',
  summaryNote:'Store metrics, equity snapshots and aggregate counts; omit individual fills, signals and daily per-symbol positions.',
  tradesNote:'Store individual fills in addition to the summary; omit signals and daily per-symbol positions.',
  fullNote:'Store signals, fills and daily per-symbol positions for lifecycle charts before entry and after exit; increases writes and disk usage.',
  behavior:'Persistence changes stored detail only, not signals, fills, costs or return calculations.',
  artifact:'The three persistence levels apply to platform native backtests. This plan uses an engineering runtime artifact and its separate evidence path, without native fill and lifecycle details.',
  save:'Save a new plan revision',saving:'Saving…',proposal:'Save the change as a new revision, then use the existing approval flow. Saving does not start backtests.',
  frozen:'This approved revision has frozen persistence. Changes require a new plan revision and approval.',
 },
} as const;
