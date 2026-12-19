import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,it} from 'vitest';
import {I18nProvider} from '@/i18n/provider';
import type {AdaptiveResearchPlan,ResearchBudget} from '@/types/research-topics';
import {PlanReview,BudgetSummary,PlannedTrialBudget} from './WorkspacePanels';
import ResearchSubjects from './ResearchSubjects';
const plan:AdaptiveResearchPlan={id:'p',topic_id:'t',revision:6,approved_at:null,created_at:'2026-10-04',spec:{name:'Support study',hypothesis:'Long research explanation',strategy_type:'support_resistance',strategy_id:null,strategy_overrides:{},basket_id:null,universe_policy:null,in_sample:{startDate:'2024-01-01',endDate:'2024-12-31'},out_of_sample:{startDate:'2025-01-01',endDate:'2025-12-31'},sealed_holdout:{startDate:'2026-01-01',endDate:'2026-09-30'},initial_cash:100000,benchmark_symbol:'SPY',cost_scenarios:[],search_policy:{maxRounds:1,maxTrials:15,objectives:[]},parameter_space:{},initial_candidates:[{overrides:{}},{overrides:{'signal.pivot_right_bars':4}}],stop_policy:{}},snapshot:{strategy:{id:null,version:1,strategy_type:'support_resistance',algorithm_revision:11,params:{}},universe_summary:{symbol_count:4895},initial_trial_count:12,discovery_budget:12,holdout_reserved:2,verification_reserved:1,execution_protocol:{candidate_selection:'pareto_rank_then_params_hash',objectives:[],metric_basis:'completed base-cost out-of-sample trials'},preflight:{status:'blocked',checked_at:'2026-10-05T01:00:00Z',checks:[{code:'duplicate_actions',status:'blocked',message:'Duplicate corporate actions require repair',details:{groups:42}}],latest_observed_date:'2026-10-02',latest_research_ready_date:null,scope_fingerprint:'scope'}}};
const render=(element:ReturnType<typeof createElement>)=>renderToStaticMarkup(createElement(I18nProvider,null,element));
it('shows actual protocol, candidates and blocked readiness while folding long prose',()=>{
 const html=render(createElement(PlanReview,{plan,previous:null}));
 expect(html).toMatch(/<details><summary>[^<]+<\/summary><p[^>]*>Long research explanation/);
 const main=html.replace(/<details>[\s\S]*?<\/details>/g,'');
 for(const expected of ['Pareto','hash','Duplicate corporate actions','2026-10-02','2026-09-30','4'])expect(main).toContain(expected);
});
it('retains failed/cancelled spending when showing a new plan budget',()=>{
 const budget:ResearchBudget={limit:15,allocated:0,completed:0,failed:0,cancelled:0,holdout_reserved:2,verification_reserved:1,remaining:12,deadline:null,expired:false,approved:false};
 const html=render(createElement(BudgetSummary,{budget,cumulative:{allocated:24,completed:0,failed:12,cancelled:12,plan_count:5}}));
 expect(html).toContain('24');expect(html).toContain('39');expect(html).toContain('12');
});
it('collapses long before/after prose while retaining the trial-limit change in the visible table',()=>{
 const previous={...plan,revision:4,spec:{...plan.spec,hypothesis:'Previous prose '.repeat(180),search_policy:{...plan.spec.search_policy,maxTrials:12}}};
 const current={...plan,spec:{...plan.spec,hypothesis:'New prose '.repeat(220)}};
 const html=render(createElement(PlanReview,{plan:current,previous}));
 expect(html.match(/<summary>完整变更文本/g)).toHaveLength(2);
 const visible=html.replace(/<details>[\s\S]*?<\/details>/g,'');
 expect(visible).not.toContain('Previous prose');expect(visible).not.toContain('New prose');
 expect(visible).toMatch(/title="search_policy.maxTrials"[\s\S]*?<td>12<\/td><td>15<\/td>/);
});
it('shows planned initial plus holdout spending separately from the unscheduled reserve',()=>{
 const html=render(createElement(PlannedTrialBudget,{plan,cumulative:{allocated:24,completed:0,failed:12,cancelled:12,plan_count:5}}));
 expect(html).toContain('<dt>此次新增计划</dt><dd>14</dd>');expect(html).toContain('<dt>计划执行后累计预计</dt><dd>38</dd>');
 expect(html).toContain('<dt>未计划执行的上限预留</dt><dd>1</dd>');expect(html).toContain('并非保证运行量');
});
it('keeps an unknown historical identity visible and links current-rule study separately',()=>{
 const html=render(createElement(ResearchSubjects,{subjects:[{kind:'strategy',id:'legacy-id',name:'Legacy',version:1,strategy_type:'support_resistance',algorithm_revision:null,execution_status:'algorithm_unknown'}]}));
 expect(html).toContain('Legacy');expect(html).toContain('strategy_type=support_resistance');expect(html).toContain('context_id=legacy-id');expect(html).toContain('未知');expect(html).not.toContain('revision 11');
});
