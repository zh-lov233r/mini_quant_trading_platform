import { useWorkspaceDirty } from "@/components/workspace/WorkspaceTabContext";
import {useEffect,useRef,useState} from 'react';
import {Button} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import {ApiError} from '@/api/client';
import {createResearchDocument,getResearchDocument,updateResearchDocument} from '@/api/research-context';
import type {ContextScope,ContextReference,DocumentKind,DocumentTable,ResearchDocument} from '@/types/research-context';
import {useI18n} from '@/i18n/provider';
import {researchContextMessages} from '@/i18n/messages/research-context';
import ResearchMarkdown from './ResearchMarkdown';
import styles from './ResearchMaterials.module.css';
export function emptyDocumentTable():DocumentTable{return {columns:[{key:'column_1',name:'Column 1',type:'string'}],rows:[{column_1:null}]};}
export function tableCell(value:string,type:DocumentTable['columns'][number]['type']):string|number|boolean|null{if(value==='')return null;if(type==='number'){const number=Number(value);if(!Number.isFinite(number))throw new Error('finite_number_required');return number;}return type==='boolean'?value==='true':value;}
export default function ResearchDocumentEditor({scope,document:original,initialSources=[],onSaved}:{scope:ContextScope;document?:ResearchDocument;initialSources?:ContextReference[];onSaved:(document:ResearchDocument)=>void}){
 const {locale}=useI18n(),m=researchContextMessages[locale];
 const storageKey=`research-document:${scope.kind}:${scope.id}:${original?.id||'new'}:${original?.revision||0}`;
 const [kind,setKind]=useState<DocumentKind>(original?.kind||'markdown'),[title,setTitle]=useState(original?.title||''),[content,setContent]=useState<string|DocumentTable>(original?.content||''),[language,setLanguage]=useState(original?.language||''),[base,setBase]=useState(original?.revision||0),[editing,setEditing]=useState(!original),[dirty,setDirty]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState(''),[latest,setLatest]=useState<ResearchDocument|null>(null),[restored,setRestored]=useState(false),[sources,setSources]=useState(original?.sources||initialSources);
 useWorkspaceDirty(`document:${storageKey}`,dirty);
 const request=useRef({payload:'',key:''});
 useEffect(()=>{const saved=sessionStorage.getItem(storageKey);if(saved&&original?.editable!==false){try{const draft=JSON.parse(saved) as {kind:DocumentKind;title:string;content:string|DocumentTable;language:string;base:number;sources?:ContextReference[]};setKind(draft.kind);setTitle(draft.title);setContent(draft.content);setLanguage(draft.language);setBase(draft.base);if(draft.sources)setSources(draft.sources);setDirty(true);setEditing(true);}catch{sessionStorage.removeItem(storageKey);}}setRestored(true);},[storageKey,original?.editable]);
 useEffect(()=>{if(restored&&dirty)sessionStorage.setItem(storageKey,JSON.stringify({kind,title,content,language,base,sources}));},[restored,dirty,storageKey,kind,title,content,language,base,sources]);
 async function save(){setBusy(true);setError('');try{const input={title,content,language:kind==='code'?language:null,sources},payload=JSON.stringify([input,base,kind]);if(request.current.payload!==payload){const savedRequest=sessionStorage.getItem(`${storageKey}:request`);request.current={payload,key:savedRequest&&savedRequest.slice(37)===payload?savedRequest.slice(0,36):crypto.randomUUID()};sessionStorage.setItem(`${storageKey}:request`,`${request.current.key}\n${payload}`);}const saved=original?await updateResearchDocument(scope,original.id,{...input,base_revision:base},request.current.key):await createResearchDocument(scope,{...input,kind},request.current.key);sessionStorage.removeItem(storageKey);sessionStorage.removeItem(`${storageKey}:request`);setDirty(false);onSaved(saved);}catch(e){setError(e instanceof ApiError&&e.status===409?m.conflict:e instanceof Error?e.message:String(e));}finally{setBusy(false);}}
 async function viewLatest(){if(!original)return;setBusy(true);try{setLatest(await getResearchDocument(scope,original.id));}catch(e){setError(String(e));}finally{setBusy(false);}}
 function setTable(table:DocumentTable){setContent(table);setDirty(true);}
 const table=typeof content==='string'?null:content;
 return <div className={styles.stack}>
  {original&&<div className={styles.actions}><span>{m.revision} {original.revision}</span>{original.editable&&<Button variant='ghost' onClick={()=>setEditing(!editing)}>{editing?m.preview:m.edit}</Button>}{original.editable&&<Button variant='ghost' disabled={busy} onClick={()=>void viewLatest()}>{m.latest}</Button>}</div>}
  {original?.current_revision&&original.current_revision>original.revision&&<p className={styles.hint}>{original.editable?m.historical:(locale==='zh-CN'?'跨研究引用固定在此修订；需要更新时，请在“添加上下文”重新选择。':'This cross-research reference is pinned. Select a newer revision through Add context to update it.')}</p>}
  {dirty&&<p className={styles.notice} role='status'>{m.unsaved}</p>}
  {error&&<p className={styles.error} role='alert'>{error}</p>}
  {latest&&<details open className={styles.note}><summary>{m.latest} · {latest.revision}</summary>{typeof latest.content==='string'?<ResearchMarkdown text={latest.content}/>:<pre className={styles.summary}>{JSON.stringify(latest.content,null,2)}</pre>}<Button disabled={!editing||latest.revision===base} onClick={()=>{setBase(latest.revision);setDirty(true);setError('');}}>{locale==='zh-CN'?'已审阅，以此版本为基础保存我的修改':'Reviewed: use this revision as the base for my edits'}</Button></details>}
  {sources.length>0&&<details><summary>{m.sources} · {sources.length}</summary><ul>{sources.map((source,index)=><li className={styles.hint} key={index}>{m[source.kind]} · {source.id||source.strategy_type}{source.revision?` · v${source.revision}`:''}{source.pages?.length?` · ${m.page} ${source.pages.join(', ')}`:''}</li>)}</ul></details>}
  {editing?<>
   <label>{m.title}<input value={title} maxLength={160} onChange={e=>{setTitle(e.target.value);setDirty(true);}}/></label>
   {!original&&<label title={locale==='zh-CN'?'清空内容后可切换文档类型':'Clear content to change the document type'}>{m.document}
    <SelectControl aria-label={m.document} value={kind} layer='calc(var(--layer-dialog) + 2)'
     disabled={typeof content==='string'?content.length>0:content.rows.some(row=>Object.values(row).some(value=>value!==null))}
     onValueChange={value=>{const next=value as DocumentKind;setKind(next);setContent(next==='table'?emptyDocumentTable():'');setDirty(true);}}
     options={(['markdown','table','code'] as const).map(value=>({value,label:m[value]}))}/>
   </label>}
   {kind==='code'&&<label>{m.language}<input maxLength={40} value={language} onChange={e=>{setLanguage(e.target.value);setDirty(true);}}/></label>}
   {table?<><div className={styles.tableScroll}><table><thead><tr>{table.columns.map((column,index)=><th key={column.key}><label>{m.columnName}<input value={column.name} onChange={e=>setTable({...table,columns:table.columns.map((value,i)=>i===index?{...value,name:e.target.value}:value)})}/></label>
    <label title={locale==='zh-CN'?'先清空该列内容才能修改类型':'Clear this column before changing its type'}>{m.columnType}
     <SelectControl aria-label={m.columnType} disabled={table.rows.some(row=>row[column.key]!=null)}
      value={column.type} layer='calc(var(--layer-dialog) + 2)'
      onValueChange={next=>setTable({...table,columns:table.columns.map((value,i)=>i===index?{...value,type:next as typeof column.type}:value),rows:table.rows.map(row=>({...row,[column.key]:null}))})}
      options={[{value:'string',label:m.textType},{value:'number',label:m.numberType},{value:'boolean',label:m.booleanType}]}/>
    </label></th>)}<th/></tr></thead><tbody>{table.rows.map((row,index)=><tr key={index}>{table.columns.map(column=><td key={column.key}>{column.type==='boolean'?
    <SelectControl aria-label={`${column.name} ${index+1}`} value={row[column.key]==null?'':String(row[column.key])}
     layer='calc(var(--layer-dialog) + 2)'
     onValueChange={next=>setTable({...table,rows:table.rows.map((value,i)=>i===index?{...value,[column.key]:tableCell(next,'boolean')}:value)})}
     options={[{value:'',label:m.nullValue},{value:'true',label:'✓'},{value:'false',label:'✕'}]}/>
    :<input aria-label={`${column.name} ${index+1}`} type={column.type==='number'?'number':'text'} step='any' value={row[column.key]==null?'':String(row[column.key])} onChange={e=>{try{const cell=tableCell(e.target.value,column.type);setTable({...table,rows:table.rows.map((value,i)=>i===index?{...value,[column.key]:cell}:value)});setError('');}catch{setError(m.invalidNumber);}}}/>}</td>)}<td><Button aria-label={`${m.deleteRow} ${index+1}`} onClick={()=>setTable({...table,rows:table.rows.filter((_,i)=>i!==index)})}>×</Button></td></tr>)}</tbody></table></div><div className={styles.actions}><Button disabled={table.rows.length>=1000} onClick={()=>setTable({...table,rows:[...table.rows,Object.fromEntries(table.columns.map(column=>[column.key,null]))]})}>{m.addRow}</Button><Button disabled={table.columns.length>=50} onClick={()=>{const key=`column_${crypto.randomUUID()}`;setTable({...table,columns:[...table.columns,{key,name:m.columnName,type:'string'}],rows:table.rows.map(row=>({...row,[key]:null}))});}}>{m.addColumn}</Button></div></>:<textarea aria-label={m.document} className={styles.editor} value={typeof content==='string'?content:''} onChange={e=>{setContent(e.target.value);setDirty(true);}}/>}
   <div className={styles.footer}><Button variant='primary' disabled={busy||!title.trim()||!!error&&error===m.invalidNumber} onClick={()=>void save()}>{busy?m.loading:m.save}</Button><span className={styles.hint}> {m.revision} {base}</span></div>
  </>:<><h3>{title}</h3>{table?<div className={styles.tableScroll}><table><thead><tr>{table.columns.map(column=><th key={column.key}>{column.name}</th>)}</tr></thead><tbody>{table.rows.map((row,index)=><tr key={index}>{table.columns.map(column=><td key={column.key}>{row[column.key]==null?'—':String(row[column.key])}</td>)}</tr>)}</tbody></table></div>:kind==='code'?<pre className={styles.summary}><code>{String(content)}</code></pre>:<ResearchMarkdown text={String(content)}/>}</>}
 </div>;
}
