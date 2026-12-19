import type {ContextKind} from '@/types/research-context';
export const categoryKinds:ContextKind[]=['strategy_type','strategy','backtest'];
export const versionKinds:ContextKind[]=['strategy','backtest','plan','document'];
export function contextDateRange(from:string,to:string){
 const start=from?new Date(`${from}T00:00:00`):null,end=to?new Date(`${to}T00:00:00`):null;
 if(end)end.setDate(end.getDate()+1);
 const valid=(!start||Number.isFinite(start.getTime()))&&(!end||Number.isFinite(end.getTime()))&&(!start||!end||start<end);
 return {valid,created_from:valid?start?.toISOString():undefined,created_before:valid?end?.toISOString():undefined};
}
