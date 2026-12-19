const {test}=require('node:test');const {chromium}=require('playwright');const assert=require('node:assert/strict');const {F,base,install}=require('./fixtures/research-workspace.cjs');
test('on-demand details keep conversation mounted and trap focus on narrow screens',async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});try{const context=await browser.newContext({viewport:{width:1440,height:1000}});const {page,requests,errors}=await install(context);
 await page.goto(`${base}/research/${F.topicId}`);await page.getByText('示例分析 / Sample analysis',{exact:true}).waitFor();const composer=page.locator('[data-workspace-tab]:not([hidden]) [id$=research-chat] textarea');await composer.fill('Keep this unsent question');
 await page.getByRole('button',{name:'活动',exact:true}).click();await page.getByRole('button',{name:'关闭详情',exact:true}).click();assert.equal(await composer.inputValue(),'Keep this unsent question');
 for(const width of [1024,390]){await page.setViewportSize({width,height:1000});await page.getByRole('button',{name:'方案',exact:true}).first().click();const dialog=page.getByRole('dialog');await dialog.waitFor();await dialog.getByRole('button',{name:'关闭详情',exact:true}).focus();for(let i=0;i<8;i++){await page.keyboard.press('Tab');assert(await page.evaluate(()=>!!document.activeElement?.closest('[role=dialog]')));}await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});assert.equal(await composer.inputValue(),'Keep this unsent question');assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));}
 assert.equal(requests.filter(r=>r.method==='POST'&&r.p!=='/api/research/browser-session').length,0);assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
test('a moved topic uses the original intake scope while membership and follow-up use its current project',async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});try{const context=await browser.newContext({viewport:{width:1440,height:1000}});const destination={...F.project,id:F.id(950),name:'Destination project'},draftId=F.id(951);
 const draft={id:draftId,project_id:F.project.id,source_topic_id:null,revision:1,research_kind:'diagnosis',subjects:[],initial_text:'Original discussion',proposal:null,topic_id:F.topicId,initial_turn_id:F.id(952),handoff_status:'ready',handoff_error:null,created_at:F.now,updated_at:F.now};
 const {page,requests,errors}=await install(context,{handle:({p,url})=>{
  if(p===`/api/research/topics/${F.topicId}`)return {...F.response(url),topic:{...F.topic,project_id:destination.id,status:'completed'},intake:{project_id:F.project.id,draft_id:draftId},summary:{...F.summary,guide:F.guideFor('completed')}};
  if(p===`/api/research/projects/${destination.id}/research`)return {items:[{...F.response(new URL(base+`/api/research/projects/${F.project.id}/research`)).items[0],project_id:destination.id}],total:1,limit:20,offset:0};
  if(p===`/api/research/projects/${destination.id}`)return {project:destination,overview:F.projectOverview,current_summary:null,counts:{},previews:{}};
  if(p.endsWith('/drafts'))return {items:[],total:0,limit:20,offset:0};
  if(p===`/api/research/projects/${F.project.id}/drafts/${draftId}/workspace`)return {draft,conversation_id:F.topicId,conversation_kind:'topic',chat:{...F.chatState,current_turn:null}};
  if(p===`/api/research/projects/${F.project.id}/drafts/${draftId}/messages`)return {items:[{id:F.id(953),status:'completed',kind:'chat',user_text:'Original discussion',assistant_text:'The original discussion stays with this research.',usage:null}],total:1,limit:10,offset:0};
 }});
 await page.goto(`${base}/research/${F.topicId}`);await page.getByText('The original discussion stays with this research.',{exact:true}).waitFor();assert(requests.some(r=>r.p===`/api/research/projects/${F.project.id}/drafts/${draftId}/workspace`));assert(!requests.some(r=>r.p.includes(`/projects/${destination.id}/drafts/${draftId}`)));const follow=page.getByRole('link',{name:'继续研究',exact:true});assert(new URL(await follow.getAttribute('href'),base).searchParams.get('projectId')===destination.id);await page.getByRole('button',{name:'研究目的与对象',exact:true}).click();await page.getByText('项目归属',{exact:true}).first().click();await page.getByRole('link',{name:'Destination project →',exact:true}).waitFor();assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
test('unstarted sealed holdout retries explicitly without approving a new plan',async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});try{const context=await browser.newContext({viewport:{width:390,height:900}});let retried=false;
 const step={id:F.id(6),plan_id:F.plan.id,sequence:2,step_type:'holdout',executor_type:'quant',status:'blocked',experiment_id:null,error_code:'sealed_holdout',error_detail:'This date window is sealed until Quant freezes the champion',started_at:null,completed_at:null};
 const {page,requests,errors}=await install(context,{handle:({p,url,method})=>{
  if(p===`/api/research/topics/${F.topicId}/steps/${step.id}/retry`&&method==='POST'){retried=true;return{step_id:step.id,status:'ready'};}
  if(p===`/api/research/topics/${F.topicId}`)return {...F.response(url),topic:{...F.topic,status:retried?'running':'waiting_user'},steps:[{...step,status:retried?'ready':'blocked'}],summary:{...F.summary,phase:retried?'experiment':'blocked',step_id:step.id,experiment_id:null,block_reason:retried?null:step.error_detail}};
 }});
 await page.goto(`${base}/research/${F.topicId}`);await page.getByRole('navigation',{name:'查看详情'}).getByRole('button',{name:'实验',exact:true}).click();await page.getByRole('button',{name:'重新检查并启动留出',exact:true}).click();await page.getByRole('dialog',{name:'重新检查并启动留出'}).getByRole('button',{name:'在剩余预算内重试',exact:true}).click();await page.getByRole('dialog',{name:'重新检查并启动留出'}).waitFor({state:'hidden'});
 assert.equal(requests.filter(r=>r.method==='POST'&&r.p.endsWith(`/steps/${step.id}/retry`)).length,1);assert(!requests.some(r=>r.method==='POST'&&r.p.includes('/approve')));assert(retried);assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
