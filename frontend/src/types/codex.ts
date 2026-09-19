export interface CodexModel {id:string;model:string;displayName:string;isDefault:boolean;defaultReasoningEffort:string;supportedReasoningEfforts:{reasoningEffort:string;description:string}[];}
export interface CodexConfiguration {id:string;conversation_id:string;revision:number;model:string;effort:string;max_auto_turns:number;timeout_seconds:number;created_at:string;}
export type ConfigurationInput=Pick<CodexConfiguration,'model'|'effort'|'max_auto_turns'|'timeout_seconds'>;
export interface CurrentTurn {id:string;status:string;error_code:string|null;}
export interface ChatState {current_turn:CurrentTurn|null;connected:boolean;driver:string|null;paused:boolean;block_reason:string|null;config:CodexConfiguration|null;approved_config:CodexConfiguration|null;approved_plan_id:string|null;auto_turns_used:number;manual_turns_used:number;default_max_auto_turns:number;}
export interface CodexTurn {id:string;conversation_id:string;config_id:string;plan_id:string|null;ai_task_id:string|null;task_version:number|null;generation:number;kind:string;status:string;user_text:string;assistant_text:string;remote_turn_id:string|null;effective_model:string|null;effective_effort:string|null;usage:Record<string,unknown>|null;error_code:string|null;interrupt_requested:boolean;lease_until:string|null;created_at:string;started_at:string|null;completed_at:string|null;}
export interface TurnPage {items:CodexTurn[];total:number;limit:number;offset:number;}
export interface LimitWindow {usedPercent:number;windowDurationMins:number;resetsAt:number;}
export interface RateLimit {limitName?:string|null;primary?:LimitWindow|null;secondary?:LimitWindow|null;}
export interface CodexStatus {available:boolean;authenticated?:boolean;account?:{type:string;email?:string;planType?:string}|null;models?:CodexModel[];rate_limits?:{rateLimits?:RateLimit;rateLimitsByLimitId?:Record<string,RateLimit>}|null;}
export interface CommandResult {id:string;status:string;result:{authUrl?:string;loginId?:string;error_code?:string}|null;}
