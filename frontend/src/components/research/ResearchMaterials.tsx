import { useWorkspaceActive } from "@/components/workspace/WorkspaceTabContext";
import {categoryKinds,versionKinds,contextDateRange} from '@/utils/contextFilters';
import type {ResearchPlan,AnalysisPage,ResearchStudy} from '@/types/research-topics';
import {PlanReview} from './WorkspacePanels';
import SavedAnalysis from './SavedAnalysis';
import StudyResults from './StudyResults';
import {forwardRef,useCallback,useEffect,useImperativeHandle,useLayoutEffect,useMemo,useRef,useState} from 'react';
import type {CSSProperties,DragEvent,ClipboardEvent} from 'react';
import * as Dialog from 'radix-ui/dialog';
import {useWorkspaceRouter as useRouter} from '@/components/workspace/WorkspaceTabContext';
import Link from '@/components/workspace/WorkspaceLink';
import {Button} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import {getStrategyCategoryPresentation,isStrategyType} from '@/utils/strategy';
import {recordValue} from '@/utils/researchComparison';
import {flatten,parameterName,parameterValue} from '@/utils/researchWorkspace';
import {getStrategyCatalog} from '@/api/strategies';
import type {StrategyCatalogItem} from '@/types/strategy';
import {useI18n} from '@/i18n/provider';
import {researchContextMessages} from '@/i18n/messages/research-context';
import {getResearchContext,updateResearchContext,searchContextObjects,uploadContextFile,getContextFile,getResearchDocument,readResearchContext} from '@/api/research-context';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import type {ContextReference,ContextItem,ContextScope,ContextKind,ResearchDocument,TurnArtifact} from '@/types/research-context';
import {ResearchAppearanceContext,researchAppearance} from './ResearchAppearance';
import ResearchFilePreview from './ResearchFilePreview';
import ResearchDocumentEditor from './ResearchDocumentEditor';
import styles from './ResearchMaterials.module.css';
export interface MaterialsState {items?:ContextItem[];references:ContextReference[];revision?:number;ready:boolean;}
export interface MaterialsHandle {openSearch:()=>void;upload:(files:File[])=>void;openReference:(reference:ContextReference,readOnly?:boolean)=>void;}
export function referenceKey(reference:ContextReference){return `${reference.kind}:${reference.id||reference.strategy_type}`;}
export function imageSelectionCount(references:ContextReference[]){return references.reduce((sum,reference)=>sum+(reference.kind==='file'?reference.pages?.length||0:0),0);}
export function contextSourceLink(reference:ContextReference){return reference.kind==='strategy'?`/strategies/${reference.id}`:reference.kind==='backtest'?`/backtests/${reference.id}`:null;}
export function parameterDifferences(selected:Record<string,unknown>,defaults:Record<string,unknown>){
 const before=flatten(defaults),after=flatten(selected);
 return [...new Set([...Object.keys(before),...Object.keys(after)])].sort().filter(path=>!path.startsWith('metadata.')&&JSON.stringify(before[path])!==JSON.stringify(after[path])).map(path=>({path,current:before[path],selected:after[path]}));
}
export function MaterialParameterComparison({item,catalog}:{item:ContextItem;catalog?:StrategyCatalogItem[]}){
 const {locale}=useI18n(),entry=catalog?.find(value=>value.strategy_type===item.strategy_type);
 const snapshot=recordValue(recordValue(item.summary).strategy_snapshot);
 if(!entry||!snapshot.params)return null;
 const differences=parameterDifferences(recordValue(snapshot.params),entry.defaults);
 return <details><summary>{locale==='zh-CN'?`与当前默认参数差异：${differences.length} 项`:`Differences from current defaults: ${differences.length}`} · {locale==='zh-CN'?'算法':'Algorithm'} {entry.algorithm_revision??'—'}</summary>{differences.slice(0,6).map(item=><p key={item.path} className={styles.hint}>{parameterName(item.path,locale)}: {parameterValue(item.path,item.current,locale)} → {parameterValue(item.path,item.selected,locale)}</p>)}<p className={styles.hint}>{locale==='zh-CN'?'当前默认值 → 所选版本；仅比较参数，不代表算法相同。完整参数可在资料预览中查看。':'Current default → selected version; matching parameters do not establish algorithm identity. Preview the material for full parameters.'}</p></details>;
}
function MaterialMetadata({item}:{item:ContextItem}){
 const {locale}=useI18n(),m=researchContextMessages[locale];
 const category=item.strategy_type&&isStrategyType(item.strategy_type)?getStrategyCategoryPresentation(item.strategy_type,locale):null;
 const version=item.version??item.reference.revision;
 const summary=recordValue(item.summary),snapshot=recordValue(summary.strategy_snapshot),algorithm=snapshot.algorithm_revision??summary.algorithm_revision;
 return <span className={styles.metadata}>
  <span className={styles.typeBadge} style={category?{'--category-color':category.accent,'--category-rgb':category.accentRgb} as CSSProperties:undefined}><span className={styles.typeDot} aria-hidden='true'/>{category?.label||m[item.reference.kind]}</span>
  {category&&item.reference.kind!=='strategy_type'&&<span>{m[item.reference.kind]}</span>}
  {version!=null&&<span className={styles.version}>v{version}</span>}
  {['strategy','backtest'].includes(item.reference.kind)&&<span>{locale==='zh-CN'?'算法':'Algorithm'}: {typeof algorithm==='number'||typeof algorithm==='string'?algorithm:(locale==='zh-CN'?'未知':'Unknown')} · {summary.execution_status==='ready'?(locale==='zh-CN'?'可执行':'Executable'):summary.execution_status==='algorithm_unavailable'?(locale==='zh-CN'?'算法不可用':'Algorithm unavailable'):(locale==='zh-CN'?'仅作参考':'Reference only')}</span>}
 </span>;
}
export function pasteMaterialFiles(event:ClipboardEvent,materials:MaterialsHandle|null){const files=Array.from(event.clipboardData.files).filter(file=>file.type.startsWith('image/'));if(files.length){event.preventDefault();materials?.upload(files);}}
export function dropMaterialFiles(event:DragEvent,materials:MaterialsHandle|null){if(event.dataTransfer.files.length){event.preventDefault();materials?.upload(Array.from(event.dataTransfer.files));}}
export function TurnArtifactCards({artifacts,onOpen}:{artifacts?:TurnArtifact[];onOpen:(reference:ContextReference)=>void}){const {locale}=useI18n(),m=researchContextMessages[locale];return <>{artifacts?.map((item,index)=><button key={`${referenceKey(item.reference)}:${item.reference.revision}:${index}`} type='button' className={styles.card} onClick={()=>onOpen(item.reference)}><strong>{item.title}</strong><small>{m[item.reference.kind]}{item.reference.revision?` · ${m.revision} ${item.reference.revision}`:''} · {item.status==='ready'?m.ready:item.status} ↗</small>{item.unavailable_reason&&<small>{item.unavailable_reason}</small>}</button>)}</>;}
export default forwardRef<MaterialsHandle,{scope?:ContextScope;storageKey:string;initialItems?:ContextItem[];onChange:(state:MaterialsState)=>void;disabled?:boolean;showAddControls?:boolean;inputModalities?:string[];refreshToken?:string;inlineAllowed?:boolean;onPanelDisplay?:(inline:boolean)=>void}>(function ResearchMaterials({scope,storageKey,initialItems=[],onChange,disabled=false,showAddControls=true,inputModalities,refreshToken,inlineAllowed=false,onPanelDisplay},ref){
 const {locale}=useI18n(),m=researchContextMessages[locale],router=useRouter();
 const workspaceActive=useWorkspaceActive();
 const scopeKind=scope?.kind,scopeId=scope?.id;
 const [items,setItems]=useState<ContextItem[]>(initialItems),[revision,setRevision]=useState<number|undefined>(),[restored,setRestored]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState(''),[pending,setPending]=useState(false),[open,setOpen]=useState(false),[expanded,setExpanded]=useState(false),[view,setView]=useState<'search'|'artifacts'|'preview'|'document'>('search'),[selected,setSelected]=useState<ContextReference|null>(null),[readOnly,setReadOnly]=useState(false),[document,setDocument]=useState<ResearchDocument|undefined>(),[newSources,setNewSources]=useState<ContextReference[]>([]),[objectContent,setObjectContent]=useState<unknown>(null),[kind,setKind]=useState<Exclude<ContextKind,'file'>>('strategy'),[search,setSearch]=useState(''),[offset,setOffset]=useState(0);
 useEffect(()=>{if(!workspaceActive||(router.query.tab && router.query.tab !== 'discussion'))setOpen(false);},[workspaceActive,router.query.tab]);
 const [category,setCategory]=useState(''),[selection,setSelection]=useState<'all'|'added'|'unadded'>('all'),[versionFilter,setVersionFilter]=useState(''),[dateFrom,setDateFrom]=useState(''),[dateTo,setDateTo]=useState(''),[debouncedSearch,setDebouncedSearch]=useState('');
 useEffect(()=>{const timer=setTimeout(()=>setDebouncedSearch(search),250);return()=>clearTimeout(timer);},[search]);
 const dates=contextDateRange(dateFrom,dateTo),filtersValid=dates.valid&&(!versionFilter||/^[1-9]\d*$/.test(versionFilter)&&Number.isSafeInteger(Number(versionFilter)));
 function changeKind(value:typeof kind){setKind(value);setOffset(0);if(!categoryKinds.includes(value))setCategory('');if(!versionKinds.includes(value))setVersionFilter('');if(value==='strategy_type'){setDateFrom('');setDateTo('');}}
 function clearFilters(){setSearch('');setDebouncedSearch('');setCategory('');setSelection('all');setVersionFilter('');setDateFrom('');setDateTo('');setOffset(0);}
 const [returnToSearch,setReturnToSearch]=useState(false);
 const body=useRef<HTMLDivElement>(null),backButton=useRef<HTMLButtonElement>(null),listPosition=useRef(0),listFocus=useRef<HTMLElement|null>(null),restoreList=useRef(false);
 const inline=open&&inlineAllowed&&!expanded;
 useEffect(()=>{onPanelDisplay?.(inline);return()=>onPanelDisplay?.(false);},[inline,onPanelDisplay]);
 const [formal,setFormal]=useState<{kind:'plan';value:ResearchPlan}|{kind:'analysis';value:AnalysisPage}|{kind:'study';value:ResearchStudy&{topic_id:string}}|null>(null);
 const [inlineTop,setInlineTop]=useState(0);
 const fileInput=useRef<HTMLInputElement>(null),searchInput=useRef<HTMLInputElement>(null),focusReturn=useRef<HTMLElement|null>(null),currentItems=useRef(items),currentRevision=useRef(revision),pendingRef=useRef(pending),locked=useRef(false);currentItems.current=items;currentRevision.current=revision;pendingRef.current=pending;
 useLayoutEffect(()=>{
  if(!open)return;
  if(view==='search'){
   if(restoreList.current){body.current?.scrollTo(0,listPosition.current);listFocus.current?.focus({preventScroll:true});restoreList.current=false;}
   else searchInput.current?.focus();
  }else if(returnToSearch){body.current?.scrollTo(0,0);backButton.current?.focus({preventScroll:true});}
 },[open,view,returnToSearch]);
 useLayoutEffect(()=>{if(!inline)return;const header=fileInput.current?.closest('main')?.querySelector(':scope > header');if(!header)return;const measure=()=>setInlineTop(header.getBoundingClientRect().bottom);measure();const observer=new ResizeObserver(measure);observer.observe(header);window.addEventListener('resize',measure);return()=>{observer.disconnect();window.removeEventListener('resize',measure);};},[inline]);
 const callback=useRef(onChange);callback.current=onChange;
 const query=useResearchQuery(useCallback(()=>getResearchContext({kind:scopeKind!,id:scopeId!}),[scopeKind,scopeId]),()=>true,!!scopeId);
 const savedItems=useMemo(()=>pending&&scopeId?query.data?.items||[]:items,[pending,scopeId,query.data,items]);
 const selectedReferences=useMemo(()=>savedItems.map(item=>item.reference),[savedItems]);
 const filters=useMemo(()=>({strategy_type:category||undefined,selection,version:versionFilter?Number(versionFilter):undefined,created_from:dates.created_from,created_before:dates.created_before,...(selection!=='all'?{selected:selectedReferences}:{})}),[category,selection,versionFilter,dates.created_from,dates.created_before,selectedReferences]);
 const results=useResearchQuery(useCallback(()=>searchContextObjects(kind,debouncedSearch,offset,filters),[kind,debouncedSearch,offset,filters]),()=>true,filtersValid&&open&&(view==='search'||returnToSearch));
 const catalog=useResearchQuery(getStrategyCatalog,()=>true,open&&view==='search'&&categoryKinds.includes(kind));
 const refresh=query.refresh;
 useEffect(()=>{if(scopeId){setRestored(true);return;}const value=sessionStorage.getItem(`${storageKey}:materials`);if(value){try{const parsed=JSON.parse(value) as ContextItem[];if(Array.isArray(parsed)&&parsed.every(item=>item&&typeof item.title==='string'&&typeof item.status==='string'&&item.reference&&typeof item.reference.kind==='string'&&['file','strategy_type','strategy','backtest','plan','analysis','study','document'].includes(item.reference.kind)))setItems(parsed);}catch{sessionStorage.removeItem(`${storageKey}:materials`);}}setRestored(true);},[storageKey,scopeId]);
 useEffect(()=>{if(query.data&&!pendingRef.current){setItems(query.data.items);setRevision(query.data.revision);}},[query.data]);
 useEffect(()=>{if(refreshToken&&scopeId)void refresh();},[refreshToken,scopeId,refresh]);
 useEffect(()=>{if(restored&&!scopeId)sessionStorage.setItem(`${storageKey}:materials`,JSON.stringify(items));},[items,storageKey,scopeId,restored]);
 const imageCount=imageSelectionCount(items.map(item=>item.reference)),visualUnsupported=imageCount>0&&!!inputModalities&&!inputModalities.includes('image');
 useEffect(()=>{callback.current({items,references:items.map(item=>item.reference),revision,ready:restored&&!busy&&!pending&&(!scopeId||!!query.data&&!query.error)&&items.every(item=>item.status!=='failed'&&!item.unavailable_reason)&&imageCount<=8&&!visualUnsupported});},[items,revision,restored,busy,pending,scopeId,query.data,query.error,imageCount,visualUnsupported]);
 function show(next:typeof view){if(!open&&globalThis.document.activeElement instanceof HTMLElement)focusReturn.current=globalThis.document.activeElement;setReturnToSearch(false);setView(next);setOpen(true);if(!pendingRef.current)setError('');}
 async function persist(next:ContextItem[]){setItems(next);currentItems.current=next;setError('');if(!scope)return;setPending(true);pendingRef.current=true;try{const requestPayload=JSON.stringify([currentRevision.current??0,next.map(item=>item.reference)]),requestStorage=`${storageKey}:context-request`,saved=sessionStorage.getItem(requestStorage),key=saved&&saved.slice(37)===requestPayload?saved.slice(0,36):crypto.randomUUID();sessionStorage.setItem(requestStorage,`${key}\n${requestPayload}`);const updated=await updateResearchContext(scope,currentRevision.current??0,next.map(item=>item.reference),key);sessionStorage.removeItem(requestStorage);setRevision(updated.revision);currentRevision.current=updated.revision;setItems(updated.items);currentItems.current=updated.items;setPending(false);pendingRef.current=false;await refresh();}catch(e){setError(e instanceof Error?e.message:String(e));throw e;}}
 async function add(item:ContextItem){const next=[...currentItems.current.filter(value=>referenceKey(value.reference)!==referenceKey(item.reference)),item];await persist(next);}
 async function upload(files:File[]){if(disabled||locked.current||pendingRef.current)return;locked.current=true;setBusy(true);setError('');try{for(const file of files){if(file.size>25*1024*1024)throw new Error(`${file.name}: ${m.fileLimit}`);const digest=await crypto.subtle.digest('SHA-256',await file.arrayBuffer()),hash=Array.from(new Uint8Array(digest),value=>value.toString(16).padStart(2,'0')).join(''),requestStorage=`research-upload:${hash}:${file.name}`,key=sessionStorage.getItem(requestStorage)||crypto.randomUUID();sessionStorage.setItem(requestStorage,key);const uploaded=await uploadContextFile(file,key);await add({reference:{kind:'file',id:uploaded.id,...(uploaded.kind==='image'?{pages:[1]}:{})},title:uploaded.filename,status:uploaded.status,summary:{kind:uploaded.kind,size_bytes:uploaded.size_bytes,sha256:uploaded.sha256},unavailable_reason:uploaded.error_message});if(uploaded.status==='failed')break;}}catch(e){setError(e instanceof Error?e.message:String(e));}finally{locked.current=false;setBusy(false);}}
 async function openReference(reference:ContextReference,historical=false){setSelected(reference);setReadOnly(historical);setObjectContent(null);setFormal(null);setDocument(undefined);setNewSources([]);show(reference.kind==='document'?'document':'preview');setBusy(true);try{if(reference.kind==='document'&&scope)setDocument(await getResearchDocument(scope,reference.id!,reference.revision));else if(scope&&reference.kind==='plan')setFormal({kind:'plan',value:(await readResearchContext<ResearchPlan>(scope,reference)).content});else if(scope&&reference.kind==='analysis')setFormal({kind:'analysis',value:(await readResearchContext<AnalysisPage>(scope,reference)).content});else if(scope&&reference.kind==='study')setFormal({kind:'study',value:(await readResearchContext<ResearchStudy&{topic_id:string}>(scope,reference)).content});else if(reference.kind!=='file'&&scope)setObjectContent((await readResearchContext(scope,reference)).content);else if(reference.kind!=='file')setObjectContent(currentItems.current.find(item=>referenceKey(item.reference)===referenceKey(reference))?.summary||{});}catch(e){setError(e instanceof Error?e.message:String(e));}finally{setBusy(false);}}
 function previewFromList(reference:ContextReference){
  listPosition.current=body.current?.scrollTop||0;
  listFocus.current=globalThis.document.activeElement as HTMLElement;
  void openReference(reference);
  setReturnToSearch(true);
 }
 function backToList(){restoreList.current=true;setView('search');setReturnToSearch(false);}
 async function addFromList(item:ContextItem){
  if(locked.current||pendingRef.current)return;
  locked.current=true;setBusy(true);
  try{await add(item);}catch{/* persist retains the failed request for retry */}finally{locked.current=false;setBusy(false);}
 }
 async function removeFromList(item:ContextItem){
  if(locked.current||pendingRef.current||disabled)return;locked.current=true;setBusy(true);
  try{await persist(currentItems.current.filter(value=>referenceKey(value.reference)!==referenceKey(item.reference)));}catch{/* persist retains failed changes for retry */}finally{locked.current=false;setBusy(false);}
 }
 async function retrySave(){setBusy(true);try{await persist(currentItems.current);}catch{/* persist retains the error */}finally{setBusy(false);}}
 function reloadMaterials(){setItems(query.data?.items||[]);setPending(false);pendingRef.current=false;setError('');void refresh();}
 useImperativeHandle(ref,()=>({openSearch:()=>show('search'),upload:files=>{void upload(files);},openReference:(reference,historical)=>{void openReference(reference,historical);}}));
 async function changeFile(reference:ContextReference){const file=await getContextFile(reference.id!,scope);await persist(currentItems.current.map(item=>referenceKey(item.reference)===referenceKey(reference)?{...item,reference,status:file.status,unavailable_reason:file.error_message}:item));setSelected(reference);}
 function note(sources:ContextReference[]=[]){setDocument(undefined);setSelected(null);setNewSources(sources);show('document');}
 const selectedItem=items.find(item=>selected&&referenceKey(item.reference)===referenceKey(selected));
 const reportCount = query.data?.documents.length || 0;
 return <ResearchAppearanceContext.Provider value={true}>
  {(showAddControls || reportCount > 0) && <div className={showAddControls ? styles.toolbar : styles.reportRow}>
   {showAddControls&&<><Button variant='ghost' disabled={disabled} onClick={()=>show('search')}>＋ {m.add}</Button><input ref={fileInput} className={styles.fileInput} type='file' multiple accept='.txt,.md,.markdown,.py,.js,.jsx,.ts,.tsx,.json,.yaml,.yml,.toml,.sql,.cpp,.cc,.h,.hpp,.rs,.go,.r,.sh,.css,.html,.csv,.xlsx,.pdf,.png,.jpg,.jpeg,.webp' onChange={e=>{void upload(Array.from(e.target.files||[]));e.target.value='';}}/><Button variant='ghost' disabled={disabled||busy||pending} onClick={()=>fileInput.current?.click()}>{m.upload}</Button></>}
   {scope && (reportCount > 0 ? <Button variant='ghost' onClick={()=>show('artifacts')}>{m.artifacts} · {reportCount}</Button> : <Button variant='ghost' disabled={disabled} onClick={()=>note()}>{m.newArtifact}</Button>)}
  </div>}
  {!!items.length&&<div className={styles.tags} aria-label={m.materials}>{items.map(item=><div className={styles.tag} key={referenceKey(item.reference)}><button type='button' onClick={()=>void openReference(item.reference)}><span>{item.title===item.reference.id?m[item.reference.kind]:item.title}</span><MaterialMetadata item={item}/>{item.reference.pages?.length?<small>{m.page} {item.reference.pages.join(', ')}</small>:null}{(item.unavailable_reason||item.status==='failed')&&<small className={styles.error}>{item.unavailable_reason||m.failed}</small>}{pending&&<small>{m.pendingSave}</small>}</button><button type='button' aria-label={`${m.remove} ${item.title}`} disabled={disabled||busy||pending} onClick={()=>void removeFromList(item)}>×</button></div>)}</div>}
  {items.length>0&&<p className={styles.hint}>{m.persistent}</p>}
  {busy&&<p role='status' className={styles.hint}>{m.loading}</p>}
  {(error||query.error)&&<p role='alert' className={styles.error}>{error||query.error}</p>}
  {pending&&!busy&&!open&&<p className={styles.error}>{m.addContextError} <Button onClick={()=>void retrySave()}>{m.retry}</Button> <Button onClick={reloadMaterials}>{m.retryLoading}</Button></p>}
  {query.error&&<Button onClick={()=>void refresh()}>{m.retryLoading}</Button>}
  {visualUnsupported&&<p role='alert' className={styles.error}>{m.visualUnavailable}</p>}{imageCount>8&&<p role='alert' className={styles.error}>{m.imageLimit}</p>}{imageCount>0&&!inputModalities&&<p className={styles.hint}>{m.visualUnknown}</p>}
  <Dialog.Root modal={!inline} open={open && workspaceActive} onOpenChange={setOpen}><Dialog.Portal>{!inline&&<Dialog.Overlay className={styles.overlay}/>}<Dialog.Content style={inline?{top:inlineTop}:undefined} className={`${styles.drawer} ${inline?styles.inlineDrawer:''} ${expanded?styles.expanded:''} ${researchAppearance}`} aria-describedby={undefined} onInteractOutside={event=>{if(inline)event.preventDefault();}} onOpenAutoFocus={event=>{if(view==='search'){event.preventDefault();searchInput.current?.focus();}else if(inline)event.preventDefault();}} onCloseAutoFocus={event=>{event.preventDefault();
    // Switching between drawer and inline mode remounts the dialog while it is still open.
    if(!body.current?.isConnected && workspaceActive && (!router.query.tab||router.query.tab==='discussion') && focusReturn.current?.isConnected)focusReturn.current.focus();
   }}><div className={styles.header}><Dialog.Title>{view==='search'?m.add:view==='artifacts'?m.artifacts:view==='document'?document?.title||m.newArtifact:selectedItem?.title||m.preview}</Dialog.Title><Button variant='ghost' onClick={()=>setExpanded(!expanded)} aria-label={expanded?m.collapse:m.expand}>{expanded?'↙':'↗'}</Button><Dialog.Close asChild><Button variant='ghost' aria-label={m.close}>×</Button></Dialog.Close></div><div className={styles.body} ref={body}>
   {error&&<p role='alert' className={styles.error}>{error}</p>}
   {returnToSearch&&<Button ref={backButton} className={styles.back} variant='ghost' onClick={backToList}>← {m.backToList}</Button>}
   {pending&&!busy&&<div className={styles.error}><p>{m.addContextError}</p><div className={styles.actions}><Button onClick={()=>void retrySave()}>{m.retry}</Button><Button onClick={reloadMaterials}>{m.retryLoading}</Button></div></div>}
   <div className={styles.stack} hidden={view!=='search'}>
    <details className={styles.addedMaterials} open><summary>{m.addedMaterials} ({savedItems.length})</summary><ul aria-label={m.addedMaterials}>{savedItems.map(item=><li key={referenceKey(item.reference)}><button type='button' onClick={()=>previewFromList(item.reference)}>{item.title}<small>{m[item.reference.kind]}{item.version||item.reference.revision?` · v${item.version||item.reference.revision}`:''}</small></button><Button variant='ghost' aria-label={`${m.remove} ${item.title}`} disabled={disabled||busy||pending} onClick={()=>void removeFromList(item)}>{m.remove}</Button></li>)}</ul>{!savedItems.length&&<p className={styles.hint}>{m.empty}</p>}</details>
    <div className={styles.searchTools}>
     <input ref={searchInput} aria-label={m.search} value={search} placeholder={m.searchPlaceholder} onChange={e=>{setSearch(e.target.value);setOffset(0);}}/>
     <SelectControl aria-label={m.materialType} value={kind} onValueChange={value=>changeKind(value as typeof kind)} options={(['strategy_type','strategy','backtest','plan','analysis','study','document'] as const).map(value=>({value,label:m[value]}))} layer='calc(var(--layer-dialog) + 2)'/>
     <Button disabled={disabled||busy||pending} onClick={()=>fileInput.current?.click()}>{m.upload}</Button>
    </div>
    <details className={styles.filters}><summary>{m.moreFilters}</summary><div className={styles.filterGrid}>
     {categoryKinds.includes(kind)&&<label>{m.strategyCategory}<SelectControl aria-label={m.strategyCategory} value={category||'all'} onValueChange={value=>{setCategory(value==='all'?'':value);setOffset(0);}} options={[{value:'all',label:m.all},...(catalog.data||[]).map(item=>({value:item.strategy_type,label:isStrategyType(item.strategy_type)?getStrategyCategoryPresentation(item.strategy_type,locale).label:item.strategy_type}))]} layer='calc(var(--layer-dialog) + 2)'/></label>}
     <label>{m.selectionFilter}<SelectControl aria-label={m.selectionFilter} value={selection} onValueChange={value=>{setSelection(value as typeof selection);setOffset(0);}} options={[{value:'all',label:m.all},{value:'added',label:m.added},{value:'unadded',label:m.notAdded}]} layer='calc(var(--layer-dialog) + 2)'/></label>
     {versionKinds.includes(kind)&&<label>{m.versionFilter}<input type='number' min='1' step='1' value={versionFilter} onChange={e=>{setVersionFilter(e.target.value);setOffset(0);}}/></label>}
     {kind!=='strategy_type'&&<><label>{m.createdFrom}<input type='date' value={dateFrom} onChange={e=>{setDateFrom(e.target.value);setOffset(0);}}/></label><label>{m.createdTo}<input type='date' value={dateTo} onChange={e=>{setDateTo(e.target.value);setOffset(0);}}/></label></>}
    </div><Button variant='ghost' onClick={clearFilters}>{m.clearFilters}</Button></details>
    {!filtersValid&&<p role='alert'>{m.invalidFilters}</p>}
    <p className={styles.hint}>{m.fileLimit}{!scope?` · ${m.temporary}`:''}</p>
    {results.error&&<p role='alert' className={styles.error}>{results.error}<Button onClick={()=>void results.refresh()}>{m.retry}</Button></p>}
    {catalog.error&&<p role='status' className={styles.hint}>{locale==='zh-CN'?'当前默认参数比较暂不可用':'Current-default parameter comparison is unavailable'}</p>}
    {results.loading&&!results.data?<p role='status'>{m.loading}</p>:!results.data?.items.length&&<p className={styles.hint}>{m.noResults}</p>}
    <ul className={styles.results} aria-label={m.search}>
     {results.data?.items.map(item=>{
      const existing=savedItems.find(value=>referenceKey(value.reference)===referenceKey(item.reference));
      const added=!!existing&&(existing.version??existing.reference.revision??null)===(item.version??item.reference.revision??null);
      const unavailable=item.unavailable_reason||item.status==='failed';
      return <li key={`${referenceKey(item.reference)}:${item.reference.revision}:${item.version}`} className={styles.result}>
       <div className={styles.resultInfo}><strong>{item.title===item.reference.id?m[item.reference.kind]:item.title}</strong><MaterialMetadata item={item}/><MaterialParameterComparison item={item} catalog={catalog.data||undefined}/>{item.description&&<p className={styles.description}>{item.description}</p>}{item.created_at&&<time className={styles.hint} dateTime={item.created_at}>{new Date(item.created_at).toLocaleDateString(locale)}</time>}{unavailable&&<p className={styles.error}>{item.unavailable_reason||m.failed}</p>}</div>
       <div className={styles.resultActions}><Button variant='secondary' disabled={disabled||busy||pending||!!unavailable&&!added} onClick={()=>void (added?removeFromList(existing!):addFromList(item))}>{added?m.remove:existing?m.updateReference:m.addSelected}</Button>{added&&<Button variant='ghost' disabled={busy||pending||!!unavailable} onClick={()=>previewFromList(item.reference)}>{m.preview}</Button>}{item.reference.kind==='strategy'&&item.strategy_type&&<Link href={{pathname:'/research/new',query:{strategy_type:item.strategy_type,context_kind:'strategy',context_id:item.reference.id,context_title:item.title}}}>{locale==='zh-CN'?'以当前规则新建研究':'New study using current rules'}</Link>}</div>
      </li>;
     })}
    </ul>
    <div className={styles.pagination}><Button disabled={offset===0} onClick={()=>setOffset(Math.max(0,offset-20))}>{m.previous}</Button><span className={styles.hint}>{results.data?`${Math.min(offset+1,results.data.total)}–${Math.min(offset+20,results.data.total)} / ${results.data.total}`:''}</span><Button disabled={!results.data||offset+20>=results.data.total} onClick={()=>setOffset(offset+20)}>{m.next}</Button></div>
   </div>
   {view==='artifacts'&&<div className={styles.stack}>{scope&&<Button disabled={disabled} onClick={()=>note()}>{m.newArtifact}</Button>}{query.data?.documents.map(item=><button key={`${item.id}:${item.revision}`} type='button' className={styles.card} onClick={()=>void openReference(item.reference)}><strong>{item.title}</strong><small>{m.document} · {m.revision} {item.revision} · {item.status==='ready'?m.ready:item.status} ↗</small>{item.unavailable_reason&&<small>{item.unavailable_reason}</small>}</button>)}{!query.data?.documents.length&&<p className={styles.hint}>{m.noResults}</p>}</div>}
   {view==='preview'&&selected&&(selected.kind==='file'?<ResearchFilePreview key={selected.id} reference={selected} scope={scope} onChange={changeFile} readOnly={readOnly||disabled}/>:<div className={styles.stack}><p className={styles.hint}>{m.readOnly}</p>{busy?<p>{m.loading}</p>:formal?.kind==='plan'?<PlanReview plan={formal.value} previous={null}/>:formal?.kind==='analysis'?<SavedAnalysis analysis={formal.value}/>:formal?.kind==='study'?<StudyResults studies={[formal.value]} topicId={formal.value.topic_id}/>:<pre className={styles.summary}>{typeof objectContent==='string'?objectContent:JSON.stringify(objectContent,null,2)}</pre>}{formal&&<Link href={`/research/${formal.value.topic_id}?tab=${formal.kind==='plan'?'plan':'conclusion'}`}>{m.openSource}</Link>}{contextSourceLink(selected)&&<Link href={contextSourceLink(selected)!}>{m.openSource}</Link>}{scope&&<Button disabled={disabled} onClick={()=>note([selected])}>{m.newNote}</Button>}</div>)}
   {view==='document'&&scope&&(busy?<p>{m.loading}</p>:!selected||document?<ResearchDocumentEditor key={`${document?.id||'new'}:${document?.revision||0}`} scope={scope} document={document} initialSources={newSources} onSaved={saved=>{setDocument(saved);setSelected({kind:'document',id:saved.id,revision:saved.revision});void refresh();}}/>:null)}
  </div></Dialog.Content></Dialog.Portal></Dialog.Root>
 </ResearchAppearanceContext.Provider>;
});
