import type {StrategyType} from './strategy';

export type ProjectStrategyPurpose='baseline'|'optimize'|'compare'|'outcome';
export interface ProjectStrategyLink {purpose:ProjectStrategyPurpose;note:string;revision:number;}
export interface ProjectStrategyVersion {
  strategy_id:string;strategy_type:StrategyType;version:number;status:string;is_current:boolean;
  algorithm_revision:number|null;execution_unavailable_reason:string|null;
  manual_link:ProjectStrategyLink|null;
  derived:{kind:'research'|'adopted'|'paper';id:string;title:string;href:string}[];
}
export interface ProjectStrategyFamily {strategy_key:string;name:string;current_version:number|null;current_strategy_id:string|null;versions:ProjectStrategyVersion[];}
export interface ProjectStrategyPage {items:ProjectStrategyFamily[];total:number;version_count:number;limit:number;offset:number;}
export interface ProjectTokenBucket {turns:number;total_tokens:number;unknown_turns:number;}
export interface ProjectOverview {
 strategies:{family_count:number;version_count:number;manual_version_count:number;unavailable_version_count:number};
 paper:{total:number;draft:number;active:number;archived:number;attention_count:number};
 computation:{scheduled:number;completed:number;failed:number;cancelled:number};
 tokens:{automatic:ProjectTokenBucket;manual:ProjectTokenBucket;total:ProjectTokenBucket};
 knowledge:{pending_review:number;published:number;stale:number;unprocessed_sources:number};
}
export interface ProjectPaperAllocation {id:string;strategy_id:string;strategy_key:string;strategy_name:string;strategy_version:number;strategy_type:string;algorithm_revision:number|null;execution_unavailable_reason:string|null;status:string;allocation_pct:number;capital_base:number|null;allow_fractional:boolean;auto_run_enabled:boolean;notes:string|null;}
export interface ProjectPaperPortfolio {
 id:string;project_id:string;project_name:string;paper_account_id:string;paper_account_name:string;paper_account_status:string;
 name:string;description:string|null;status:'draft'|'active'|'archived';created_at:string;updated_at:string;allocations:ProjectPaperAllocation[];
 latest_run:{id:string;strategy_id:string;strategy_version:number;status:string;trade_date:string|null;requested_at:string;project_id:string|null;portfolio_id:string|null;execution_status:string|null;execution_counts:Record<string,number>;execution_errors:string[]}|null;
 run_count:number;project_run_count:number;unattributed_run_count:number;other_project_run_count:number;
 reconciliation:{status:string|null;checked_at:string|null;last_success_at:string|null;isolation_status:string|null;error:string|null};
}
export interface ProjectPaperPage {project_id:string;items:ProjectPaperPortfolio[];total:number;limit:number;offset:number;}
