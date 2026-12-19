export type ContextKind='file'|'strategy_type'|'strategy'|'backtest'|'plan'|'analysis'|'study'|'document';
export interface ContextReference {kind:ContextKind;id?:string;strategy_type?:string;revision?:number;pages?:number[];}
export interface ContextScope {kind:'draft'|'topic';id:string;}
export interface ContextItem {reference:ContextReference;title:string;status:string;summary:Record<string,unknown>|string;strategy_type?:string|null;version?:number|null;description?:string|null;unavailable_reason?:string|null;created_at?:string|null;}
export type DocumentKind='markdown'|'table'|'code';
export interface DocumentTable {columns:{key:string;name:string;type:'string'|'number'|'boolean'}[];rows:Record<string,string|number|boolean|null>[];}
export interface ResearchDocument {id:string;kind:DocumentKind;title:string;revision:number;content:string|DocumentTable;language?:string|null;sources:ContextReference[];created_at?:string;updated_at?:string;current_revision:number;editable:boolean;}
export interface DocumentCard {id:string;kind:string;title:string;revision:number;status:string;reference:ContextReference;unavailable_reason?:string|null;}
export interface TurnArtifact extends ContextItem {document_id?:string;revision?:number;}
export interface ResearchContext {scope_kind:ContextScope['kind'];scope_id:string;revision:number;items:ContextItem[];documents:DocumentCard[];}
export interface ContextObjectPage {items:ContextItem[];total:number;limit:number;offset:number;}
export interface ContextFile {id:string;filename:string;kind:'text'|'table'|'pdf'|'image';media_type:string;size_bytes:number;sha256:string;status:'ready'|'failed';metadata:{text_pages?:number[];page_count?:number;sheets?:{name:string;rows:number;columns:number}[];width?:number;height?:number;text_available?:boolean};error_code?:string|null;error_message?:string|null;created_at:string;expires_at?:string|null;}
export interface ContextFileContent {file_id:string;kind:ContextFile['kind'];page?:number;sheet?:string;offset:number;total:number;text?:string;columns?:string[];rows?:unknown[][];row_numbers?:number[];line_numbers?:number[];missing_formula_cells?:unknown[];next_offset?:number|null;}

export interface ContextSearchFilters {strategy_type?:string;selection?:'all'|'added'|'unadded';version?:number;created_from?:string;created_before?:string;selected?:ContextReference[];}
