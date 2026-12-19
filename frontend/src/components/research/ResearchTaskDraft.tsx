import type {ResearchTaskDraft as TaskDraft} from '@/types/research-task-drafts';
import {useI18n} from '@/i18n/provider';
import {researchWorkspaceMessages} from '@/i18n/messages/research-workspace';
import {researchPathMessages} from '@/i18n/messages/research-paths';
import ResearchSubjects from './ResearchSubjects';
import styles from '@/styles/Research.module.css';
export default function ResearchTaskDraft({draft}:{draft:TaskDraft}){
 const {locale}=useI18n(),m=researchWorkspaceMessages[locale],proposal=draft.proposal;
 return <section className={styles.stack} aria-label={m.purpose}>
  <h2>{proposal?.title||m.purpose}</h2>{draft.research_kind&&<p>{researchPathMessages[locale][draft.research_kind]} · {draft.research_kind==='diagnosis'?(locale==='zh-CN'?'只分析已有证据，不会运行回测':'Reads existing evidence; does not run backtests'):(locale==='zh-CN'?'批准方案后运行新计算':'Runs new computation after plan approval')}</p>}
  <h3>{m.objects}</h3><ResearchSubjects subjects={draft.subjects}/>
  {draft.handoff_error&&<p role='alert' className={styles.error}>{draft.handoff_error}</p>}
  {proposal?<><h3>{m.objective}</h3><p className={styles.prose}>{proposal.objective}</p><h3>{m.question}</h3><p className={styles.prose}>{proposal.question}</p>{proposal.scope&&<p className={styles.prose}>{proposal.scope}</p>}{proposal.constraints&&<p className={styles.prose}>{proposal.constraints}</p>}{proposal.open_questions.length>0&&<ul>{proposal.open_questions.map((question,index)=><li key={index}>{question}</li>)}</ul>}<details><summary>{locale==='zh-CN'?'讨论摘要':'Discussion summary'}</summary><p className={styles.prose}>{proposal.discussion_summary||m.unknown}</p></details></>:<p className={styles.muted}>{m.clarifying}</p>}
 </section>;
}
