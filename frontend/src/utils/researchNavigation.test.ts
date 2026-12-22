import { describe, expect, it } from 'vitest';
import { researchActionHref,defaultChatExpanded, defaultResearchTab, researchView, pageOffset, safeExperimentReturn } from './researchNavigation';
import { compareTrialGroups, selectedCandidates, toggleCandidate } from './researchComparison';
import type { ExperimentCandidate, ExperimentTrial } from '@/types/research';
describe('research navigation and comparison', () => {
  it('selects a view from the entry phase and notice', () => {
    expect(defaultResearchTab('approval')).toBe('plan'); expect(defaultResearchTab('completed')).toBe('conclusion');
    expect(defaultResearchTab('cancelled')).toBe('evidence'); expect(defaultResearchTab('engineering')).toBe('plan');
    expect(defaultResearchTab('planning')).toBe('discussion');
    expect(defaultResearchTab('experiment')).toBe('evidence');
    expect(defaultResearchTab('planning','awaiting_approval')).toBe('plan');
    expect(defaultResearchTab('blocked')).toBe('activity');
    expect(defaultResearchTab('experiment','failed')).toBe('activity');
    expect(defaultChatExpanded('analysis')).toBe(true); expect(defaultChatExpanded('experiment')).toBe(false);
    expect(researchView('bad')).toBe('attention'); expect(pageOffset('-20')).toBe(0); expect(pageOffset('41')).toBe(40);
  });
  it('restores only the persisted owning experiment', () => {
    const base = '/research/experiments/e';
    expect(safeExperimentReturn(`${base}?round=all&candidates=a,b&compare=1`, 'e')).toBe(`${base}?round=all&candidates=a,b&compare=1`);
    for (const url of ['https://evil.test'+base, '//evil.test'+base, '/research/experiments/other', '/research/experiments/e/../other']) expect(safeExperimentReturn(url, 'e')).toBe(base);
  });
  it('bounds cross-round selection and ignores candidates from another experiment', () => {
    const candidates = ['a','b','c','d','e'].map((id, i): ExperimentCandidate => ({id,experimentId:'x',roundId:`r${i}`,ordinal:i,overrides:{},params:{},paramsHash:id,rationale:null,aggregateMetrics:{},paretoRank:null,promotedStrategyId:null,isBaseline:false}));
    expect(selectedCandidates('a,b,other,c,d,e', candidates).map(c => c.id)).toEqual(['a','b','c']);
    expect(toggleCandidate(['a','b','c','d'], 'e')).toEqual(['a','b','c','d']); expect(toggleCandidate(['a','b'], 'a')).toEqual(['b']);
  });
  it('aligns actual windows and costs without conflating missing or failed results', () => {
    const trial: ExperimentTrial = {id:'t',trialKey:'t',ordinal:1,status:'failed',sampleKind:'out_of_sample',costScenario:'base',params:{},paramsHash:'p',windowStart:'2024-01-01',windowEnd:'2024-12-31',costConfig:{slippageBps:5},backtestRunId:null,backtestDeletedAt:null,candidateId:'a',metrics:{total_return:null},attempt:1,errorCode:null,errorMessage:null,cancelRequestedAt:null};
    const differentCost = {...trial,id:'u',candidateId:'b',costConfig:{slippageBps:10}};
    const differentWindow = {...trial,id:'v',windowEnd:'2024-10-01'};
    expect(compareTrialGroups([trial,differentCost,differentWindow], ['a','b'], '', '').length).toBe(3);
    expect(compareTrialGroups([trial], ['a'], 'in_sample', '')).toEqual([]);
    expect(compareTrialGroups([trial], ['a'], '', '')[0][1][0].metrics.total_return).toBeNull();
  });
});

it('requires a unique completed matching baseline and preserves missing metrics', async () => {
  const {baselineMetricDelta} = await import('./researchComparison');
  const trial: ExperimentTrial = {id:'candidate',trialKey:'candidate',ordinal:1,status:'completed',sampleKind:'out_of_sample',costScenario:'base',params:{},paramsHash:'p',windowStart:'2024-01-01',windowEnd:'2024-12-31',costConfig:{slippageBps:5},backtestRunId:null,backtestDeletedAt:null,candidateId:'candidate',metrics:{total_return:.15},attempt:1,errorCode:null,errorMessage:null,cancelRequestedAt:null};
  const baseline = {...trial,id:'baseline',candidateId:'baseline',metrics:{total_return:.1}};
  expect(baselineMetricDelta(trial,[baseline],'total_return')).toBeCloseTo(.05);
  for (const rows of [[],[baseline,baseline],[{...baseline,status:'failed'}],[{...baseline,windowEnd:'2024-10-01'}],[{...baseline,metrics:{total_return:null}}]]) expect(baselineMetricDelta(trial,rows,'total_return')).toBeNull();
});

it('routes project actions to the exact topic and its required panel',()=>{
 expect(researchActionHref('topic/id','discussion')).toBe('/research/topic%2Fid?tab=discussion');
 expect(researchActionHref('topic','engineering')).toBe('/research/topic?tab=plan');
 expect(researchActionHref('topic','progress')).toBe('/research/topic?tab=evidence');
 expect(researchActionHref('topic','conclusion')).toBe('/research/topic?tab=conclusion');
});
