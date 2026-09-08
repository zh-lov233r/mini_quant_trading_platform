import Link from "next/link";
import { useRouter } from "next/router";
import { useCallback,useEffect,useRef,useState } from "react";
import AppShell from "@/components/AppShell";
import { WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import { SelectControl } from "@/components/workspace/SelectControl";
import { useI18n } from "@/i18n/provider";
import { researchMessages,researchStatus } from "@/i18n/messages/research";
import { createResearchTopic,listResearchTopics } from "@/api/research-topics";
import type { ResearchTopic } from "@/types/research-topics";
import styles from "@/styles/Research.module.css";

export default function ResearchHomePage(){
 const {locale}=useI18n();const m=researchMessages[locale];const router=useRouter();
 const [items,setItems]=useState<ResearchTopic[]>([]);const [question,setQuestion]=useState("");const [status,setStatus]=useState("");const [offset,setOffset]=useState(0);
 const submitKey=useRef<string>();
  const [loading,setLoading]=useState(true);const [busy,setBusy]=useState(false);const [error,setError]=useState("");
 const refresh=useCallback(async()=>{try{const data=await listResearchTopics(offset,status);setItems(data.items);setError("");}catch(err){setError(err instanceof Error?err.message:String(err));}finally{setLoading(false);}},[offset,status]);
 useEffect(()=>{setLoading(true);void refresh();const timer=setInterval(()=>void refresh(),5000);return()=>clearInterval(timer);},[refresh]);
 return <AppShell title={m.title} subtitle={m.subtitle} actions={<WorkspaceDialog triggerLabel={m.create} title={m.create}>
  <form className={styles.stack} onSubmit={async e=>{e.preventDefault();setBusy(true);setError("");try{submitKey.current ||= crypto.randomUUID();const topic=await createResearchTopic({question},submitKey.current);await router.push(`/research/${topic.id}`);}catch(err){setError(err instanceof Error?err.message:String(err));setBusy(false);}}}>
   <label className={styles.label}>{m.question}<textarea className={styles.input} value={question} onChange={e=>{setQuestion(e.target.value);submitKey.current=undefined;}} required maxLength={4000} placeholder={m.placeholder}/></label>
   {error&&<p role="alert" className={styles.error}>{error}</p>}<button disabled={busy||!question.trim()} className={styles.button}>{busy?m.creating:m.create}</button>
  </form></WorkspaceDialog>}>
  <div className={styles.stack}>{error&&<p role="alert" className={styles.error}>{error}</p>}
   <section className={styles.panel}><div className={styles.toolbar}>
    <SelectControl aria-label={m.all} value={status} onValueChange={value=>{setStatus(value);setOffset(0);}} options={[{value:"",label:m.all},...(["running","waiting_ai","waiting_user","completed","cancelled"] as const).map(value=>({value,label:researchStatus(value,locale)}))]}/>
    <button className={styles.button} onClick={()=>void refresh()}>{m.refresh}</button></div>
    {loading?<p className={styles.muted}>{m.loading}</p>:items.length===0?<p className={styles.muted}>{m.empty}</p>:<div className={styles.cards}>{items.map(topic=><Link key={topic.id} href={`/research/${topic.id}`} className={styles.card}><div><strong>{topic.title}</strong><p className={styles.muted}>{topic.question}</p><p className={styles.small}>{new Date(topic.updated_at).toLocaleString(locale)}</p></div><span className={styles.badge}>{researchStatus(topic.status,locale)}</span></Link>)}</div>}
   </section><div className={styles.footer}><button className={styles.button} disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-50))}>{m.previous}</button><button className={styles.button} disabled={items.length<50} onClick={()=>setOffset(offset+50)}>{m.next}</button></div>
  </div></AppShell>;
}
