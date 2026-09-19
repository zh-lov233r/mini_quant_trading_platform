import type {CodexModel} from '@/types/codex';
export function selectEffort(model:CodexModel,previous:string){return model.supportedReasoningEfforts.some(e=>e.reasoningEffort===previous)?previous:model.defaultReasoningEffort;}

const tokenFields=['totalTokens','inputTokens','outputTokens','cachedInputTokens','cacheWriteInputTokens','reasoningOutputTokens'] as const;
export function readCodexUsage(value:Record<string,unknown>){
 const count=(value:unknown)=>typeof value==='number'&&Number.isSafeInteger(value)&&value>=0?value:null;
 function breakdown(value:unknown){
  const data=value&&typeof value==='object'&&!Array.isArray(value)?value as Record<string,unknown>:{};
  return Object.fromEntries(tokenFields.map(key=>[key,count(data[key])])) as Record<typeof tokenFields[number],number|null>;
 }
 return {last:breakdown(value.last),total:breakdown(value.total),contextWindow:count(value.modelContextWindow)};
}
