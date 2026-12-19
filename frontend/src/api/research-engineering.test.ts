import {afterEach,expect,it,vi} from 'vitest';
import {approveEngineeringRun,controlEngineeringRun} from './research-engineering';
afterEach(()=>vi.unstubAllGlobals());
it('uses separate explicit approval and preserves retry and cancellation ownership',async()=>{
 const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({})});vi.stubGlobal('fetch',fetch);
 await approveEngineeringRun('topic/id','run/id','approval-key');await controlEngineeringRun('topic/id','run/id','cancel','cancel-key');
 const calls=fetch.mock.calls.filter(call=>String(call[0]).includes('/engineering/'));
 expect(String(calls[0][0])).toContain('topics/topic%2Fid/engineering/run%2Fid/approve');
 expect(calls[0][1]).toMatchObject({credentials:'include',headers:{'Idempotency-Key':'approval-key'}});
 expect(JSON.parse(calls[1][1].body)).toEqual({action:'cancel'});
});
it('preserves an explicitly unlimited chat call timeout',async()=>{
 const {configureCodex}=await import('./codex');
 const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({})});vi.stubGlobal('fetch',fetch);
 await configureCodex('topic',{model:'chosen-model',effort:'high',max_auto_turns:5,max_auto_tokens:100000,timeout_seconds:null},'configuration-key');
 const call=fetch.mock.calls.find(item=>String(item[0]).endsWith('/chat/configuration'));
 expect(JSON.parse(call?.[1].body).timeout_seconds).toBeNull();
 expect(JSON.parse(call?.[1].body).max_auto_tokens).toBe(100000);
});
it('authenticates engineering and artifact reads through the browser session',async()=>{
 const {listEngineeringRuns,getRuntimeArtifact}=await import('./research-engineering');
 const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({id:'artifact',status:'ready',expires_at:null})});vi.stubGlobal('fetch',fetch);
 await listEngineeringRuns('topic');const artifact=await getRuntimeArtifact('artifact');
 expect(artifact.expires_at).toBeNull();expect(artifact.status).toBe('ready');
 const reads=fetch.mock.calls.filter(call=>String(call[0]).endsWith('/engineering')||String(call[0]).endsWith('/runtime-artifacts/artifact'));
 expect(reads).toHaveLength(2);for(const call of reads)expect(call[1].credentials).toBe('include');
});
