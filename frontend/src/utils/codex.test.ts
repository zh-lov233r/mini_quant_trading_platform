import {describe,it,expect} from 'vitest';
import {readCodexUsage,selectEffort} from './codex';
import type {CodexModel} from '@/types/codex';
import {conversationStatus,queueWaitSeconds} from './codex';
import type {ChatState,CodexStatus} from '@/types/codex';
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
describe('durable conversation readiness',()=>{
 const state:ChatState={current_turn:{id:'same-turn',status:'queued',error_code:null,created_at:'2026-10-05T00:00:00Z'},connected:true,driver:'platform_codex',paused:true,block_reason:null,config:null,approved_config:null,approved_plan_id:null,auto_turns_used:0,manual_turns_used:0,default_max_auto_turns:5,token_usage:{automatic:{turns:0,total_tokens:0,unknown_turns:0},manual:{turns:0,total_tokens:0,unknown_turns:0},total:{turns:0,total_tokens:0,unknown_turns:0},max_auto_tokens:null,remaining_tokens:null,overrun_tokens:null}};
 const runtime:CodexStatus={available:false,worker_state:'offline',heartbeat_at:'2026-10-04T23:59:00Z',checked_at:'2026-10-05T00:01:03Z'};
 it('distinguishes stale service from queue, read failure and uncertain execution',()=>{
  expect(conversationStatus(state,runtime,false)).toBe('offline');
  expect(conversationStatus(state,{...runtime,available:true,worker_state:'online'},false)).toBe('queued');
  expect(conversationStatus(state,runtime,true)).toBe('unavailable');
  expect(conversationStatus({...state,current_turn:{...state.current_turn!,status:'uncertain'}},runtime,false)).toBe('uncertain');
  expect(state.current_turn?.id).toBe('same-turn');
  expect(queueWaitSeconds(state.current_turn!.created_at,runtime.checked_at)).toBe(63);
 });
});
