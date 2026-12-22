import type {CreationOrigin} from '@/types/research-topics';
import {useI18n} from '@/i18n/provider';
import styles from './ResearchWorkspace.module.css';

const codexTopics = new Set(process.env.NEXT_PUBLIC_CODEX_TOPIC_IDS?.split(',').map(id => id.trim()).filter(Boolean));

export default function TopicOrigin({id, origin}: {id: string; origin: CreationOrigin}) {
  const {locale} = useI18n();
  const zh = locale === 'zh-CN';
  const codex = origin === 'codex' || (origin === 'direct' && codexTopics.has(id));
  const label = codex ? (zh ? 'Codex 创建' : 'Created by Codex')
    : origin === 'platform' ? (zh ? '平台创建' : 'Platform')
    : (zh ? '直接创建' : 'Direct');
  return <span className={styles.origin} data-codex={codex}>{label}</span>;
}
