import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {afterEach,expect,it,vi} from 'vitest';
import type {AdaptiveResearchPlan} from '@/types/research-topics';
import ResearchPlanPersistence from './ResearchPlanPersistence';
import {researchPersistenceMessages} from '@/i18n/messages/research-persistence';

const language=vi.hoisted(()=>({locale:'zh-CN' as 'zh-CN'|'en-US'}));
vi.mock('@/i18n/provider',()=>({useI18n:()=>({locale:language.locale})}));
afterEach(()=>{language.locale='zh-CN';});
const plan:AdaptiveResearchPlan={id:'plan',topic_id:'topic',revision:1,approved_at:null,created_at:'2026-11-23',
 spec:{name:'Scope',hypothesis:'Frozen trading rules',strategy_type:'support_resistance',strategy_id:'strategy',strategy_overrides:{},basket_id:'basket',universe_policy:null,in_sample:{startDate:'2024-01-01',endDate:'2024-12-31'},out_of_sample:{startDate:'2025-01-01',endDate:'2025-12-31'},sealed_holdout:null,initial_cash:100000,benchmark_symbol:'SPY',cost_scenarios:[],search_policy:{maxRounds:1,maxTrials:13,objectives:[]},parameter_space:{},initial_candidates:[],stop_policy:{}},
 snapshot:{strategy:{id:'strategy',version:1,strategy_type:'support_resistance',algorithm_revision:12,params:{}},universe_summary:{symbol_count:1},initial_trial_count:12,discovery_budget:12,holdout_reserved:0}};

it('defaults proposals to summary and makes the storage tradeoff visible in both languages',()=>{
 for(const locale of ['zh-CN','en-US'] as const){language.locale=locale;const m=researchPersistenceMessages[locale];
  const html=renderToStaticMarkup(createElement(ResearchPlanPersistence,{plan,onSaved:async()=>{}}));
  expect(html).toContain(m.summary);expect(html).toContain(m.summaryNote);expect(html).toContain(m.proposal);
  expect(html).toContain('role="combobox"');expect(html).toContain(m.save);
 }
});
it('shows full persistence as frozen without editing controls for an approved revision',()=>{
 const approved={...plan,approved_at:'2026-11-23T00:00:00Z',spec:{...plan.spec,persist_level:'full' as const}};
 for(const locale of ['zh-CN','en-US'] as const){language.locale=locale;const m=researchPersistenceMessages[locale];
  const html=renderToStaticMarkup(createElement(ResearchPlanPersistence,{plan:approved,onSaved:async()=>{}}));
  expect(html).toContain(m.full);expect(html).toContain(m.fullNote);expect(html).toContain(m.frozen);
  expect(html).not.toContain('role="combobox"');expect(html).not.toContain(m.save);
 }
});
it('keeps runtime artifact evidence separate from native persistence choices',()=>{
 const artifact={...plan,spec:{...plan.spec,runtime_artifact_id:'artifact'}};
 for(const locale of ['zh-CN','en-US'] as const){language.locale=locale;const m=researchPersistenceMessages[locale];
  const html=renderToStaticMarkup(createElement(ResearchPlanPersistence,{plan:artifact,onSaved:async()=>{}}));
  expect(html).toContain(m.artifact);expect(html).not.toContain('role="combobox"');expect(html).not.toContain(m.save);
 }
});
