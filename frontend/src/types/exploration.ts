export type Decision='pending'|'keep'|'reject'|'review';
export type Verdict=Decision|'missed'|'baseline';
export type Action=Decision|'force'|'unforce';
export type OfflineSource='srlab'|'native_sweep';
export type RetentionScope='candidate'|'related'|'experiment';
export type RetentionSelection={scope:RetentionScope;candidate_ids:string[];reason:string};
export type RetentionReason={source:'rule'|'manual'|'ai'|'system';reason:string;evidence:string};
export type Screening={decision:Exclude<Verdict,'pending'>;reason:string;source:'fixed'|'pareto'|'analysis'|'baseline'|'srlab';evidence:string};
export type Context={start:string;end:string;cash:number;commission:number;minimum:number;slippage:number;benchmark:string|null;sample?:string;engine:unknown;data:string|null};
export interface Exploration {
  id:string;key:string|null;strategy:string;source:string;title:string;status:string;
  topic_id:string|null;experiment_id:string|null;run_id:string|null;
  candidate_id?:string|null;retention?:RetentionReason[];
  origins:{name:string;batch:string;path:string}[];
  params:Record<string,unknown>;conditions:Context;metrics:Record<string,number|null>;
  ledger:string|null;audit:(Record<string,unknown> & {validation?:string})|null;
  decision:Verdict;manual:boolean;screening:Screening|null;reason:string|null;force_reason:string|null;stale:boolean;
}
