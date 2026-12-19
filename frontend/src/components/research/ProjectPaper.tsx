import {useCallback,useRef,useState} from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import {Button} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import {getProjectPaper,getProjectStrategies} from '@/api/project-workbench';
import {listPaperAccounts,listStrategyPortfolios,createStrategyPortfolio,setPortfolioProject} from '@/api/paper-accounts';
import {upsertStrategyAllocation} from '@/api/strategy-allocations';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {projectWorkbenchMessages} from '@/i18n/messages/project-workbench';
import type {ProjectPaperAllocation,ProjectPaperPortfolio} from '@/types/project-workbench';
import {allocationPercentInput,allocationRatioFromInput} from '@/utils/paperAllocations';
import styles from '@/styles/Research.module.css';

function AllocationEditor({portfolio,allocation,onSave}:{portfolio:ProjectPaperPortfolio;allocation:ProjectPaperAllocation;onSave:()=>Promise<unknown>}){
 const {locale}=useI18n(),m=projectWorkbenchMessages[locale];
 const [pct,setPct]=useState(allocationPercentInput(allocation.allocation_pct)),[capital,setCapital]=useState(allocation.capital_base===null?'':String(allocation.capital_base)),[fractional,setFractional]=useState(allocation.allow_fractional),[notes,setNotes]=useState(allocation.notes??''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 return <form className={styles.stack} onSubmit={async e=>{e.preventDefault();setBusy(true);setError('');try{await upsertStrategyAllocation({strategy_id:allocation.strategy_id,portfolio_name:portfolio.name,allocation_pct:allocationRatioFromInput(pct,allocation.allocation_pct),capital_base:capital===''?null:Number(capital),allow_fractional:fractional,notes,status:'draft',auto_run_enabled:false});await onSave();}catch(err){setError(String(err));}finally{setBusy(false);}}}>
 <label>{m.allocation}<input type='number' step='any' min={0} max={100} required value={pct} onChange={e=>setPct(e.target.value)}/></label><label>{m.capital}<input type='number' min={0} step='any' value={capital} onChange={e=>setCapital(e.target.value)}/></label><label><input type='checkbox' checked={fractional} onChange={e=>setFractional(e.target.checked)}/>{m.fractional}</label><label>{m.note}<textarea value={notes} onChange={e=>setNotes(e.target.value)}/></label>{error&&<p role='alert'>{error}</p>}<Button type='submit' disabled={busy}>{m.save}</Button>
 </form>;
}

function AddDraftAllocation({portfolio,options,onSave}:{portfolio:ProjectPaperPortfolio;options:{value:string;label:string}[];onSave:()=>Promise<unknown>}){
 const {locale}=useI18n(),m=projectWorkbenchMessages[locale];const [strategyId,setStrategyId]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 return <form className={styles.stack} onSubmit={async e=>{e.preventDefault();setBusy(true);setError('');try{await upsertStrategyAllocation({strategy_id:strategyId,portfolio_name:portfolio.name,allocation_pct:0,capital_base:null,allow_fractional:false,notes:null,status:'draft',auto_run_enabled:false});setStrategyId('');await onSave();}catch(err){setError(String(err));}finally{setBusy(false);}}}><SelectControl aria-label={m.version} value={strategyId} placeholder={m.selectVersion} onValueChange={setStrategyId} options={options.filter(option=>!portfolio.allocations.some(a=>a.strategy_id===option.value))}/>{error&&<p role='alert'>{error}</p>}<Button disabled={busy||!strategyId} type='submit'>{locale==='zh-CN'?'添加草稿策略分配':'Add draft strategy allocation'}</Button></form>;
}

export default function ProjectPaper({projectId,archived}:{projectId:string;archived:boolean}){
 const {locale}=useI18n(),m=projectWorkbenchMessages[locale],zh=locale==='zh-CN';
 const [offset,setOffset]=useState(0),[strategyOffset,setStrategyOffset]=useState(0),[accountId,setAccountId]=useState(''),[name,setName]=useState(''),[description,setDescription]=useState(''),[strategyIds,setStrategyIds]=useState<string[]>([]),[existingId,setExistingId]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const query=useResearchQuery(useCallback(()=>getProjectPaper(projectId,offset),[projectId,offset]),()=>true);
 const accounts=useResearchQuery(useCallback(()=>listPaperAccounts(),[]),()=>true,!archived);
 const strategies=useResearchQuery(useCallback(()=>getProjectStrategies(projectId,strategyOffset),[projectId,strategyOffset]),()=>true,!archived);
 const available=useResearchQuery(useCallback(()=>listStrategyPortfolios(undefined,undefined,{unassigned:true}),[]),()=>true,!archived);
 const createRequest=useRef({payload:'',key:''}),ownershipRequest=useRef({payload:'',key:''});
 async function changeOwner(id:string,previous:string|null,next:string|null){const payload=JSON.stringify([id,previous,next]);if(ownershipRequest.current.payload!==payload)ownershipRequest.current={payload,key:crypto.randomUUID()};const result=await setPortfolioProject(id,previous,next,ownershipRequest.current.key);ownershipRequest.current={payload:'',key:''};return result;}
 async function act(action:()=>Promise<unknown>){setBusy(true);setError('');try{await action();await Promise.all([query.refresh(),available.refresh()]);}catch(err){setError(String(err));}finally{setBusy(false);}}
 return <section className={styles.stack}><h2>{m.paper}</h2><p>{m.paperScope}</p>
 {(error||query.error||accounts.error||strategies.error||available.error)&&<p role='alert'>{error||query.error||accounts.error||strategies.error||available.error}</p>}
 {!archived&&<><details><summary>{m.createDraft}</summary><form className={styles.stack} onSubmit={e=>{e.preventDefault();void act(async()=>{const input={paper_account_id:accountId,name:name.trim(),description:description.trim()||null,strategy_ids:strategyIds,project_id:projectId},payload=JSON.stringify(input);if(createRequest.current.payload!==payload)createRequest.current={payload,key:crypto.randomUUID()};await createStrategyPortfolio(input,createRequest.current.key);createRequest.current={payload:'',key:''};setName('');setDescription('');setStrategyIds([]);});}}>
 <SelectControl aria-label={m.paperAccount} placeholder={m.paperAccount} value={accountId} onValueChange={setAccountId} options={(accounts.data??[]).map(account=>({value:account.id,label:`${account.name} · ${account.status}`}))}/><label>{m.portfolioName}<input required maxLength={160} value={name} onChange={e=>setName(e.target.value)}/></label><label>{m.description}<textarea value={description} onChange={e=>setDescription(e.target.value)}/></label>
 <fieldset><legend>{m.version}</legend>{strategies.data?.items.flatMap(family=>family.versions.map(version=><label className={styles.card} key={version.strategy_id}><input type='checkbox' checked={strategyIds.includes(version.strategy_id)} onChange={e=>setStrategyIds(e.target.checked?[...strategyIds,version.strategy_id]:strategyIds.filter(id=>id!==version.strategy_id))}/>{family.name} · v{version.version} · {version.strategy_type}{version.execution_unavailable_reason?` · ${version.execution_unavailable_reason}`:''}</label>))}</fieldset>
 <p>{zh?'已选准确版本':'Selected exact versions'}: {strategyIds.length}</p>
 <Button type='submit' disabled={busy||!accountId||!name.trim()}>{m.createDraft}</Button></form></details>
 <details><summary>{m.bindPortfolio}</summary><div className={styles.toolbar}><SelectControl aria-label={m.bindPortfolio} placeholder={m.choose} value={existingId} onValueChange={setExistingId} options={(available.data??[]).map(portfolio=>({value:portfolio.id,label:`${portfolio.name} · ${portfolio.status} · ${portfolio.paper_account_name??''}`}))}/><Button disabled={!existingId||busy} onClick={()=>void act(async()=>{await changeOwner(existingId,null,projectId);setExistingId('');})}>{m.bindPortfolio}</Button></div></details></>}
 {!archived&&strategies.data&&strategies.data.total>20&&<div className={styles.toolbar}><span>{m.version} · {strategyOffset+1}–{Math.min(strategyOffset+20,strategies.data.total)} / {strategies.data.total}</span><Button disabled={!strategyOffset} onClick={()=>setStrategyOffset(Math.max(0,strategyOffset-20))}>{m.previous}</Button><Button disabled={strategyOffset+20>=strategies.data.total} onClick={()=>setStrategyOffset(strategyOffset+20)}>{m.next}</Button></div>}
 {query.loading&&!query.data&&<p role='status'>{m.loading}</p>}{query.data&&!query.data.total&&<p>{m.emptyPaper}</p>}
 {query.data?.items.map(portfolio=><article key={portfolio.id} className={styles.panel}><div className={styles.toolbar}><h3>{portfolio.name}</h3><span>{portfolio.status==='draft'?m.draft:portfolio.status} · {portfolio.paper_account_name} · {portfolio.paper_account_status}</span><Link href={`/paper-trading/portfolios/${portfolio.id}?accountId=${portfolio.paper_account_id}`}>{m.viewPortfolio}</Link></div><p>{portfolio.description}</p>
 <ul>{portfolio.allocations.map(allocation=><li key={allocation.id}><Link href={`/strategies/${allocation.strategy_id}`}>{allocation.strategy_name} · v{allocation.strategy_version}</Link> · {allocation.strategy_type} · {allocation.algorithm_revision===null?m.unknown:`r${allocation.algorithm_revision}`} · {allocation.status} · {(allocation.allocation_pct*100).toFixed(2)}%{allocation.execution_unavailable_reason&&<p role='status'>{allocation.execution_unavailable_reason}</p>}{portfolio.status==='draft'&&!archived&&<details><summary>{m.editDraft}</summary><AllocationEditor key={`${allocation.id}:${allocation.allocation_pct}:${allocation.capital_base}:${allocation.notes}`} portfolio={portfolio} allocation={allocation} onSave={query.refresh}/></details>}</li>)}</ul>
 {portfolio.status==='draft'&&!archived&&<AddDraftAllocation portfolio={portfolio} onSave={query.refresh} options={strategies.data?.items.flatMap(family=>family.versions.map(version=>({value:version.strategy_id,label:`${family.name} · v${version.version} · ${version.strategy_type}`})))??[]}/>}
 <p>{zh?'本项目历史运行':'Runs attributed to this project'}: {portfolio.project_run_count} / {portfolio.run_count} · {zh?'其他项目':'Other projects'}: {portfolio.other_project_run_count} · {zh?'未归属':'Unattributed'}: {portfolio.unattributed_run_count}</p>
 {portfolio.latest_run&&<p>{zh?'最近运行':'Latest run'}: {portfolio.latest_run.status} · v{portfolio.latest_run.strategy_version} · <Link href={`/strategies/${portfolio.latest_run.strategy_id}`}>{portfolio.latest_run.strategy_id}</Link> · {portfolio.latest_run.execution_status??'—'}{portfolio.latest_run.execution_errors.join('; ')}</p>}
 <p>{zh?'本地对账':'Local reconciliation'}: {portfolio.reconciliation.status??'—'} · {portfolio.reconciliation.isolation_status??'—'} · {portfolio.reconciliation.checked_at??'—'}</p>{portfolio.reconciliation.error&&<p role='status'>{portfolio.reconciliation.error}</p>}
 {!archived&&<Button disabled={busy} onClick={()=>void act(()=>changeOwner(portfolio.id,projectId,null))}>{m.unbindPortfolio}</Button>}
 </article>)}
 {query.data&&<div className={styles.toolbar}><Button disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-20))}>{m.previous}</Button><Button disabled={offset+20>=query.data.total} onClick={()=>setOffset(offset+20)}>{m.next}</Button></div>}<Button disabled={query.loading} onClick={()=>void query.refresh()}>{m.retry}</Button>
 </section>;
}
