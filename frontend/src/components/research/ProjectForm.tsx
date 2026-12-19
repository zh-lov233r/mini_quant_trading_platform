import { Button } from "@/components/workspace/Button";
import {useRef,useState} from 'react';
import {useI18n} from '@/i18n/provider';
import {projectMessages} from '@/i18n/messages/projects';
import type {ProjectInput} from '@/types/research-projects';
import styles from '@/styles/Research.module.css';
export default function ProjectForm({initial,onSave}:{initial?:ProjectInput;onSave:(value:ProjectInput,key:string)=>Promise<void>}) {
 const {locale}=useI18n(),m=projectMessages[locale];const [value,setValue]=useState<ProjectInput>(initial||{name:'',goal:'',background:'',scope:''}),[busy,setBusy]=useState(false),[error,setError]=useState('');const key=useRef<string>();const locked=useRef(false);
 return <form className={styles.stack} onSubmit={async e=>{e.preventDefault();if(locked.current)return;locked.current=true;setBusy(true);setError('');try{key.current ||= crypto.randomUUID();await onSave(value,key.current);}catch(err){setError(String(err));}finally{locked.current=false;setBusy(false);}}}>
 {(['name','goal','background','scope'] as const).map(field=><label className={styles.label} key={field}>{m[field]}<textarea className={styles.input} rows={field==='name'?1:3} required={field==='name'||field==='goal'} maxLength={field==='name'?160:field==='background'?8000:4000} value={value[field]} onChange={e=>{key.current=undefined;setValue({...value,[field]:e.target.value});}}/></label>)}
 {error&&<p role='alert' className={styles.error}>{error}</p>}<Button type="submit" variant="primary" className={styles.button} disabled={busy||!value.name.trim()||!value.goal.trim()}>{busy?m.loading:m.save}</Button></form>;
}
