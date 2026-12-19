import {expect,it} from 'vitest';
import {navigationStatus,navigationTone,draftNavigationNotice} from './researchNavigationStatus';
it('distinguishes actionable states within the same research stage',()=>{
 expect(navigationStatus('awaiting_approval','zh-CN')).toBe('待批准');
 expect(navigationStatus('executing','zh-CN')).toBe('运行中');
 expect(navigationStatus('failed','en-US')).toBe('Failed · Needs attention');
 expect(navigationStatus('verifying','en-US')).toBe('Verifying');
});

it('maps every research notice without mistaking verification or cancellation for completion',()=>{
 for(const notice of ['concluded','adopted'] as const)expect(navigationTone(notice)).toBe('success');
 for(const notice of ['ai_working','executing','analyzing','verifying'] as const)expect(navigationTone(notice)).toBe('accent');
 for(const notice of ['needs_input','cancelled','pending_integration','ready_to_adopt','verification_failed','review_candidates','awaiting_approval','uncertain','failed','engineering_required','revision','paused','needs_configuration','service_offline'] as const)expect(navigationTone(notice)).toBe('warning');
});
it('a completed discussion turn still waits for user input rather than completing the research',()=>{
 expect(draftNavigationNotice('completed')).toBe('needs_input');
 expect(draftNavigationNotice('loading')).toBeUndefined();
 for(const status of ['queued','dispatching','running'])expect(draftNavigationNotice(status)).toBe('ai_working');
 expect(draftNavigationNotice('offline')).toBe('service_offline');
 expect(draftNavigationNotice('uncertain')).toBe('uncertain');
 expect(draftNavigationNotice('interrupted')).toBe('failed');
});
