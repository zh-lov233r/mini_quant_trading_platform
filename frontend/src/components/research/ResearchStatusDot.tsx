import {useI18n} from '@/i18n/provider';
import {navigationStatus,navigationTone,type ResearchNotice} from '@/utils/researchNavigationStatus';
import styles from './ResearchStatusDot.module.css';
export default function ResearchStatusDot({notice}:{notice?:ResearchNotice}) {
 const {locale}=useI18n();
 if(!notice)return null;
 const label=navigationStatus(notice,locale);
 return <span className={styles.dot} data-research-status={notice} data-tone={navigationTone(notice)} role="img" aria-label={label} title={label}/>;
}
