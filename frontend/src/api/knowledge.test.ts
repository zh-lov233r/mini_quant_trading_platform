import {afterEach,it,expect,vi} from 'vitest';
import {researchBrowser} from './research-browser';
import {listKnowledge,reviewKnowledge,extractKnowledgeDocument,scanKnowledgeHistory} from './knowledge';
import type {KnowledgeDetail} from '@/types/knowledge';
vi.mock('./research-browser',()=>({browserSession:vi.fn(),researchBrowser:vi.fn().mockResolvedValue({})}));
afterEach(()=>vi.clearAllMocks());

it('reads scoped knowledge through browser auth and reviews exactly the displayed revision fingerprint',async()=>{
 await listKnowledge({q:'SR & Trend',sourceProjectId:'project',status:'pending_review',offset:20});
 const query=new URL('http://local'+vi.mocked(researchBrowser).mock.calls[0][0]).searchParams;
 expect(Object.fromEntries(query)).toEqual({limit:'20',offset:'20',q:'SR & Trend',status:'pending_review',source_project_id:'project'});
 const item={id:'item/id',revision:3,source_fingerprint:'f'.repeat(64)} as KnowledgeDetail;
 await reviewKnowledge(item,'approve','checked');
 const call=vi.mocked(researchBrowser).mock.calls[1];
 expect(call[0]).toContain('/item%2Fid/revisions/3/review');
 expect(JSON.parse(String(call[1]?.body))).toEqual({decision:'approve',reason:'checked',expected_source_fingerprint:'f'.repeat(64)});
});
it('keeps explicit pages and exact historical batch with stable retry keys',async()=>{
 await extractKnowledgeDocument('asset','Selected pages',[2,5],'doc-key');
 await scanKnowledgeHistory(['topic-b','topic-a'],'project','scan-key');
 const calls=vi.mocked(researchBrowser).mock.calls;
 expect(JSON.parse(String(calls[0][1]?.body))).toEqual({asset_id:'asset',title:'Selected pages',selected_pages:[2,5]});
 expect(calls[0][1]?.headers).toEqual({'Idempotency-Key':'doc-key'});
 expect(JSON.parse(String(calls[1][1]?.body))).toEqual({topic_ids:['topic-b','topic-a'],project_id:'project',limit:2});
 expect(calls[1][1]?.headers).toEqual({'Idempotency-Key':'scan-key'});
});
