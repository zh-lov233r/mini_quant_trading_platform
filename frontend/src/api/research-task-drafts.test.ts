import {afterEach,expect,it,vi} from 'vitest';
import {startResearchDiscussion,getResearchDraftMessages,sendResearchDraftMessage,controlResearchDraft} from './research-task-drafts';
afterEach(()=>vi.unstubAllGlobals());
it('starts one discussion with exact typed objects and stable request identity',async()=>{
 const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({})});vi.stubGlobal('fetch',fetch);
 const configuration={model:'chosen-model',effort:'high',max_auto_turns:5,timeout_seconds:null};
 await startResearchDiscussion({project_id:'project',source_topic_id:'prior-topic',subjects:[{kind:'backtest',id:'run'},{kind:'strategy_type',strategy_type:'sma_cross'}],text:'Compare the evidence',configuration},'start-key');
 const request=fetch.mock.calls.find(call=>String(call[0]).includes('/projects/start'))!;
 expect(request[1]).toMatchObject({method:'POST',credentials:'include',headers:{'Idempotency-Key':'start-key'}});
 expect(JSON.parse(request[1].body)).toEqual({project_id:'project',source_topic_id:'prior-topic',subjects:[{kind:'backtest',id:'run'},{kind:'strategy_type',strategy_type:'sma_cross'}],text:'Compare the evidence',configuration});
});
it('uses the same draft endpoint before and after automatic topic handoff and retries an exact turn',async()=>{
 const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({})});vi.stubGlobal('fetch',fetch);
 const scope={projectId:'project/id',draftId:'draft/id'};
 await getResearchDraftMessages(scope,10);
 await sendResearchDraftMessage(scope,'Clarify constraints','config','message-key');
 await controlResearchDraft(scope,'retry','config','failed-turn','retry-key');
 const calls=fetch.mock.calls.filter(call=>String(call[0]).includes('/drafts/'));
 expect(String(calls[0][0])).toContain('/project%2Fid/drafts/draft%2Fid/messages?limit=10&offset=10');
 expect(JSON.parse(calls[1][1].body)).toEqual({text:'Clarify constraints',config_id:'config'});
 expect(JSON.parse(calls[2][1].body)).toEqual({action:'retry',config_id:'config',turn_id:'failed-turn'});
 expect(calls[2][1].headers['Idempotency-Key']).toBe('retry-key');
});
