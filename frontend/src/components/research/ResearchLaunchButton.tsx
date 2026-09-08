import { useRef, useState } from "react";
import { useRouter } from "next/router";
import { createResearchTopic } from "@/api/research-topics";
import { WorkspaceDialog } from "@/components/workspace/WorkspaceDialog";
import { useI18n } from "@/i18n/provider";
import { researchMessages } from "@/i18n/messages/research";
import styles from "@/styles/Research.module.css";

export default function ResearchLaunchButton({sourceType,sourceId,sourceName,sourceVersion}:{sourceType:"strategy"|"backtest";sourceId:string;sourceName:string;sourceVersion:number}) {
  const {locale}=useI18n();const m=researchMessages[locale];const router=useRouter();
  const submitKey=useRef<string>();
  const [question,setQuestion]=useState("");const [busy,setBusy]=useState(false);const [error,setError]=useState("");
  return <WorkspaceDialog layer={1400} triggerLabel={m[sourceType]} title={m.create}>
    <form className={styles.stack} onSubmit={async e=>{e.preventDefault();if(busy)return;setBusy(true);setError("");try {
      submitKey.current ||= crypto.randomUUID();const topic=await createResearchTopic({question,source_type:sourceType,source_id:sourceId},submitKey.current);await router.push(`/research/${topic.id}`);
    } catch(err){setError(err instanceof Error?err.message:String(err));setBusy(false);}}}>
      <p>{m.source}: {sourceName} · v{sourceVersion}</p><label className={styles.label}>{m.question}<textarea className={styles.input} value={question} onChange={e=>{setQuestion(e.target.value);submitKey.current=undefined;}} required maxLength={4000} placeholder={m.placeholder}/></label>
      {error&&<p role="alert" className={styles.error}>{error}</p>}
      <button className={styles.button} disabled={busy||!question.trim()}>{busy?m.creating:m.create}</button>
    </form>
  </WorkspaceDialog>;
}
