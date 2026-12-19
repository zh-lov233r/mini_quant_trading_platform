import {useI18n} from '@/i18n/provider';
import styles from '@/styles/Research.module.css';

export default function KnowledgeExtractionNotice({enabled}:{enabled:boolean}){
 const {locale}=useI18n();
 if(!enabled)return null;
 return <p className={styles.muted}>{locale==='zh-CN'?'批准此方案也包括结题后一次经验提炼。提炼结果先进入待审核；这次自动调用计入原课题的 max_auto_turns 和 max_auto_tokens，余额不足时会暂停。':'Approving this plan also authorizes one lesson extraction after completion. The result awaits review. This automatic call counts toward the original topic’s max_auto_turns and max_auto_tokens and pauses if the remaining budget is insufficient.'}</p>;
}
