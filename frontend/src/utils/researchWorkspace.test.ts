import { describe,it,expect } from 'vitest';
import { evidenceHref,metricName,metricValue,metricUnavailableReason,parameterName,parameterValue,phaseText,nextAction,planChanges } from './researchWorkspace';
import type { ResearchPlan } from '@/types/research-topics';
const plan:ResearchPlan={id:'p',topic_id:'t',revision:1,approved_at:'2026-09-01',created_at:'2026-09-01',spec:{name:'Study',hypothesis:'Test',strategy_type:'mean_reversion',strategy_id:'s',strategy_overrides:{},basket_id:'b',universe_policy:null,in_sample:{startDate:'2024-01-01',endDate:'2024-06-30'},out_of_sample:{startDate:'2024-07-01',endDate:'2024-12-31'},sealed_holdout:null,initial_cash:100000,benchmark_symbol:null,cost_scenarios:[],search_policy:{maxRounds:2,maxTrials:12,objectives:[]},parameter_space:{'signal.zscore_entry':[1.5,2]},initial_candidates:[],stop_policy:{}},snapshot:{strategy:{id:'s',version:1,strategy_type:'mean_reversion',algorithm_revision:1,params:{}},universe_summary:{symbol_count:1,basketName:'A'},initial_trial_count:4,discovery_budget:12,holdout_reserved:0}};
describe('Research presentation',()=>{
 it('keeps waiting stages actionable in both languages',()=>{
  for(const locale of ['zh-CN','en-US'] as const){expect(phaseText('planning',locale)).not.toBe(phaseText('analysis',locale));expect(nextAction('review_plan',locale)).not.toBe(nextAction('resolve_blocker',locale));}
 });
 it('formats ratios and missing metrics without fabricating zeroes',()=>{
  expect(metricValue('oos_total_return',.1234,'en-US')).toBe('12.34%');expect(metricValue('sharpe',1.234,'en-US')).toBe('1.23');expect(metricValue('total_return',null,'en-US')).toBe('—');
  expect(parameterName('signal.zscore_entry','zh-CN')).toContain('Z-score');expect(parameterValue('signal.zscore_entry',[1.5,2],'en-US')).toBe('1.5 / 2');
 });
 it('labels and formats closed-lot metrics and unavailable reasons in both languages',()=>{
  expect(metricName('oos_profit_factor','zh-CN')).toBe('净获利因子');
  expect(metricName('closed_batch_count','en-US')).toBe('Closed lots');
  expect(metricValue('oos_win_rate',.4567,'en-US')).toBe('45.67%');
  expect(metricValue('profit_factor',1.2346,'zh-CN')).toBe('1.235');
  expect(metricValue('profit_factor',0,'en-US')).toBe('0.000');
  expect(metricUnavailableReason('no_losing_trades','zh-CN')).toBe('无亏损');
  expect(metricUnavailableReason('no_closed_trades','en-US')).toContain('No lots');
  expect(metricUnavailableReason('all_closed_trades_flat','zh-CN')).toContain('全部持平');
 });
 it('explains an uncomputed delisting counterfactual without turning null into zero',()=>{
  expect(metricValue('delisting_last_close_sensitivity',null,'zh-CN')).toBe('—');
  expect(metricUnavailableReason('counterfactual_not_simulated','zh-CN')).toContain('未模拟');
  expect(metricUnavailableReason('counterfactual_not_simulated','en-US')).toContain('not simulated');
  expect(metricUnavailableReason(undefined,'en-US')).toBe('');
 });
 it('links each evidence type and suppresses unavailable or sealed targets',()=>{
  expect(evidenceHref({kind:'backtest',id:'r',available:true,status:'completed'})).toBe('/backtests/r');expect(evidenceHref({kind:'experiment',id:'e',available:true,status:'completed'})).toBe('/research/experiments/e');
  expect(evidenceHref({kind:'backtest',id:'r',available:false,status:'missing'})).toBeNull();expect(evidenceHref({kind:'backtest',id:'r',available:true,status:'sealed'})).toBeNull();
 });
 it('compares budget, window, candidate and algorithm changes against approved values',()=>{
  const current=structuredClone(plan);current.revision=2;current.spec.search_policy.maxTrials=16;current.spec.out_of_sample.endDate='2025-01-01';current.snapshot.strategy.algorithm_revision=2;current.spec.parameter_space['signal.zscore_entry']=[1,2];
  expect(planChanges(current,plan).map(c=>c.key).sort()).toEqual(['algorithm_revision','out_of_sample.endDate','parameter_space.signal.zscore_entry','search_policy.maxTrials']);expect(planChanges(current,null)).toEqual([]);expect(planChanges(plan,structuredClone(plan))).toEqual([]);
 });
 it('shows persistence changes while treating an omitted level as the summary default',()=>{
  const current=structuredClone(plan);current.spec.persist_level='summary';expect(planChanges(current,plan)).toEqual([]);
  current.spec.persist_level='full';expect(planChanges(current,plan)).toEqual([{key:'persist_level',before:'summary',after:'full'}]);
 });
});
