import {afterEach,expect,it,vi} from 'vitest';
import {uploadContextFile,readContextFile,previewContextImage,updateResearchDocument,updateResearchContext} from './research-context';
import {sendResearchDraftMessage} from './research-task-drafts';
afterEach(()=>vi.unstubAllGlobals());
it('uploads multipart without replacing the browser boundary and sends authenticated scoped reads',async()=>{
 const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({csrf_token:'csrf'}),blob:async()=>new Blob(['image'])});vi.stubGlobal('fetch',fetch);
 await uploadContextFile(new File(['x'],'研究.csv',{type:'text/csv'}),'upload-key');
 const upload=fetch.mock.calls.find(call=>String(call[0]).endsWith('/context-files'))!;
 expect(upload[1].body).toBeInstanceOf(FormData);expect(upload[1].headers['Content-Type']).toBeUndefined();expect(upload[1].credentials).toBe('include');expect(upload[1].headers['Idempotency-Key']).toBe('upload-key');
 const scope={kind:'draft' as const,id:'draft/id'};
 await readContextFile('file/id',{page:3,offset:20,sheet:'收益'},scope);await previewContextImage('file/id',3,scope);
 const reads=fetch.mock.calls.filter(call=>String(call[0]).includes('file%2Fid'));
 expect(String(reads[0][0])).toContain('scope_kind=draft&scope_id=draft%2Fid');expect(String(reads[1][0])).toContain('/pages/3?scope_kind=draft&scope_id=draft%2Fid');expect(reads[1][1].credentials).toBe('include');
});
it('preserves exact context and revision for sends and uses compare-and-save document edits',async()=>{
 const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({})});vi.stubGlobal('fetch',fetch);
 const references=[{kind:'document' as const,id:'doc',revision:2},{kind:'file' as const,id:'pdf',pages:[2,5]}];
 await sendResearchDraftMessage({projectId:'project',draftId:'draft'},'Use this','config','message-key',references,7);
 await updateResearchContext({kind:'draft',id:'draft'},7,references,'context-key');
 await updateResearchDocument({kind:'draft',id:'draft'},'doc',{base_revision:2,title:'Updated',content:'# Evidence',sources:references},'save-key');
 const writes=fetch.mock.calls.filter(call=>call[1]?.body).map(call=>({url:call[0],...call[1],body:JSON.parse(call[1].body)}));
 expect(writes.find(call=>String(call.url).endsWith('/messages'))?.body).toMatchObject({context_references:references,context_revision:7});
 expect(writes.find(call=>String(call.url).endsWith('/documents/doc'))).toMatchObject({method:'PUT',body:{base_revision:2,title:'Updated'},headers:{'Idempotency-Key':'save-key'}});
});
