import {useCallback,useState} from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import {Button} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import {useI18n} from '@/i18n/provider';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {listKnowledge,getKnowledge,getKnowledgeRevisions,createKnowledge,editKnowledge,reviewKnowledge,withdrawKnowledge} from '@/api/knowledge';
import {knowledgeMessages} from '@/i18n/messages/knowledge';
import type {KnowledgeKind,KnowledgeStatus} from '@/types/knowledge';
import KnowledgeEditor from './KnowledgeEditor';
import KnowledgeAssetPreview from './KnowledgeAssetPreview';
import styles from '@/styles/Research.module.css';

function ItemDetail({id,onChange,readOnly=false}:{id:string;onChange:()=>Promise<unknown>;readOnly?:boolean}){
 const {locale}=useI18n(),m=knowledgeMessages[locale];
 const [revision,setRevision]=useState<number>(),[offset,setOffset]=useState(0),[editing,setEditing]=useState(false),[reason,setReason]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const query=useResearchQuery(useCallback(()=>getKnowledge(id,revision),[id,revision]),()=>true);
 const history=useResearchQuery(useCallback(()=>getKnowledgeRevisions(id,offset),[id,offset]),()=>true);
 const item=query.data;
 async function review(action:'approve'|'reject'|'withdraw'){if(!item||busy)return;setBusy(true);setError('');try{if(action==='withdraw')await withdrawKnowledge(item,reason);else await reviewKnowledge(item,action,reason);await Promise.all([query.refresh(),history.refresh(),onChange()]);}catch(e){setError(String(e));}finally{setBusy(false);}}
 return <div className={styles.stack}>
 {(error||query.error||history.error)&&<p role='alert'>{error||query.error||history.error}</p>}
 {query.loading&&!item&&<p role='status'>{m.loading}</p>}
 {item&&<>
 <div className={styles.toolbar}><strong>{m.revision} {item.revision}</strong><span>{m[item.status]}</span>{!readOnly&&<Button disabled={busy||item.revision!==item.current_revision||item.content===null||!!item.unavailable_reason} onClick={()=>setEditing(!editing)}>{m.edit}</Button>}</div>
 {item.unavailable_reason&&<p role='status'>{m.sourceChanged} {item.unavailable_reason}</p>}
 {editing?<KnowledgeEditor initial={{...item,content:item.content??''}} onCancel={()=>setEditing(false)} onSave={async value=>{await editKnowledge(id,item.current_revision,value);setRevision(undefined);setEditing(false);await Promise.all([query.refresh(),history.refresh(),onChange()]);}}/>:<>
 <p className={styles.prose}>{item.content}</p>{item.coverage_note&&<div><strong>{m.coverage}</strong><p className={styles.prose}>{item.coverage_note}</p></div>}
 <dl className={styles.metrics}><div><dt>{m.applicability}</dt><dd>{item.applicability||'—'}</dd></div><div><dt>{m.limitations}</dt><dd>{item.limitations||'—'}</dd></div><div><dt>{m.strategyTypes}</dt><dd>{item.strategy_types.join(', ')||'—'}</dd></div><div><dt>{m.tags}</dt><dd>{item.tags.join(', ')||'—'}</dd></div></dl>
 <details><summary>{m.sources}</summary><ul>{item.sources.map((source,index)=><li key={`${source.uri}:${index}`}>
 {source.topic_id?<Link href={`/research/${source.topic_id}`}>{source.uri}</Link>:<span>{source.uri}</span>}<small className={styles.small}> · {source.fingerprint}</small>{source.pages?.length?` · ${source.pages.join(', ')}`:''}
 </li>)}</ul>{item.asset_id&&<KnowledgeAssetPreview assetId={item.asset_id}/>}</details>
 {item.conflicts_with.length>0&&<div>{m.conflicts}<ul>{item.conflicts_with.map(id=><li key={id}><Link href={`/knowledge?item_id=${id}`}>{id}</Link></li>)}</ul></div>}
 {item.withdrawal_reason&&<p>{m.reason}: {item.withdrawal_reason}</p>}
 {item.review_reason&&<p>{m.reason}: {item.review_reason}</p>}
 {!readOnly&&<><label className={styles.label}>{m.reason}<textarea maxLength={1000} value={reason} onChange={e=>setReason(e.target.value)}/></label>
 <div className={styles.toolbar}>{item.status==='pending_review'&&item.revision===item.current_revision&&<><Button variant='primary' disabled={busy||!!item.unavailable_reason} onClick={()=>void review('approve')}>{m.approve}</Button><Button disabled={busy} onClick={()=>void review('reject')}>{m.reject}</Button></>}{item.published_revision!==null&&item.revision===item.current_revision&&<Button disabled={busy||!reason.trim()} onClick={()=>void review('withdraw')}>{m.withdraw}</Button>}</div></>}
 </>}
 </>}
 <details><summary>{m.revisions}</summary><div className={styles.toolbar}>{history.data?.items.map(item=><Button key={item.revision} aria-pressed={revision===item.revision} onClick={()=>{setRevision(item.revision);setEditing(false);}}>v{item.revision} · {m[item.status]}</Button>)}</div>{history.data&&<div className={styles.toolbar}><Button disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-20))}>{m.previous}</Button><Button disabled={offset+20>=history.data.total} onClick={()=>setOffset(offset+20)}>{m.next}</Button></div>}</details>
 <Button onClick={()=>void query.refresh()}>{m.retry}</Button>
 </div>;
}

export default function KnowledgeItems({projectId,initialItemId,readOnly=false}:{projectId?:string;initialItemId?:string;readOnly?:boolean}){
 const {locale}=useI18n(),m=knowledgeMessages[locale];
 const [q,setQ]=useState(''),[search,setSearch]=useState(''),[kind,setKind]=useState<KnowledgeKind|''>(''),[status,setStatus]=useState<KnowledgeStatus|''>(''),[strategyType,setStrategyType]=useState(''),[offset,setOffset]=useState(0),[newItem,setNewItem]=useState(false),[opened,setOpened]=useState(initialItemId??'');
 const query=useResearchQuery(useCallback(()=>listKnowledge({q:search,kind:kind||undefined,status:status||undefined,sourceProjectId:projectId,strategyType,offset}),[search,kind,status,projectId,strategyType,offset]),()=>true);
 return <section className={styles.stack}>
 <div className={styles.toolbar}><h2>{m.items}</h2>{!readOnly&&!projectId&&<Button onClick={()=>setNewItem(!newItem)}>{m.newItem}</Button>}</div>
 {newItem&&<KnowledgeEditor onCancel={()=>setNewItem(false)} onSave={async value=>{const item=await createKnowledge('lesson',value);setNewItem(false);setOpened(item.id);await query.refresh();}}/>}
 <form className={styles.toolbar} onSubmit={e=>{e.preventDefault();setSearch(q);setOffset(0);}}><input className={styles.searchInput} aria-label={m.search} placeholder={m.search} value={q} onChange={e=>setQ(e.target.value)}/><Button type='submit'>{m.search}</Button><SelectControl aria-label={m.items} value={kind} onValueChange={value=>{setKind(value as KnowledgeKind|'');setOffset(0);}} options={(['','lesson','document'] as const).map(value=>({value,label:value?m[value]:m.all}))}/><SelectControl aria-label={m.review} value={status} onValueChange={value=>{setStatus(value as KnowledgeStatus|'');setOffset(0);}} options={(['','pending_review','published','rejected','withdrawn','stale','unavailable'] as const).map(value=>({value,label:value?m[value]:m.all}))}/><input className={styles.searchInput} aria-label={m.strategyTypes} placeholder={m.strategyTypes} value={strategyType} onChange={e=>{setStrategyType(e.target.value);setOffset(0);}}/></form>
 {query.error&&<p role='alert'>{query.error}</p>}{query.loading&&!query.data&&<p role='status'>{m.loading}</p>}
 {query.data?.items.map(item=><article className={styles.panel} key={item.id}><div className={styles.toolbar}><Button variant='ghost' aria-expanded={opened===item.id} onClick={()=>setOpened(opened===item.id?'':item.id)}>{item.title}</Button><span>{m[item.kind]} · {m[item.status]} · v{item.current_revision}</span></div><p>{item.summary}</p>{opened===item.id&&<ItemDetail id={item.id} onChange={query.refresh} readOnly={readOnly}/>}</article>)}
 {opened&&!query.data?.items.some(item=>item.id===opened)&&<ItemDetail key={opened} id={opened} onChange={query.refresh} readOnly={readOnly}/>}
 {query.data&&!query.data.total&&<p>{m.empty}</p>}
 {query.data&&<div className={styles.toolbar}><span>{query.data.total}</span><Button disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-20))}>{m.previous}</Button><Button disabled={offset+20>=query.data.total} onClick={()=>setOffset(offset+20)}>{m.next}</Button></div>}<Button disabled={query.loading} onClick={()=>void query.refresh()}>{m.retry}</Button>
 </section>;
}
