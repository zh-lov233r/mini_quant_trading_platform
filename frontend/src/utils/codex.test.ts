import {describe,it,expect} from 'vitest';
import {readCodexUsage,selectEffort} from './codex';
import type {CodexModel} from '@/types/codex';
const model:CodexModel={id:'dynamic',model:'dynamic',displayName:'Dynamic model',isDefault:true,defaultReasoningEffort:'medium',supportedReasoningEfforts:[{reasoningEffort:'medium',description:'Medium'},{reasoningEffort:'high',description:'High'}]};
describe('model effort selection',()=>{it('preserves supported effort and otherwise uses the model recommendation',()=>{expect(selectEffort(model,'high')).toBe('high');expect(selectEffort(model,'ultra')).toBe('medium');});});
describe('readable token usage',()=>{
 it('keeps the last call separate from the conversation total without double-counting subsets',()=>{
  const usage=readCodexUsage({last:{totalTokens:32398,inputTokens:32144,outputTokens:254,cachedInputTokens:30976,reasoningOutputTokens:50,cacheWriteInputTokens:0},total:{totalTokens:358866},modelContextWindow:258400});
  expect(usage.last).toEqual({totalTokens:32398,inputTokens:32144,outputTokens:254,cachedInputTokens:30976,reasoningOutputTokens:50,cacheWriteInputTokens:0});
  expect(usage.total.totalTokens).toBe(358866);expect(usage.contextWindow).toBe(258400);
 });
 it('preserves zero and treats missing or malformed metrics as unknown without borrowing totals',()=>{
  const usage=readCodexUsage({last:{inputTokens:0,outputTokens:'42',cachedInputTokens:-1,reasoningOutputTokens:NaN,cacheWriteInputTokens:1.5},total:{totalTokens:99},modelContextWindow:Infinity});
  expect(usage.last).toEqual({totalTokens:null,inputTokens:0,outputTokens:null,cachedInputTokens:null,reasoningOutputTokens:null,cacheWriteInputTokens:null});
  expect(usage.contextWindow).toBeNull();expect(readCodexUsage({last:[],total:{totalTokens:99}}).last.totalTokens).toBeNull();
 });
});
