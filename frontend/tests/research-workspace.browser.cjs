const {test}=require('node:test');const {chromium}=require('playwright');const assert=require('node:assert/strict');const {F,base,install}=require('./fixtures/research-workspace.cjs');
test('research views keep chat drafts, respect links and never redirect on status changes',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try {
 const context=await browser.newContext({viewport:{width:1440,height:1000}});
 let finished=false;
 const {page,requests,errors}=await install(context,{handle:({p,url})=>{
   if(p.endsWith('/chat/messages')){
     const messages=F.response(url);
     return {...messages,items:[{...messages.items[0],assistant_text:'Reading history. '.repeat(1200)}]};
   }
   if(p==='/api/research/topics/'+F.topicId) {
     const current=F.response(url);
     return {...current,topic:{...current.topic,status:finished?'completed':'running'},
       summary:{...current.summary,phase:finished?'completed':'experiment',guide:{...current.summary.guide,stage:finished?'conclusion':'execution',notice:finished?'concluded':'executing'}}};
   }
 }});
 const view=name=>page.getByRole('navigation',{name:'查看详情'}).getByRole('button',{name,exact:true});
 await page.goto(base+'/research/'+F.topicId);
 await view('实验').waitFor();
 assert.equal(await view('实验').getAttribute('aria-pressed'),'true');
 await view('研究对话').click();
 const composer=page.locator('[data-workspace-tab]:not([hidden]) [id$=research-chat] textarea');
 await composer.fill('Keep this unsent question');
 for(const width of [1440,1024,390]){
   await page.setViewportSize({width,height:1000});
   await view('方案').click();
   await page.getByRole('region',{name:'方案',exact:true}).waitFor();
   assert.equal(await page.getByRole('dialog').count(),0);
   assert(!await composer.isVisible());
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
   await view('研究对话').click();await composer.waitFor();
   assert.equal(await composer.inputValue(),'Keep this unsent question');
 }
 const history=page.locator('[id$=research-chat] [class*="messages_"]').first();
 await history.evaluate(el=>{el.scrollTop=120;});
 await page.waitForFunction(()=>document.querySelector('[id$=research-chat] [class*="messages_"]')?.scrollTop===120);
 await view('活动').click();await composer.waitFor({state:'hidden'});
 await view('研究对话').click();await composer.waitFor();
 assert.equal(await history.evaluate(el=>el.scrollTop),120);
 await page.goto(base+'/research/'+F.topicId);
 await view('实验').waitFor();
 finished=true;
 await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
 const go=page.getByRole('button',{name:'查看成果',exact:true});
 await go.waitFor();
 assert.equal(await view('实验').getAttribute('aria-pressed'),'true');
 await go.click();await page.waitForURL('**tab=conclusion');
 await page.goBack();await page.getByRole('region',{name:'实验',exact:true}).waitFor();
 await page.goForward();await page.getByRole('region',{name:'成果',exact:true}).waitFor();
 assert.equal(requests.filter(r=>r.method==='POST'&&r.p!=='/api/research/browser-session').length,0);assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
test('a moved topic uses the original intake scope while membership and follow-up use its current project',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});try{const context=await browser.newContext({viewport:{width:1440,height:1000}});const destination={...F.project,id:F.id(950),name:'Destination project'},draftId=F.id(951);
 const draft={id:draftId,project_id:F.project.id,current_project_id:destination.id,codex_promoted:true,source_topic_id:null,revision:1,research_kind:'diagnosis',subjects:[],initial_text:'Original discussion',proposal:null,topic_id:F.topicId,initial_turn_id:F.id(952),handoff_status:'ready',handoff_error:null,created_at:F.now,updated_at:F.now};
 const {page,requests,errors}=await install(context,{handle:({p,url})=>{
  if(p===`/api/research/topics/${F.topicId}`)return {...F.response(url),topic:{...F.topic,project_id:destination.id,current_project_id:destination.id,codex_promoted:true,status:'completed'},intake:{project_id:F.project.id,draft_id:draftId},summary:{...F.summary,guide:F.guideFor('completed')}};
  if(p==='/api/research/conversations')return {items:[{...F.response(new URL(base+p)).items[0],entry_id:`draft:${draftId}`,draft_id:draftId,intake_project_id:F.project.id,project_id:destination.id,current_project_id:destination.id,project_name:destination.name}],total:1,limit:20,offset:0};
  if(p===`/api/research/projects/${destination.id}`)return {project:destination,overview:F.projectOverview,current_summary:null,counts:{},previews:{}};
  if(p.endsWith('/drafts'))return {items:[],total:0,limit:20,offset:0};
  if(p===`/api/research/projects/${F.project.id}/drafts/${draftId}/workspace`)return {draft,conversation_id:F.topicId,conversation_kind:'topic',chat:{...F.chatState,current_turn:null}};
  if(p===`/api/research/projects/${F.project.id}/drafts/${draftId}/messages`)return {items:[{id:F.id(953),status:'completed',kind:'chat',user_text:'Original discussion',assistant_text:'The original discussion stays with this research.',usage:null}],total:1,limit:10,offset:0};
 }});
 await page.goto(`${base}/research/${F.topicId}?tab=discussion`);await page.getByText('The original discussion stays with this research.',{exact:true}).waitFor();assert(requests.some(r=>r.p===`/api/research/projects/${F.project.id}/drafts/${draftId}/workspace`));assert(!requests.some(r=>r.p.includes(`/projects/${destination.id}/drafts/${draftId}`)));const follow=page.getByRole('link',{name:'继续研究',exact:true});assert(new URL(await follow.getAttribute('href'),base).searchParams.get('project_id')===destination.id);await page.getByRole('button',{name:'研究目的与对象',exact:true}).click();await page.getByRole('button',{name:'更改所属项目',exact:true}).waitFor();await page.getByRole('link',{name:'Destination project',exact:true}).waitFor();await page.getByText('由 Codex 建题',{exact:true}).waitFor();assert.deepEqual(errors,[]);
 const prefix='quant.research.'+F.topicId;
 await page.evaluate(({prefix,run})=>{
   localStorage.setItem(prefix+'.run',run);
   localStorage.setItem(prefix+'.'+run+'.ratio','61');
 },{prefix,run:F.run.id});
 await page.goto(base+'/research/projects/'+F.project.id+'?draft_id='+draftId+'&tab=discussion');
 await page.locator('[data-workspace-tab]:not([hidden]) [data-split=true] [role=separator][aria-valuenow="61"]').waitFor();
 assert.equal(await page.evaluate(prefix=>localStorage.getItem(prefix+'.run'),prefix),F.run.id);
 assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
test('unstarted sealed holdout retries explicitly without approving a new plan',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});try{const context=await browser.newContext({viewport:{width:390,height:900}});let retried=false;
 const step={id:F.id(6),plan_id:F.plan.id,sequence:2,step_type:'holdout',executor_type:'quant',status:'blocked',experiment_id:null,error_code:'sealed_holdout',error_detail:'This date window is sealed until Quant freezes the champion',started_at:null,completed_at:null};
 const {page,requests,errors}=await install(context,{handle:({p,url,method})=>{
  if(p===`/api/research/topics/${F.topicId}/steps/${step.id}/retry`&&method==='POST'){retried=true;return{step_id:step.id,status:'ready'};}
  if(p===`/api/research/topics/${F.topicId}`)return {...F.response(url),topic:{...F.topic,status:retried?'running':'waiting_user'},steps:[{...step,status:retried?'ready':'blocked'}],summary:{...F.summary,phase:retried?'experiment':'blocked',step_id:step.id,experiment_id:null,block_reason:retried?null:step.error_detail}};
 }});
 await page.goto(`${base}/research/${F.topicId}`);await page.getByRole('navigation',{name:'查看详情'}).getByRole('button',{name:'实验',exact:true}).click();await page.getByRole('button',{name:'重新检查并启动留出',exact:true}).click();await page.getByRole('dialog',{name:'重新检查并启动留出'}).getByRole('button',{name:'在剩余预算内重试',exact:true}).click();await page.getByRole('dialog',{name:'重新检查并启动留出'}).waitFor({state:'hidden'});
 assert.equal(requests.filter(r=>r.method==='POST'&&r.p.endsWith(`/steps/${step.id}/retry`)).length,1);assert(!requests.some(r=>r.method==='POST'&&r.p.includes('/approve')));assert(retried);assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});

test('continuing an independent topic starts a fresh discussion, movable without losing the original route',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:1440,height:1000}});
  const owner=F.id(970),nextOwner=F.id(971),draftId=F.id(972);
  const prefix=`/api/research/projects/${nextOwner}/drafts/${draftId}`;
  const draft={id:draftId,project_id:nextOwner,current_project_id:null,codex_promoted:false,source_topic_id:F.topicId,
   revision:1,research_kind:null,subjects:[],initial_text:'Follow up independently',proposal:null,topic_id:null,
   initial_turn_id:null,handoff_status:'intake',handoff_error:null,created_at:F.now,updated_at:F.now};
  const {page,requests,errors}=await install(context,{handle:({url,p,input})=>{
   if(p===`/api/research/topics/${F.topicId}`)return {...F.response(url),
    topic:{...F.topic,project_id:owner,current_project_id:null,status:'completed'},summary:{...F.summary,guide:F.guideFor('completed')}};
   if(p==='/api/research/projects/start')return {project_id:nextOwner,draft_id:draftId,turn_id:F.id(973)};
   if(p===prefix+'/project'){draft.current_project_id=input.project_id;return draft;}
   if(p===prefix+'/workspace')return {draft,conversation_id:nextOwner,conversation_kind:'project',chat:{...F.chatState,current_turn:null}};
   if(p===prefix+'/messages')return {items:[{id:F.id(973),status:'completed',kind:'chat',user_text:draft.initial_text,assistant_text:'Original follow-up answer',usage:null}],total:1,limit:10,offset:0};
   if(p==='/api/research/conversations'){
    const original={...F.response(new URL(base+p)).items[0],project_id:owner,current_project_id:null,project_name:null};
    const next={...original,entry_id:`draft:${draftId}`,draft_id:draftId,kind:'draft',topic_id:null,title:draft.initial_text,
      project_id:draft.current_project_id||nextOwner,current_project_id:draft.current_project_id,intake_project_id:nextOwner,
      project_name:draft.current_project_id?F.project.name:null};
    const ids=url.searchParams.getAll('entry_ids'),project=url.searchParams.get('project_id');
    const items=[original,next].filter(item=>(!project||project===item.current_project_id)&&(!ids.length||ids.includes(item.entry_id)));
    return {items,total:items.length,offset:0,limit:20};
   }
  }});
  const active=()=>page.locator('[data-workspace-tab]:not([hidden])');
  await page.goto(`${base}/research/${F.topicId}`);
  const follow=active().getByRole('link',{name:'继续研究',exact:true});
  const target=new URL(await follow.getAttribute('href'),base);
  assert.deepEqual(Object.fromEntries(target.searchParams),{sourceTopicId:F.topicId});
  await follow.click();
  await active().locator('[id$=research-question]').fill(draft.initial_text);
  await active().getByRole('button',{name:'发送并开始讨论',exact:true}).click();
  await active().getByText('Original follow-up answer',{exact:true}).waitFor();
  const start=requests.find(r=>r.p==='/api/research/projects/start');
  assert.equal(start.input.project_id,undefined);assert.equal(start.input.source_topic_id,F.topicId);
  const url=page.url();assert(url.endsWith(`/research/projects/${nextOwner}?draft_id=${draftId}`));
  const composer=active().locator('[id$=research-discussion-body] textarea');
  await composer.fill('Retain this message during the move');
  await active().getByRole('button',{name:'移入项目',exact:true}).click();
  const dialog=page.getByRole('dialog');
  await dialog.getByRole('combobox',{name:'所属项目',exact:true}).click();
  await page.getByRole('option',{name:F.project.name,exact:true}).click();
  await dialog.getByRole('button',{name:'保存归属',exact:true}).click();
  await active().locator('main').getByRole('link',{name:F.project.name,exact:true}).waitFor();
  const move=requests.find(r=>r.p===prefix+'/project');
  assert.equal(move.method,'PATCH');
  assert.deepEqual(move.input,{previous_project_id:nextOwner,project_id:F.project.id});
  assert.equal(page.url(),url);
  assert.equal(await composer.inputValue(),'Retain this message during the move');
  assert(!requests.some(r=>r.p===`/api/research/projects/${owner}`||r.p===`/api/research/projects/${nextOwner}`));
  assert.equal(await page.getByRole('tablist',{name:'工作台标签'}).getByRole('tab').count(),2);
  assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});

test('recent conversations are local, stable on reload and exclude reopened archived projects',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  const key='quant-trading-system.recent-conversations';
  const other=F.id(991),first=`topic:${F.topicId}`,second=`topic:${other}`;
  let archived=false;
  const context=await browser.newContext({viewport:{width:1440,height:1000}});
  const {page,errors}=await install(context,{locale:'en-US',handle:({p,url})=>{
   if(p===`/api/research/projects/${F.project.id}`&&archived)
    return {...F.response(url),project:{...F.project,archived_at:F.now}};
   if(p==='/api/research/projects'&&archived)
    return url.searchParams.get('archived')==='true'?{items:[{...F.project,archived_at:F.now}],total:1,offset:0,limit:10}:{items:[],total:0,offset:0,limit:10};
   if(p==='/api/research/conversations'){
    const item=F.response(new URL(base+p)).items[0],ids=url.searchParams.getAll('entry_ids');
    const items=[{...item,archived},{...item,entry_id:second,topic_id:other,title:'Read in another tab',current_project_id:null,project_name:null}]
     .filter(hit=>(!ids.length||ids.includes(hit.entry_id))&&(!hit.archived||url.searchParams.get('include_archived')==='true'));
    return {items,total:items.length,offset:0,limit:20};
   }
  }});
  await page.goto(`${base}/research/${F.topicId}`);
  const recent=page.locator('[data-workspace-tab]:not([hidden]) [data-recent-conversations]');
  await recent.locator(`[data-research-entry="${first}"]`).waitFor();
  await page.evaluate(({key,ids})=>localStorage.setItem(key,JSON.stringify(ids)),{key,ids:[second,first]});
  await page.reload();
  await recent.locator(`[data-research-entry="${second}"]`).waitFor();
  assert.deepEqual(await recent.locator('[data-research-entry]').evaluateAll(rows=>rows.map(row=>row.dataset.researchEntry)),[second,first]);
  archived=true;
  await page.goto(`${base}/research/new`);
  await page.goto(`${base}/research/${F.topicId}`);
  await page.getByRole('link',{name:F.project.name,exact:true}).first().waitFor();
  await recent.locator(`[data-research-entry="${second}"]`).waitFor();
  assert.equal(await recent.locator(`[data-research-entry="${first}"]`).count(),0);
  assert.deepEqual(await page.evaluate(key=>JSON.parse(localStorage.getItem(key)),key),[second,first]);
  const clean=await browser.newContext({viewport:{width:1440,height:1000}});
  const {page:empty}=await install(clean,{locale:'en-US'});
  await empty.goto(`${base}/research/new`);
  await empty.getByText('Conversations you open will appear here.',{exact:true}).waitFor();
  assert.equal(await empty.evaluate(key=>localStorage.getItem(key),key),null);
  assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
