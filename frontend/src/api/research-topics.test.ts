import { afterEach, describe, expect, it, vi } from "vitest";
import { createResearchTopic, approveResearchPlan, cancelResearch } from "./research-topics";
import { researchStatus } from "@/i18n/messages/research";
afterEach(()=>vi.unstubAllGlobals());
describe("research boundaries",()=>{
 it("preserves the caller's retry key and source identity",async()=>{
  const fetchMock=vi.fn().mockResolvedValue({ok:true,json:async()=>({id:"topic"})});vi.stubGlobal("fetch",fetchMock);
  await createResearchTopic({question:"Study this result",source_type:"backtest",source_id:"run"},"stable-key");
  expect(fetchMock.mock.calls.find(call=>String(call[0]).endsWith("/api/research/topics"))?.[1]).toMatchObject({method:"POST",headers:{"Content-Type":"application/json","Idempotency-Key":"stable-key"},body:JSON.stringify({question:"Study this result",source_type:"backtest",source_id:"run"})});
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
  await getResearchPlanHistory('topic/id',10);expect(String(fetchMock.mock.calls[1][0])).toContain('topic%2Fid/plans?limit=10&offset=10');
 });
});
