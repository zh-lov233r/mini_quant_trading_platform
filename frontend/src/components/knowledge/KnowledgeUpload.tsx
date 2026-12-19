import {useRef,useState} from 'react';
import {Button} from '@/components/workspace/Button';
import {uploadKnowledgeAsset,extractKnowledgeDocument} from '@/api/knowledge';
import {useI18n} from '@/i18n/provider';
import {knowledgeMessages} from '@/i18n/messages/knowledge';
import type {KnowledgeAsset} from '@/types/knowledge';
import {parseKnowledgePages} from '@/utils/knowledge';
import KnowledgeAssetPreview from './KnowledgeAssetPreview';
import styles from '@/styles/Research.module.css';

export default function KnowledgeUpload({onQueued}:{onQueued:()=>void}){
 const {locale}=useI18n(),m=knowledgeMessages[locale];
 const [file,setFile]=useState<File|null>(null),[asset,setAsset]=useState<KnowledgeAsset|null>(null),[title,setTitle]=useState(''),[pages,setPages]=useState(''),[previewFirst,setPreviewFirst]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const uploadKey=useRef(''),extractRequest=useRef({payload:'',key:''});
 async function extract(ready:KnowledgeAsset,selected:number[]){const label=title.trim()||ready.filename,payload=JSON.stringify([ready.id,label,selected]);if(extractRequest.current.payload!==payload)extractRequest.current={payload,key:crypto.randomUUID()};await extractKnowledgeDocument(ready.id,label,selected,extractRequest.current.key);setAsset(null);setFile(null);onQueued();}
 return <section className={styles.stack}><h2>{m.upload}</h2><p>{m.needsReview}</p>
 <form className={styles.stack} onSubmit={async e=>{e.preventDefault();if(!file||busy)return;setBusy(true);setError('');try{uploadKey.current ||= crypto.randomUUID();const ready=await uploadKnowledgeAsset(file,uploadKey.current);setAsset(ready);if(ready.status!=='ready')throw new Error(ready.error_code??ready.status);if(!ready.needs_selected_pages&&!(ready.kind==='pdf'&&previewFirst))await extract(ready,[]);}catch(err){setError(String(err));}finally{setBusy(false);}}}>
 <label className={styles.label}>{m.file}<input type='file' required onChange={e=>{uploadKey.current='';setFile(e.target.files?.[0]??null);setAsset(null);setPages('');setPreviewFirst(false);}}/></label><label className={styles.label}>{m.itemTitle}<input className={styles.searchInput} value={title} maxLength={160} onChange={e=>setTitle(e.target.value)}/></label>{file?.name.toLowerCase().endsWith('.pdf')&&<label><input type='checkbox' checked={previewFirst} disabled={busy||!!asset} onChange={e=>setPreviewFirst(e.target.checked)}/>{m.previewFirst}</label>}<p className={styles.muted}>{m.textCoverage}</p><Button type='submit' disabled={!file||busy||!!asset}>{m.upload}</Button></form>
 {error&&<p role='alert'>{error}</p>}{asset&&<><p>{m.assetReady}: {asset.filename}</p>{asset.needs_selected_pages&&<p>{m.pageRequired}</p>}
 <KnowledgeAssetPreview assetId={asset.id} selectedPages={parseKnowledgePages(pages,asset.page_count)??[]} onPagesChange={selected=>setPages(selected.join(', '))}/>
 <form className={styles.stack} onSubmit={async e=>{e.preventDefault();const selected=parseKnowledgePages(pages,asset.page_count);if(selected===null||asset.needs_selected_pages&&!selected.length){setError(m.pageError);return;}setBusy(true);setError('');try{await extract(asset,selected);}catch(err){setError(String(err));}finally{setBusy(false);}}}><label>{m.pages}<input value={pages} onChange={e=>setPages(e.target.value)}/></label><Button disabled={busy||asset.status!=='ready'} type='submit'>{m.upload}</Button></form>
 </>}
 </section>;
}
