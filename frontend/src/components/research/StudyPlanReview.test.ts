import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,it} from 'vitest';
import {I18nProvider} from '@/i18n/provider';
import type {ResearchPlan} from '@/types/research-topics';
import StudyPlanReview from './StudyPlanReview';
it('shows frozen normalized signal rules, identity and universe before technical details',()=>{
 const plan:ResearchPlan={id:'plan',topic_id:'topic',revision:1,approved_at:null,created_at:'2026-01-01',spec:{kind:'signal_effectiveness',name:'Study',hypothesis:'Test daily signals',definitions:[{key:'signal',name:'Frozen signal',runtime_artifact_id:'artifact',params:{}}],basket_id:'basket-id',universe_policy:null,window:{startDate:'2024-01-01',endDate:'2024-12-31'},sealed_holdout:null,benchmark_symbol:'SPY',directions:['bullish'],horizons:[1,5,10,20,40],primary_horizon:20,statistics:{seed:1,replicates:10000,block_length:80,alpha:.05},budget:{max_prefix_calls:1000,max_events:1000,max_duration_seconds:7200,max_statistic_cells:100000000}},snapshot:{universe_summary:{basketName:'Frozen universe',symbol_count:17},definitions:[{key:'signal',name:'Frozen signal',runtime:{strategy_type:'candidate_signal',params:{rule:'normalized-rule'}},identity:{runtime_artifact_id:'exact-artifact',artifact_sha256:'artifact-checksum',algorithm_revision:'exact-algorithm'},required_features:['close'],history_length:20,params_hash:'params'}]}};
 const html=renderToStaticMarkup(createElement(I18nProvider,null,createElement(StudyPlanReview,{plan})));
 const main=html.replace(/<details>[\s\S]*?<\/details>/g,'');
 expect(html).toMatch(/<details><summary>[^<]+<\/summary>[\s\S]*?normalized-rule/);
 for(const expected of ['exact-artifact','artifact-checksum','exact-algorithm','Frozen universe','17'])expect(main).toContain(expected);
});
