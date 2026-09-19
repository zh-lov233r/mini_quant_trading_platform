import ProjectSelect from './ProjectSelect';
import { useRef, useState } from 'react';
import { useRouter } from 'next/router';
import { createResearchTopic } from '@/api/research-topics';
import type { ResearchSource } from '@/types/research-topics';
import { useI18n } from '@/i18n/provider';
import { researchMessages } from '@/i18n/messages/research';
import styles from '@/styles/Research.module.css';

export default function ResearchCreateForm({ source,projectId }: { source?: ResearchSource;projectId?:string }) {
  const { locale } = useI18n(); const m = researchMessages[locale]; const router = useRouter();
  const [project,setProject]=useState<string|null>(projectId||null);
  const [question, setQuestion] = useState(''), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const key = useRef<string>(), locked = useRef(false);
  return <form className={styles.stack} onSubmit={async e => {
    e.preventDefault(); if (locked.current) return; locked.current = true; setBusy(true); setError('');
    try { key.current ||= crypto.randomUUID(); const topic = await createResearchTopic({ question,project_id:project, ...(source?.type && source.id ? { source_type: source.type, source_id: source.id } : {}) }, key.current); await router.push(`/research/${topic.id}`); }
    catch (err) { setError(err instanceof Error ? err.message : String(err)); }
    finally { locked.current = false; setBusy(false); }
  }}>
    {!projectId&&<ProjectSelect value={project} onChange={value=>{setProject(value);key.current=undefined;}}/>}
    {source?.id && <p>{m.source}: {source.name || source.id}{source.version != null && ` · v${source.version}`}</p>}
    <label className={styles.label}>{m.question}<textarea className={styles.input} required maxLength={4000} value={question} placeholder={m.placeholder} onChange={e => { setQuestion(e.target.value); key.current = undefined; }} /></label>
    {error && <p role='alert' className={styles.error}>{error}</p>}
    <button className={styles.button} disabled={busy || !question.trim()}>{busy ? m.creating : m.create}</button>
  </form>;
}
