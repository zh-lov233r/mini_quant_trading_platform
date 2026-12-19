import type {HistoryCandidateStatus} from '@/types/knowledge';

export function historyCandidateSelectable(status:HistoryCandidateStatus):boolean{
 return status==='unprocessed'||status==='stale';
}

export function parseKnowledgePages(input:string,pageCount:number|null):number[]|null{
 if(!input.trim())return [];
 const parts=input.split(',').map(value=>value.trim());
 if(parts.length>8||parts.some(value=>!/^\d+$/.test(value)))return null;
 const pages=parts.map(Number);
 if(new Set(pages).size!==pages.length||pages.some(value=>!Number.isSafeInteger(value)||value<1||(pageCount!==null&&value>pageCount)))return null;
 return pages.sort((a,b)=>a-b);
}
export function knowledgeBlockReason(reason:string,locale:'zh-CN'|'en-US'):string{
 const labels:Record<string,[string,string]>={
  knowledge_config_required:['待保存提炼配置','Extraction settings required'],
  ai_token_budget_exhausted:['累计自动 Token 预算已用尽','Cumulative automatic token budget exhausted'],
  ai_token_usage_unknown:['存在未知用量，请核对后继续','Unknown token usage requires review'],
  ai_budget_exhausted:['本作业自动回合数达到上限','This job reached its automatic call limit'],
  user_paused:['已由用户暂停','Paused by user'],
  source_changed:['来源已变化，请重新提炼','Source changed; extract a fresh revision'],
  knowledge_merge_not_reducing:['合并未缩小资料，需人工检查','Merging did not reduce the material; review required'],
 };
 return labels[reason]?.[locale==='zh-CN'?0:1]??reason;
}
