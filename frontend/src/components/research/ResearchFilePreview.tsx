/* eslint-disable @next/next/no-img-element -- Authenticated private blob previews cannot use the image optimizer. */
import {useCallback,useEffect,useState} from 'react';
import {Button} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import {getContextFile,readContextFile,previewContextImage,retryContextFile,downloadContextFile} from '@/api/research-context';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import type {ContextReference,ContextScope} from '@/types/research-context';
import {useI18n} from '@/i18n/provider';
import {researchContextMessages} from '@/i18n/messages/research-context';
import styles from './ResearchMaterials.module.css';
export default function ResearchFilePreview({reference,onChange,readOnly=false,scope}:{scope?:ContextScope;reference:ContextReference;onChange:(reference:ContextReference)=>Promise<void>;readOnly?:boolean}){
 const {locale}=useI18n(),m=researchContextMessages[locale],id=reference.id||'';
 const [page,setPage]=useState(1),[sheet,setSheet]=useState(''),[offset,setOffset]=useState(0),[q,setQ]=useState(''),[search,setSearch]=useState(''),[image,setImage]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const scopeKind=scope?.kind,scopeId=scope?.id;
 const file=useResearchQuery(useCallback(()=>getContextFile(id,scopeKind&&scopeId?{kind:scopeKind,id:scopeId}:undefined),[id,scopeKind,scopeId]),()=>true,!!id);
 const content=useResearchQuery(useCallback(()=>readContextFile(id,{page,...(sheet?{sheet}:{}),offset,q:search},scopeKind&&scopeId?{kind:scopeKind,id:scopeId}:undefined),[id,page,sheet,offset,search,scopeKind,scopeId]),()=>true,file.data?.status==='ready'&&file.data.kind!=='image');
 const imageKind=file.data?.kind==='image'||file.data?.kind==='pdf',pages=reference.pages||[];
 useEffect(()=>{setPage(1);setOffset(0);setSheet('');setQ('');setSearch('');},[id]);
 useEffect(()=>{if(!imageKind||file.data?.status!=='ready')return;let cancelled=false,url='';setImage('');void previewContextImage(id,page,scopeKind&&scopeId?{kind:scopeKind,id:scopeId}:undefined).then(blob=>{url=URL.createObjectURL(blob);if(!cancelled)setImage(url);else URL.revokeObjectURL(url);}).catch(e=>{if(!cancelled)setError(String(e));});return()=>{cancelled=true;if(url)URL.revokeObjectURL(url);};},[id,page,imageKind,file.data?.status,scopeKind,scopeId]);
 async function selectPage(){setBusy(true);setError('');try{await onChange({...reference,pages:pages.includes(page)?pages.filter(value=>value!==page):[...pages,page].sort((a,b)=>a-b)});}catch(e){setError(String(e));}finally{setBusy(false);}}
 const data=content.data;
 return <div className={styles.stack}>
  {(file.error||content.error||error)&&<p role='alert' className={styles.error}>{file.error||content.error||error}</p>}
  {!file.data?<p>{m.loading}</p>:<>
   <div><strong>{file.data.filename}</strong><Button variant='ghost' disabled={busy} onClick={async()=>{setBusy(true);try{const blob=await downloadContextFile(id,scope),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=file.data!.filename;link.click();setTimeout(()=>URL.revokeObjectURL(url),0);}catch(e){setError(String(e));}finally{setBusy(false);}}}>{m.download}</Button><p className={styles.hint}>{file.data.media_type} · {(file.data.size_bytes/1024).toFixed(1)} KiB</p><p className={styles.hint}>{file.data.metadata.text_available?m.textReady:imageKind?m.imagePending:m.ready}</p></div>
   {file.data.status==='failed'?<div role='alert'><p>{file.data.error_message||file.data.error_code||m.failed}</p><Button disabled={busy} onClick={async()=>{setBusy(true);try{await retryContextFile(id,crypto.randomUUID(),scope);await file.refresh();if(!readOnly)await onChange(reference);}catch(e){setError(String(e));}finally{setBusy(false);}}}>{m.retry}</Button></div>:<>
    {imageKind&&<><div className={styles.row}><label>{m.page}<input type='number' min={1} max={file.data.metadata.page_count||1} value={page} onChange={e=>{const value=Number(e.target.value);if(Number.isInteger(value)&&value>=1&&value<=(file.data?.metadata.page_count||1)){setPage(value);setOffset(0);}}}/></label><span>/ {file.data.metadata.page_count||1}</span><Button disabled={page<=1} onClick={()=>{setPage(page-1);setOffset(0);}}>{m.previous}</Button><Button disabled={page>=(file.data.metadata.page_count||1)} onClick={()=>{setPage(page+1);setOffset(0);}}>{m.next}</Button></div>{image&&<img className={styles.preview} src={image} alt={`${file.data.filename} · ${m.page} ${page}`}/>}<div className={styles.pages}><label><input type='checkbox' disabled={busy||readOnly} checked={pages.includes(page)} onChange={()=>void selectPage()}/>{m.selectedPages} · {page}</label></div><p className={styles.hint}>{m.pagesHint} {m.selected}: {pages.join(', ')||'—'}</p></>}
    {!!file.data.metadata.sheets?.length&&<label>{m.sheet}
     <SelectControl aria-label={m.sheet} value={sheet||file.data.metadata.sheets[0].name}
      onValueChange={value=>{setSheet(value);setOffset(0);}}
      options={file.data.metadata.sheets.map(item=>({value:item.name,label:`${item.name} (${item.rows} × ${item.columns})`}))}
      layer='calc(var(--layer-dialog) + 2)'/>
    </label>}
    {file.data.kind!=='image'&&<><form className={styles.row} onSubmit={e=>{e.preventDefault();setSearch(q);setOffset(0);}}><label>{m.contentSearch}<input value={q} onChange={e=>setQ(e.target.value)}/></label><Button type='submit'>{m.locate}</Button></form>
     {content.loading&&!data?<p>{m.loading}</p>:data?.rows?<div className={styles.tableScroll}><table><thead><tr><th>{m.row}</th>{data.columns?.map((column,index)=><th key={index}>{column}</th>)}</tr></thead><tbody>{data.rows.map((row,index)=><tr key={index}><th>{data.row_numbers?.[index]??offset+index+1}</th>{row.map((cell,i)=><td key={i}>{cell==null?'—':String(cell)}</td>)}</tr>)}</tbody></table></div>:<pre className={styles.textPreview}>{data?.text||m.noText}</pre>}
     {!!data?.missing_formula_cells?.length&&<p className={styles.hint}>{m.formulaMissing} {JSON.stringify(data.missing_formula_cells)}</p>}
     <div className={styles.row}><label>{m.row}<input type='number' min={1} max={Math.max(1,data?.total||1)} value={offset+1} onChange={e=>{const value=Number(e.target.value);if(Number.isInteger(value)&&value>=1)setOffset(value-1);}}/></label><Button disabled={offset===0} onClick={()=>setOffset(Math.max(0,offset-100))}>{m.previous}</Button><Button disabled={data?.next_offset==null} onClick={()=>setOffset(data?.next_offset||0)}>{m.next}</Button></div>
    </>}
   </>}
  </>}
 </div>;
}
