import type {ResearchEvidence,ResearchSource,ResearchListItem} from './research-topics';
export interface ProjectInput {name:string;goal:string;background:string;scope:string;}
export interface ResearchProject extends ProjectInput {id:string;last_activity_at:string;summary_preview:string|null;navigation_title:string;revision:number;current_summary_id:string|null;created_at:string;updated_at:string;archived_at:string|null;topic_count:number;attention_count:number;progressing_count:number;}
export interface ProjectSummaryContent {findings:{text:string;evidence_refs:string[]}[];uncertainties:string[];questions:string[];next_steps:string[];coverage_note:string;}
export interface ProjectSummary {id:string;project_id:string;revision:number;project_revision:number;turn_id:string;content:ProjectSummaryContent|null;sources:{uri:string;topic_id:string;fingerprint:string}[];created_at:string;stale:boolean;unavailable_reason:string|null;}
export interface ProjectDetail {project:ResearchProject;current_summary:ProjectSummary|null;counts:Record<string,number>;previews:Record<string,ResearchListItem[]>;overview:import('./project-workbench').ProjectOverview;}
export interface ProjectPage {items:ResearchProject[];total:number;limit:number;offset:number;}
export interface SummaryPage {items:ProjectSummary[];total:number;limit:number;offset:number;}
export interface ProjectEvidencePage {items:{topic_id:string;title:string;source:ResearchSource;conclusion:{text:string;evidence_refs:string[]}|null;evidence:ResearchEvidence[]}[];total:number;limit:number;offset:number;}

export interface ResearchNavigationItem {
 creation_origin:import('./research-topics').CreationOrigin;
 entry_id:string;draft_id:string|null;topic_id:string|null;project_id:string;kind:'draft'|'topic';title:string;
 current_project_id:string|null;project_name:string|null;intake_project_id:string|null;archived:boolean;snippet:string|null;
 stage:string;notice:import('./research-topics').ResearchGuide['notice'];ai_state:string;needs_attention:boolean;progressing:boolean;last_activity_at:string;
}
export interface ResearchNavigationPage {items:ResearchNavigationItem[];total:number;limit:number;offset:number;}
