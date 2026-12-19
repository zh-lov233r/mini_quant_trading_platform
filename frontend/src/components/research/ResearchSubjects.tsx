import Link from '@/components/workspace/WorkspaceLink';
import type {ResearchSubject} from '@/types/research-task-drafts';
import {useI18n} from '@/i18n/provider';
import {researchWorkspaceMessages} from '@/i18n/messages/research-workspace';
import {getStrategyCategoryPresentation,isStrategyType} from '@/utils/strategy';
import styles from './ResearchWorkspace.module.css';
export default function ResearchSubjects({subjects}:{subjects:ResearchSubject[]}){
 const {locale}=useI18n(),m=researchWorkspaceMessages[locale];
 if(!subjects.length)return <p>{m.noObjects}</p>;
 return <div className={styles.objects}>{subjects.map((subject,index)=>{
  const label=subject.name||subject.description||(subject.strategy_type&&isStrategyType(subject.strategy_type)?getStrategyCategoryPresentation(subject.strategy_type,locale).label:subject.id)||m.unknown;
  const href=subject.kind==='strategy'&&subject.id?`/strategies/${subject.id}`:subject.kind==='backtest'&&subject.id?`/backtests/${subject.id}`:null;
  const revision=subject.strategy_snapshot?.algorithm_revision??subject.algorithm_revision,type=subject.strategy_snapshot?.strategy_type||subject.strategy_type;
  return <div className={styles.object} key={`${subject.kind}:${subject.id||subject.strategy_type||index}`}>{href?<Link href={href}>{label}</Link>:<strong>{label}</strong>}<small>{subject.kind==='strategy_type'?m.strategyType:subject.kind==='strategy'?m.strategyVersion:subject.kind==='backtest'?m.backtest:m.researching}{subject.version!=null&&` · v${subject.version}`}</small>{href&&<><small>{locale==='zh-CN'?'算法身份':'Algorithm identity'}: {revision??(locale==='zh-CN'?'未知':'Unknown')} · {subject.execution_status==='ready'?(locale==='zh-CN'?'当前可执行':'Currently executable'):subject.execution_status==='algorithm_unavailable'?(locale==='zh-CN'?'算法不可用':'Algorithm unavailable'):(locale==='zh-CN'?'身份待核实，仅作参考':'Unverified identity; reference only')}</small>{type&&<Link href={{pathname:'/research/new',query:{strategy_type:type,context_kind:subject.kind,context_id:subject.id,context_title:label}}}>{locale==='zh-CN'?'以当前规则新建研究':'Start a study using current rules'} →</Link>}</>}{subject.unavailable_reason&&<p role='alert'>{subject.unavailable_reason}</p>}</div>;
 })}</div>;
}
