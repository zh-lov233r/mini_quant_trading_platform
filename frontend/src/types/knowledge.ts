export type KnowledgeKind='lesson'|'document';
export type KnowledgeStatus='pending_review'|'published'|'rejected'|'withdrawn'|'stale'|'unavailable'|'superseded';
export interface KnowledgeContent {title:string;summary:string;content:string;strategy_types:string[];tags:string[];applicability:string;limitations:string;conflicts_with:string[];}
export interface KnowledgeItem {id:string;kind:KnowledgeKind;title:string;summary:string;status:KnowledgeStatus;revision:number;current_revision:number;published_revision:number|null;source_project_id:string|null;source_topic_id:string|null;source_fingerprint:string;unavailable_reason:string|null;asset_id:string|null;created_at:string;updated_at:string;}
export interface KnowledgeSource {kind:'research'|'asset';uri:string;project_id:string|null;topic_id:string|null;fingerprint:string;asset_id:string|null;pages:number[]|null;}
export interface KnowledgeDetail extends KnowledgeItem,Omit<KnowledgeContent,'content'> {content:string|null;sources:KnowledgeSource[];review_reason:string|null;withdrawal_reason:string|null;coverage_note:string;}
export interface KnowledgePage<T=KnowledgeItem> {items:T[];total:number;limit:number;offset:number;}
export interface KnowledgeUsage {turns:number;total_tokens:number;unknown_turns:number;}
export interface ExtractionConfig {model:string;effort:string;max_auto_tokens:number;max_auto_turns:number;timeout_seconds:number;}
export interface KnowledgeConfiguration {configured:boolean;config:ExtractionConfig|null;usage:KnowledgeUsage;paused:boolean;block_reason:string|null;}
export interface KnowledgeAsset {id:string;filename:string;kind:string;media_type:string;size_bytes:number;sha256:string;status:string;metadata:Record<string,unknown>;page_count:number|null;needs_selected_pages:boolean;error_code:string|null;}
export interface KnowledgeJob {id:string;kind:'document_extract'|'research_extract'|'history_scan';status:'queued'|'running'|'paused'|'completed'|'failed';needs_call_reconciliation:boolean;block_reason:string|null;title:string;source_project_id:string|null;source_topic_id:string|null;asset_id:string|null;total_steps:number;completed_steps:number;current_step:number;coverage_note:string;usage:KnowledgeUsage;created_at:string;updated_at:string;item_ids:string[];}
export type HistoryCandidateStatus='unprocessed'|'queued'|'extracted'|'stale'|'protected';
export interface HistoryCandidate {topic_id:string;title:string;project_id:string|null;status:HistoryCandidateStatus;already_extracted:boolean;source_fingerprint:string|null;unavailable_reason:string|null;}
