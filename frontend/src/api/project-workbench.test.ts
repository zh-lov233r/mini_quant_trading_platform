import {afterEach,it,expect,vi} from 'vitest';
import {researchBrowser} from './research-browser';
import {linkProjectStrategy,updateProjectStrategy,unlinkProjectStrategy,getProjectPaper} from './project-workbench';
import {setPortfolioProject,createStrategyPortfolio} from './paper-accounts';
import {createStrategy} from './strategies';
vi.mock('./research-browser',()=>({researchBrowser:vi.fn().mockResolvedValue({})}));
afterEach(()=>{vi.clearAllMocks();vi.unstubAllGlobals();});

it('keeps exact version identity, purpose and CAS revision in project mutations',async()=>{
 await linkProjectStrategy('project/id','version-id','baseline','note');
 await updateProjectStrategy('project/id','version-id',{purpose:'optimize',note:'new',revision:4});
 await unlinkProjectStrategy('project/id','version-id',4);
 const calls=vi.mocked(researchBrowser).mock.calls;
 expect(calls[0][0]).toContain('project%2Fid/strategies');
 expect(JSON.parse(String(calls[0][1]?.body))).toEqual({strategy_id:'version-id',purpose:'baseline',note:'note'});
 expect(JSON.parse(String(calls[1][1]?.body))).toEqual({purpose:'optimize',note:'new',revision:4});
 expect(calls[2][0]).toContain('/version-id?revision=4');
 expect(calls[2][1]?.method).toBe('DELETE');
});
it('changes whole-portfolio ownership with browser CSRF and previous-owner CAS',async()=>{
 await setPortfolioProject('portfolio/id',null,'project-id','owner-key');
 const call=vi.mocked(researchBrowser).mock.calls[0];
 expect(call[0]).toContain('portfolio%2Fid/project');
 expect(call[1]?.headers).toEqual({'Idempotency-Key':'owner-key'});
 expect(JSON.parse(String(call[1]?.body))).toEqual({previous_project_id:null,project_id:'project-id'});
});
it('creates a project-linked strategy through the browser boundary and Paper as a draft request',async()=>{
 await createStrategy({name:'New',strategy_type:'trend',params:{},project_id:'project-id'},'stable-key');
 expect(vi.mocked(researchBrowser).mock.calls[0][1]).toMatchObject({headers:{'Idempotency-Key':'stable-key'}});
 const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({})});vi.stubGlobal('fetch',fetch);
 await createStrategyPortfolio({paper_account_id:'account',name:'Draft',strategy_ids:['version-id'],project_id:'project-id'},'draft-key');
 const call=vi.mocked(researchBrowser).mock.calls[1];
 const payload=JSON.parse(String(call[1]?.body));
 expect(call[1]?.headers).toEqual({'Content-Type':'application/json','Idempotency-Key':'draft-key'});
 expect(payload).toEqual({paper_account_id:'account',name:'Draft',strategy_ids:['version-id'],project_id:'project-id'});
 expect(payload.status).toBeUndefined();
 await createStrategyPortfolio({paper_account_id:'account',name:'Global draft',strategy_ids:[]},'global-key');
 expect(fetch.mock.calls[0][1].headers).toEqual({'Content-Type':'application/json','Idempotency-Key':'global-key'});
 await getProjectPaper('project-id',20);
 expect(fetch.mock.calls[1][0]).toContain('/paper?limit=20&offset=20');
});
