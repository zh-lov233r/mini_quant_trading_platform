import {useState} from 'react';
import {Button} from '@/components/workspace/Button';
import {useI18n} from '@/i18n/provider';
import {knowledgeMessages} from '@/i18n/messages/knowledge';
import type {KnowledgeContent} from '@/types/knowledge';
import styles from '@/styles/Research.module.css';

export default function KnowledgeEditor({initial,onSave,onCancel}:{initial?:KnowledgeContent;onSave:(value:KnowledgeContent)=>Promise<void>;onCancel:()=>void}){
 const {locale}=useI18n(),m=knowledgeMessages[locale];
 const [value,setValue]=useState<KnowledgeContent>({title:initial?.title??'',summary:initial?.summary??'',content:initial?.content??'',applicability:initial?.applicability??'',limitations:initial?.limitations??'',strategy_types:initial?.strategy_types??[],tags:initial?.tags??[],conflicts_with:initial?.conflicts_with??[]});
 const [busy,setBusy]=useState(false),[error,setError]=useState('');
 return <form className={styles.stack} onSubmit={async e=>{e.preventDefault();if(busy)return;setBusy(true);setError('');try{await onSave({...value,strategy_types:value.strategy_types.map(s=>s.trim()).filter(Boolean),tags:value.tags.map(s=>s.trim()).filter(Boolean),conflicts_with:value.conflicts_with.map(s=>s.trim()).filter(Boolean)});}catch(err){setError(String(err));}finally{setBusy(false);}}}>
 {(['title','summary','content','applicability','limitations'] as const).map(field=><label className={styles.label} key={field}>{field==='title'?m.itemTitle:m[field]}<textarea className={styles.input} rows={field==='title'?1:field==='content'?10:3} required={['title','summary','content'].includes(field)} maxLength={field==='title'?160:field==='summary'?1000:field==='content'?24000:3000} value={value[field]} onChange={e=>setValue({...value,[field]:e.target.value})}/></label>)}
 {(['strategy_types','tags','conflicts_with'] as const).map(field=><label className={styles.label} key={field}>{field==='tags'?m.tags:field==='conflicts_with'?m.conflicts:m.strategyTypes}<input className={styles.searchInput} value={value[field].join(',')} onChange={e=>setValue({...value,[field]:e.target.value.split(',')})}/></label>)}
 {error&&<p role='alert'>{error}</p>}<div className={styles.toolbar}><Button type='submit' variant='primary' disabled={busy}>{m.save}</Button><Button disabled={busy} onClick={onCancel}>{m.cancel}</Button></div>
 </form>;
}
