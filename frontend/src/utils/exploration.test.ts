import {describe,expect,it} from 'vitest';
import type {Exploration} from '@/types/exploration';
import {compareMetric,grid,scalarParams,state} from './exploration';

const base:Exploration={id:'b',key:null,topic_id:null,experiment_id:null,run_id:null,source:'srlab',
  strategy:'support_resistance',status:'completed',decision:'pending',manual:false,screening:null,stale:false,reason:null,force_reason:null,
  origins:[],ledger:null,audit:null,title:'B',metrics:{total_return:.2981},
  params:{signal:{min_strength_score:70,zone_half_width_atr:.5},lab:{width:.45},risk:{position_size_pct:.15}},
  conditions:{start:'2018-01-01',end:'2026-12-18',cash:100000,benchmark:'SPY',commission:1,minimum:0,slippage:5,engine:null,data:null}};

describe('exploration map',()=>{
  it('keeps all conditions in a cell and never fills missing axes with zeros',()=>{
    const result=grid([base,{...base,id:'stress'},{...base,params:{}}],'signal.min_strength_score','risk.position_size_pct');
    expect(result.cells.get('70:0.15')?.map(r=>r.id)).toEqual(['b','stress']);
    expect(result.missing).toBe(1);
    expect(scalarParams(base)['signal.zone_half_width_atr']).toBe(.45);
  });
  it('marks changed inputs and pending retests without promoting failed runs',()=>{
    expect(state({...base,decision:'missed'})).toBe('missed');
    expect(state({...base,decision:'baseline'})).toBe('baseline');
    expect(state({...base,stale:true})).toBe('review');
    expect(state({...base,decision:'reject',stale:true})).toBe('review');
    expect(state({...base,decision:'reject'})).toBe('reject');
    expect(state({...base,decision:'reject',force_reason:'retest'})).toBe('review');
    expect(state({...base,decision:'keep',status:'failed'})).toBe('incomplete');
  });
  it('ranks available values first, keeping real zeroes ahead of missing metrics',()=>{
    const rows=[base,{...base,id:'zero',metrics:{win:0,max_drawdown:0}},{...base,id:'other',metrics:{win:.4,max_drawdown:.1}}];
    expect(rows.sort(compareMetric('win')).map(r=>r.id)).toEqual(['other','zero','b']);
    expect(rows.sort(compareMetric('max_drawdown')).map(r=>r.id)).toEqual(['zero','other','b']);
  });
});
