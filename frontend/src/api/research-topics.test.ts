import { afterEach, describe, expect, it, vi } from "vitest";
import { createResearchTopic, approveResearchPlan, cancelResearch, saveResearchPlanPersistLevel } from "./research-topics";
import { researchStatus } from "@/i18n/messages/research";
afterEach(()=>vi.unstubAllGlobals());
describe("research boundaries",()=>{
 it('saves only the chosen persistence level against the exact unapproved revision',async()=>{
  const fetchMock=vi.fn().mockResolvedValue({ok:true,json:async()=>({plan_id:'new',revision:2,status:'waiting_user'})});vi.stubGlobal('fetch',fetchMock);
  await saveResearchPlanPersistLevel('topic/id','plan/id','full','persist-key');
  const call=fetchMock.mock.calls.find(row=>String(row[0]).endsWith('/plans/plan%2Fid/persist-level'));
  expect(call?.[1]).toMatchObject({method:'POST',credentials:'include',headers:{'Content-Type':'application/json','Idempotency-Key':'persist-key'},body:JSON.stringify({persist_level:'full'})});
 });
 it("preserves the caller's retry key and source identity",async()=>{
  const fetchMock=vi.fn().mockResolvedValue({ok:true,json:async()=>({id:"topic"})});vi.stubGlobal("fetch",fetchMock);
  await createResearchTopic({project_id:"project",question:"Study this result",research_kind:"improve_strategy",source_type:"backtest",source_id:"run"},"stable-key");
  expect(fetchMock.mock.calls.find(call=>String(call[0]).endsWith("/api/research/topics"))?.[1]).toMatchObject({method:"POST",headers:{"Content-Type":"application/json","Idempotency-Key":"stable-key"},body:JSON.stringify({project_id:"project",question:"Study this result",research_kind:"improve_strategy",source_type:"backtest",source_id:"run"})});
 });
 it("addresses approval and exact cancellation through topic ownership",async()=>{
  const fetchMock=vi.fn().mockResolvedValue({ok:true,json:async()=>({})});vi.stubGlobal("fetch",fetchMock);
  await approveResearchPlan("topic/id","plan/id","approval");await cancelResearch("topic/id","backtest","run","cancel");
  const calls=fetchMock.mock.calls.filter(call=>String(call[0]).includes("/topics/"));
  expect(String(calls[0][0])).toContain("topics/topic%2Fid/plans/plan%2Fid/approve");
  expect(calls[0][1].credentials).toBe("include");
  expect(JSON.parse(calls[1][1].body)).toEqual({target_type:"backtest",target_id:"run"});
 });
 it("labels durable wait and blocked states in both languages",()=>{
  expect(researchStatus("waiting_ai","zh-CN")).toBe("等待 AI");
  expect(researchStatus("blocked","en-US")).toBe("Blocked");
 });
});

describe('workspace queries',()=>{
 it('sends bounded server search, source filters and history pagination',async()=>{
  const {listResearchTopics,getResearchPlanHistory}=await import('./research-topics');
  const fetchMock=vi.fn().mockResolvedValue({ok:true,json:async()=>({})});vi.stubGlobal('fetch',fetchMock);
  await listResearchTopics({limit:20,offset:40,view:'attention',q:'10% & 中文',source_type:'backtest',source_id:'run'});
  const url=new URL(fetchMock.mock.calls[0][0],'http://localhost');expect(url.searchParams.get('q')).toBe('10% & 中文');expect(url.searchParams.get('offset')).toBe('40');expect(url.searchParams.get('view')).toBe('attention');expect(url.searchParams.get('source_id')).toBe('run');
  await getResearchPlanHistory('topic/id',1);expect(String(fetchMock.mock.calls[1][0])).toContain('topic%2Fid/plans?limit=1&offset=1');
 });
});

it('keeps verification and adoption behind authenticated idempotent browser writes', async () => {
 const {verifyResearchCandidate,adoptResearchCandidate,integrateResearchOutcome}=await import('./research-topics');
 const fetchMock=vi.fn().mockResolvedValue({ok:true,json:async()=>({})});vi.stubGlobal('fetch',fetchMock);
 await verifyResearchCandidate('topic/id','candidate/id','verify-key');
 await adoptResearchCandidate('topic/id','candidate/id',undefined,'adopt-key');
 await integrateResearchOutcome('topic/id','outcome/id',undefined,'integrate-key');
 const calls=fetchMock.mock.calls.filter(call=>String(call[0]).includes('/topics/'));
 expect(String(calls[0][0])).toContain('topic%2Fid/candidates/candidate%2Fid/verification');
 expect(calls[0][1]).toMatchObject({credentials:'include',headers:{'Idempotency-Key':'verify-key'}});
 expect(calls[1][1].body).toBe('{}');expect(calls[1][1].headers['Idempotency-Key']).toBe('adopt-key');
 expect(String(calls[2][0])).toContain('outcomes/outcome%2Fid/integrate');
});
it('retries an interrupted artifact trial only through an idempotent browser mutation',async()=>{
 const {retryArtifactTrial}=await import('./research-topics');const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({trial_id:'trial',status:'queued',next_attempt:2})});vi.stubGlobal('fetch',fetch);
 const result=await retryArtifactTrial('topic/id','trial/id','retry-attempt-2');
 const call=fetch.mock.calls.find(item=>String(item[0]).includes('/artifact-trials/'));expect(String(call?.[0])).toContain('/topics/topic%2Fid/artifact-trials/trial%2Fid/retry');
 expect(call?.[1]).toMatchObject({method:'POST',credentials:'include',headers:{'Idempotency-Key':'retry-attempt-2'}});expect(call?.[1].body).toBeUndefined();expect(result.next_attempt).toBe(2);
});

it('loads complete conclusions through bounded read pages',async()=>{
 const {getResearchConclusionText}=await import('./research-topics');
 const pages=[{conclusion:{text:'first',created_at:'2026-01-01'},next_text_offset:4000},{conclusion:{text:'second',created_at:'2026-01-01'},next_text_offset:null}];
 const fetch=vi.fn().mockImplementation(async()=>({ok:true,json:async()=>pages.shift()}));vi.stubGlobal('fetch',fetch);
 expect(await getResearchConclusionText('topic/id')).toBe('firstsecond');
 expect(String(fetch.mock.calls[1][0])).toContain('text_offset=4000');
 expect(fetch.mock.calls.every(call=>call[1].method==='GET')).toBe(true);
});
