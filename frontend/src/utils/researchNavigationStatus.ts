import type {ResearchGuide} from '@/types/research-topics';
import type {Locale} from '@/i18n';
const labels:Record<ResearchGuide['notice'],[string,string]>={
 needs_input:['待补充','Needs input'],cancelled:['已取消','Cancelled'],concluded:['已结束','Concluded'],pending_integration:['待集成','Pending integration'],adopted:['已采纳','Adopted'],verifying:['验证中','Verifying'],ready_to_adopt:['待采纳','Ready to adopt'],verification_failed:['验证失败','Verification failed'],review_candidates:['待审阅','Needs review'],awaiting_approval:['待批准','Awaiting approval'],executing:['运行中','Running'],uncertain:['需核实','Needs reconciliation'],failed:['失败需处理','Failed · Needs attention'],analyzing:['分析中','Analyzing'],engineering_required:['待研发','Engineering required'],revision:['待修改','Needs revision'],paused:['已暂停','Paused'],needs_configuration:['待配置','Needs configuration'],ai_working:['回复中','Replying'],service_offline:['服务不可用','Service unavailable'],
};
export function navigationStatus(notice:ResearchGuide['notice'],locale:Locale){return labels[notice][locale==='zh-CN'?0:1];}

export type ResearchNotice = ResearchGuide['notice'];
export function navigationTone(notice:ResearchNotice):'success'|'accent'|'warning' {
 if(notice==='concluded'||notice==='adopted')return 'success';
 if(['ai_working','executing','analyzing','verifying'].includes(notice))return 'accent';
 return 'warning';
}
export function draftNavigationNotice(status:string):ResearchNotice|undefined {
 if(status==='loading')return undefined;
 if(['queued','dispatching','running'].includes(status))return 'ai_working';
 if(status==='offline'||status==='unavailable')return 'service_offline';
 if(status==='uncertain')return 'uncertain';
 if(status==='failed'||status==='interrupted')return 'failed';
 return 'needs_input';
}
