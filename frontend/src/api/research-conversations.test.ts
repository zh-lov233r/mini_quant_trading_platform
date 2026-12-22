import {afterEach,expect,it,vi} from 'vitest';
import {listConversations} from './research-projects';
import {assignResearchDraft} from './research-task-drafts';
import {readApiError} from './client';

afterEach(()=>vi.unstubAllGlobals());

it.each(['research_schema_missing','project_center_schema_missing','codex_schema_missing','research_context_schema_missing'])('preserves %s from structured research errors',async code=>{
  const response=new Response(JSON.stringify({detail:{error_code:code,message:'Review upgrades',retryable:false}}),{status:503});
  const error=await readApiError(response,'/api/research/conversations');
  expect(error.code).toBe(code);
  expect(error.message).toMatch(/预检|Preflight/);
});

it('uses the browser session for body search and sends only repeated IDs for recent rows',async()=>{
  const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({csrf_token:'csrf'})});
  vi.stubGlobal('fetch',fetch);
  await listConversations({q:'研究 & text',include_archived:true,independent_only:true,offset:20,limit:20});
  await listConversations({entry_ids:['draft:a','topic:b']});
  const calls=fetch.mock.calls.filter(([url])=>String(url).includes('/conversations?'));
  const url=new URL(calls[0][0]);
  expect(url.pathname).toBe('/api/research/conversations');
  expect(Object.fromEntries(url.searchParams)).toEqual({
    q:'研究 & text',include_archived:'true',independent_only:'true',offset:'20',limit:'20'
  });
  expect(calls[0][1]).toMatchObject({credentials:'include',headers:{'X-Research-CSRF':'csrf'}});
  expect([...new URL(calls[1][0]).searchParams]).toEqual([['entry_ids','draft:a'],['entry_ids','topic:b']]);
});

it('routes the move through the original intake while comparing current membership',async()=>{
  const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({})});
  vi.stubGlobal('fetch',fetch);
  await assignResearchDraft({projectId:'intake',draftId:'draft'},'target','current','move-key');
  const [url,init]=fetch.mock.calls.at(-1)!;
  expect(new URL(url).pathname).toBe('/api/research/projects/intake/drafts/draft/project');
  expect(init).toMatchObject({method:'PATCH',headers:{'Idempotency-Key':'move-key'}});
  expect(JSON.parse(init.body)).toEqual({project_id:'target',previous_project_id:'current'});
});
