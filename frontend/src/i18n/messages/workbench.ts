export const flowMessages = {
 'zh-CN': { progress:'进度', results:'结果', comparison:'候选比较', runs:'运行明细', attention:'需要处理', progressing:'正在推进', conclusions:'最新结论', all:'查看全部', none:'暂无记录', latestAnalysis:'最新保存的分析', noAnalysis:'尚无已保存的分析结论。已完成的计算结果可在报告中查看。', analysisNote:'本轮计算结果已保存；分析状态见下方。阶段结果不代表正式课题结论。', analysis:'阶段分析', conclusion:'正式课题结论', full:'阅读全文', previous:'上一页', next:'下一页', unavailable:'证据不可用', currentRound:'本轮计算', ai:'AI 状态', budget:'整个方案预算', noAction:'当前无需操作，系统正在推进研究。', action:'需要你处理', queued:'排队', running:'运行中', completed:'成功', failed:'失败', cancelled:'取消', discussion:'AI 讨论', close:'收起讨论', open:'展开讨论', history:'历史实验：方案与结果按原版本展示，AI 讨论属于当前课题。', continued:'本次分析已在批准范围内提交后续候选，实际计算状态见进度页。', planned:'已安排的后续步骤', proposed:'AI 建议（不代表已获批准）', noNext:'尚无已安排的后续步骤。', retry:'重试', loading:'加载中…', total:'本轮已安排', experimentAnalysis:'实验与分析', review:'审阅方案', resolve:'处理阻塞', viewProgress:'查看实验进度', viewDiscussion:'查看讨论进展', prepare:'与 AI 拟定方案', viewConclusion:'阅读结论与证据', retained:'查看保留结果', scope:'目标、背景与范围', membership:'课题归属', evidence:'证据', resume:'恢复自动分析', stopReply:'停止 AI 回复', cancelExperiment:'取消实验', cancelTopic:'取消课题', trials:'运行记录', errors:'异常', recent:'最近事件', readOnly:'浏览结果不会启动研究', source:'所属研究', parameters:'参数', window:'样本窗口', cost:'成本场景', trades:'成交笔数' },
 'en-US': { progress:'Progress', results:'Results', comparison:'Candidate comparison', runs:'Trial details', attention:'Needs attention', progressing:'In progress', conclusions:'Latest conclusions', all:'View all', none:'No records', latestAnalysis:'Latest saved analysis', noAnalysis:'No analysis conclusion has been saved. Completed computation results are available in the report.', analysisNote:'Round computation is saved. See the analysis status below; stage results are not the final topic conclusion.', analysis:'Stage analysis', conclusion:'Final topic conclusion', full:'Read full analysis', previous:'Previous', next:'Next', unavailable:'Evidence unavailable', currentRound:'Current round', ai:'AI status', budget:'Plan budget', noAction:'No action needed. Research is progressing automatically.', action:'Your action is needed', queued:'Queued', running:'Running', completed:'Succeeded', failed:'Failed', cancelled:'Cancelled', discussion:'AI discussion', close:'Collapse discussion', open:'Open discussion', history:'Historical experiment: scope and results use its original plan. AI discussion belongs to the current topic.', continued:'This analysis submitted follow-up candidates within approved scope. See Progress for their computation status.', planned:'Scheduled next steps', proposed:'AI suggestions (not approval)', noNext:'No further steps are scheduled.', retry:'Retry', loading:'Loading…', total:'Scheduled this round', experimentAnalysis:'Experiments & analysis', review:'Review plan', resolve:'Resolve blocker', viewProgress:'View experiment progress', viewDiscussion:'View discussion progress', prepare:'Plan with AI', viewConclusion:'Read conclusion and evidence', retained:'View saved results', scope:'Goal, background & scope', membership:'Topic membership', evidence:'Evidence', resume:'Resume automatic analysis', stopReply:'Stop AI reply', cancelExperiment:'Cancel experiment', cancelTopic:'Cancel topic', trials:'Trials', errors:'Issues', recent:'Recent events', readOnly:'Reading results does not start research', source:'Research context', parameters:'Parameters', window:'Sample window', cost:'Cost scenario', trades:'Fill count' },
};
export function aiLabel(state: string, locale: keyof typeof flowMessages) {
 const labels:Record<string,[string,string]>={worker_unavailable:['研究服务离线','Research service offline'],idle:['待命','Ready'],pending:['等待自动分析','Waiting for automatic analysis'],queued:['等待处理','Queued'],dispatching:['正在连接','Connecting'],running:['正在回复','Replying'],uncertain:['执行状态待核对','Execution needs reconciliation'],paused:['自动分析已暂停','Automatic analysis paused'],blocked:['分析受阻','Analysis blocked'],waiting_external:['等待外部分析','Waiting for external analysis'],unconfigured:['待配置 AI','AI setup needed']};
 return labels[state]?.[locale==='zh-CN'?0:1]||state;
}

export const benchMessages={
 'zh-CN':{
  home:'工作首页',recent:'最近研究',runs:'最近回测',attention:'待处理事项',active:'运行中任务',more:'查看全部',start:'继续工作',
  newTopic:'新建研究',newRun:'新建回测',tasks:'任务中心',manage:'管理手动回测',directory:'回测工作台',
  manual:'手动回测',verification:'验证回测',research:'研究回测',evidence:'查看研究证据',empty:'暂无记录',retry:'重试',loading:'正在加载…',
  winRate:'胜率',closedBatchCount:'已平仓批次',netProfitFactor:'净获利因子',noLosses:'无亏损',
  noMatchingSale:'未匹配卖出',noClosingMark:'缺少期末估值',
  unmatchedHint:'未匹配卖出的批次可能包括未产生成交的核销，均不计入胜率和净获利因子。请以期末快照核对持仓。其中缺少期末估值的批次不计入平均持有天数。',
  noClosedTrades:'尚无已平仓批次。',allClosedFlat:'已平仓批次全部持平，无法计算净获利因子。',
  closedMetricsHint:'胜率和净获利因子按全部已平仓批次的净盈亏计算。持平计入胜率分母。净获利因子为总盈利除以总亏损的绝对值。',
  experiment:'实验',group:'候选 / 试验',total_return:'收益率',max_drawdown:'最大回撤',sharpe:'夏普',conditions:'样本与成本',params:'策略参数',compare:'实验对比',
  annualized_return:'年化收益',win_rate:'周期胜率',payoff_ratio:'盈亏比',capital_utilization:'资金利用率',
  scenario:'样本与成本',calendar:'日历日期',session:'相对交易日',day:'交易日',axis:'横轴',removeCurve:'取消勾选',
  curveHint:'悬停或用左右键查看已采样的交易日与收益。空缺表示该点无记录。',
  compareHint:'各窗口与成本场景单独排名。相同参数共享候选编号，每次试验单独编号。胜率按完整持仓周期统计。',
  activity:'排队或运行中',selection:'已选试验',same:'查看参数',
  reset:'恢复前 5 组',auto:'跟随排序 · 前 5 组',custom:'手动选择',missing:'未保存曲线或缺少初始资金',failed:'曲线加载失败',pick:'请勾选参数组',hint:'— 表示无可用指标。比较时请核对时间区间和成本假设。',
  full:'最大化',restore:'还原分屏',close:'关闭回测',resize:'调整分屏比例',results:'查看回测',untitled:'独立实验',
 },
 'en-US':{
  home:'Home',recent:'Recent research',runs:'Recent backtests',attention:'Needs attention',active:'Running tasks',more:'View all',start:'Continue working',
  newTopic:'New research',newRun:'New backtest',tasks:'Task center',manage:'Manage manual runs',directory:'Backtest workspace',
  manual:'Manual runs',verification:'Verification',research:'Research runs',evidence:'View evidence',empty:'No records',retry:'Retry',loading:'Loading…',
  winRate:'Win Rate',closedBatchCount:'Closed lots',netProfitFactor:'Net profit factor',noLosses:'No losses',
  noMatchingSale:'No matching sale',noClosingMark:'No closing mark',
  unmatchedHint:'Lots without a matching sale may include write-offs. They are excluded from win rate and net profit factor. Check the final snapshot for holdings. Lots without a sale or closing mark are excluded from average holding days.',
  noClosedTrades:'No lots have closed.',allClosedFlat:'All closed lots broke even. Net profit factor is undefined.',
  closedMetricsHint:'Win rate and net profit factor use net P&L across all closed lots. Flat lots count in the win rate denominator. Net profit factor divides total gains by absolute total losses.',
  experiment:'Experiment',group:'Candidate / trial',total_return:'Return',max_drawdown:'Max drawdown',sharpe:'Sharpe',conditions:'Sample & costs',params:'Parameters',compare:'Experiment comparison',
  annualized_return:'Annualized',win_rate:'Cycle win rate',payoff_ratio:'Payoff ratio',capital_utilization:'Utilization',
  scenario:'Sample and costs',calendar:'Calendar dates',session:'Relative sessions',day:'Day',axis:'Time axis',removeCurve:'Deselect',
  curveHint:'Hover or use the arrow keys for sampled dates and returns. A dash means no observation at that point.',
  compareHint:'Each window and cost scenario has its own ranking. Identical parameters share a candidate number. Win rate counts completed position cycles.',
  activity:'Queued or running',selection:'Selected trials',same:'View parameters',
  reset:'Restore top 5',auto:'Top 5 by sort order',custom:'Manual selection',missing:'Curve or starting capital unavailable',failed:'Curve failed to load',pick:'Select parameter groups',hint:'A dash indicates an unavailable metric. Check date ranges and cost assumptions before comparing.',
  full:'Maximize',restore:'Restore split',close:'Close backtest',resize:'Resize split',results:'View runs',untitled:'Independent experiments',
 }
};
