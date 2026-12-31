import {expect,it} from 'vitest';
import type {CatalogItem} from '@/types/backtest';
import {catalogHref,curveSelection,groupExperiments,parameterDifferences,returns,pct,trialLabel} from './catalog';

it('routes by ownership and only offers evidence for an unpersisted attempt',()=>{
  const row={topic_id:'t',experiment_id:'e',source:'verification',run_id:'r'} as CatalogItem;
  expect(catalogHref(row,'home')).toBe('/research/t?tab=evidence&experiment=e&run=r');
  expect(catalogHref({...row,source:'manual'},'home')).toBe('/backtests?run=r');
  expect(catalogHref({...row,run_id:null},'directory')).toBe('/research/t?tab=evidence&experiment=e');
  expect(groupExperiments([{...row,count:8},{...row,experiment_id:'e2',count:12}])[0][1].reduce((n,r)=>n+r.count!,0)).toBe(20);
});
it('retains explicit choices, including an empty selection',()=>{
  const sorted=[60,3,5,7,4,1];
  expect(curveSelection(sorted,null)).toEqual([60,3,5,7,4]);
  expect(curveSelection(sorted,[1,3])).toEqual([1,3]);
  expect(curveSelection(sorted,[])).toEqual([]);
});
it('measures against starting capital without substituting missing observations',()=>{
  const points=[{ts:'2026-01-05',equity:125}];
  expect(returns(points,100)[0].y).toBe(25);
  expect(returns(points,null)).toEqual([]);
  expect(pct(null)).toBe('—');
});

it('applies experiment-wide differences even on a one-trial page',()=>{
  expect(parameterDifferences({signal:{days:10,filter:true},risk:{cap:.1}},['signal.days','stop']))
    .toBe('signal.days=10 · stop=—');
});
it('aligns sessions before downsampling and preserves the New York calendar date',()=>{
  const points=[{ts:'2025-06-03T02:00:00Z',equity:120,trading_day:47}];
  expect(returns(points,100,'session')[0]).toMatchObject({x:47,date:'2025-06-02'});
  expect(returns(points,100,'calendar')[0].x).toBe(Date.parse('2025-06-02'));
  expect(returns([{ts:'2025-06-02',equity:125}],100,'session')).toEqual([]);
  expect(trialLabel({candidate_number:1,ordinal:0} as CatalogItem,true)).toBe('候选 1 · 试验 #1');
});
