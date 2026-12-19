/* eslint-disable @next/next/no-img-element -- Authenticated blob previews use object URLs. */
import {useCallback,useEffect,useState} from 'react';
import {Button} from '@/components/workspace/Button';
import {getKnowledgeAsset,previewKnowledgeAsset,previewKnowledgePage} from '@/api/knowledge';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {knowledgeMessages} from '@/i18n/messages/knowledge';
import styles from '@/styles/Research.module.css';

export default function KnowledgeAssetPreview({assetId,onPagesChange,selectedPages=[]}:{assetId:string;onPagesChange?:(pages:number[])=>void;selectedPages?:number[]}){
 const {locale}=useI18n(),m=knowledgeMessages[locale];
 const [page,setPage]=useState(1),[sheet,setSheet]=useState(''),[offset,setOffset]=useState(0),[image,setImage]=useState(''),[error,setError]=useState('');
 const asset=useResearchQuery(useCallback(()=>getKnowledgeAsset(assetId),[assetId]),()=>true);
 const binary=asset.data?.kind==='pdf'||asset.data?.kind==='image';
 const preview=useResearchQuery(useCallback(()=>previewKnowledgeAsset(assetId,page,sheet,offset),[assetId,page,sheet,offset]),()=>true,!!asset.data&&asset.data.kind!=='image'&&asset.data.status==='ready');
 useEffect(()=>{if(!binary)return;let cancelled=false,url='';setImage('');setError('');void previewKnowledgePage(assetId,page).then(blob=>{url=URL.createObjectURL(blob);if(cancelled)URL.revokeObjectURL(url);else setImage(url);}).catch(err=>{if(!cancelled)setError(String(err));});return()=>{cancelled=true;if(url)URL.revokeObjectURL(url);};},[assetId,page,binary]);
 const data=preview.data,metadata=asset.data?.metadata;
 const sheets=metadata?.sheets;
 return <div className={styles.stack}>
 {(asset.error||preview.error||error)&&<p role='alert'>{asset.error||preview.error||error}</p>}
 {asset.data&&<><strong>{asset.data.filename}</strong>{asset.data.error_code&&<p role='alert'>{asset.data.error_code}</p>}
 {binary&&<><label>{m.pages}<input type='number' min={1} max={asset.data.page_count??1} value={page} onChange={e=>{const n=Number(e.target.value);if(Number.isInteger(n)&&n>=1&&n<=(asset.data?.page_count??1)){setPage(n);setOffset(0);}}}/></label>{image&&<img style={{maxWidth:'100%',maxHeight:640,objectFit:'contain'}} src={image} alt={`${asset.data.filename} · ${page}`}/>} {onPagesChange&&<label><input type='checkbox' checked={selectedPages.includes(page)} disabled={!selectedPages.includes(page)&&selectedPages.length>=8} onChange={()=>onPagesChange(selectedPages.includes(page)?selectedPages.filter(p=>p!==page):[...selectedPages,page].sort((a,b)=>a-b))}/>{m.pages}: {page}</label>}</>}
 {Array.isArray(sheets)&&<label>{locale==='zh-CN'?'工作表':'Sheet'}<select value={sheet} onChange={e=>{setSheet(e.target.value);setOffset(0);}}>{sheets.map((entry,index)=>{const name=entry&&typeof entry==='object'&&'name'in entry?String(entry.name):String(index);return <option key={name} value={name}>{name}</option>;})}</select></label>}
 {data?.rows?<div className={styles.tableScroll}><table className={styles.table}><thead><tr>{data.columns?.map((column,index)=><th key={index}>{column}</th>)}</tr></thead><tbody>{data.rows.map((row,index)=><tr key={index}>{row.map((cell,i)=><td key={i}>{cell==null?'—':String(cell)}</td>)}</tr>)}</tbody></table></div>:data?.text&&<pre className={styles.pre}>{data.text}</pre>}
 {data&&<div className={styles.toolbar}><Button disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-100))}>{m.previous}</Button><Button disabled={data.next_offset==null} onClick={()=>setOffset(data.next_offset??0)}>{m.next}</Button><span>{data.total}</span></div>}
 </>}
 <Button onClick={()=>{void asset.refresh();void preview.refresh();}}>{m.retry}</Button>
 </div>;
}
