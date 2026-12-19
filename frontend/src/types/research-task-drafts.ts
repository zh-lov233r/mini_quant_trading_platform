import type {ContextReference} from './research-context';
import type {ConfigurationInput,ChatState} from './codex';
import type {ResearchKind} from './research-topics';

export type ResearchSubjectInput = {kind:'strategy_type';strategy_type:string}|{kind:'strategy';id:string}|{kind:'backtest';id:string}|{kind:'idea';description:string};
export interface ResearchSubject {kind:ResearchSubjectInput['kind'];id?:string;name?:string;description?:string;strategy_type?:string;version?:number;strategy_key?:string;strategy_id?:string;unavailable_reason?:string;algorithm_revision?:string|number|null;strategy_snapshot?:{strategy_type:string;algorithm_revision:string|number|null;params:Record<string,unknown>};execution_status?:"ready"|"algorithm_unknown"|"algorithm_unavailable";}
export interface ResearchTaskProposal {requires_new_computation:boolean;title:string;question:string;objective:string;scope:string;constraints:string;open_questions:string[];discussion_summary:string;}
export interface ResearchTaskDraft {
 id:string;project_id:string;source_topic_id:string|null;revision:number;research_kind:ResearchKind|null;subjects:ResearchSubject[];
 initial_text:string;proposal:ResearchTaskProposal|null;topic_id:string|null;initial_turn_id:string|null;
 handoff_status:'intake'|'waiting'|'ready'|'blocked';handoff_error:string|null;created_at:string;updated_at:string;
}
export interface ResearchDraftPage {items:ResearchTaskDraft[];total:number;limit:number;offset:number;}
export interface StartResearchInput {context_references?:ContextReference[];project_id?:string;source_topic_id?:string;text:string;configuration:ConfigurationInput;subjects?:ResearchSubjectInput[];}
export interface ResearchDiscussionStarted {project_id:string;draft_id:string;turn_id:string;}
export interface ResearchDraftScope {projectId:string;draftId:string;}
export interface ResearchDraftWorkspace {draft:ResearchTaskDraft;conversation_id:string;conversation_kind:'project'|'topic';chat:ChatState;}
