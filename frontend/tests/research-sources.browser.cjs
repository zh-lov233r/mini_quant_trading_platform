/* Source entry and related-topic pagination; every request is intercepted. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const F=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000';
test('a source-plan link opens the requested historical revision in its topic', async () => {
 const {install} = require('./fixtures/research-workspace.cjs');
 const browser = await chromium.launch({channel:'chrome', headless:true});
 try {
  for (const locale of ['zh-CN', 'en-US']) {
   const context = await browser.newContext({viewport:{width:1440, height:1000}});
   const linked = {...F.plan, id:F.id(723), revision:3};
   const {page, errors, requests} = await install(context, {locale, handle:({url, p}) => {
    if (!p.endsWith('/plans') || !url.searchParams.has('plan_id')) return;
    const items = url.searchParams.get('plan_id') === linked.id ? [linked] : [];
    return {items, total:items.length, limit:1, offset:0, previous_approved:null};
   }});
   const href = base + '/research/' + F.topicId + '?tab=plan&plan_id=';
   await page.goto(href + linked.id);
   await page.getByRole('heading', {name:(locale === 'zh-CN' ? '来源方案' : 'Source plan') + ' · v3', exact:true}).waitFor();
   await page.goto(href + F.id(724));
   await page.getByRole('alert').filter({hasText:locale === 'zh-CN' ? '找不到指定的方案' : 'could not be found in this topic'}).waitFor();
   assert(requests.some(call => call.p.endsWith('/plans') && call.url.searchParams.get('plan_id') === linked.id));
   assert.deepEqual(errors, []);
   await context.close();
  }
 } finally { await browser.close(); }
});

test('strategy and backtest research support both ownership choices and paginate within the source',async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try{
  for(const source of ['strategy','backtest']){
   const context=await browser.newContext({viewport:{width:1440,height:1000}});
   await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','zh-CN'));
   const sourceId=source==='strategy'?F.strategyId:F.run.id,requests=[],errors=[];
   await context.route('**/api/**',async route=>{
    const r=route.request(),u=new URL(r.url()),p=u.pathname,method=r.method();
    const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,OPTIONS','content-type':'application/json'};
    if(method==='OPTIONS')return route.fulfill({status:204,headers});
    requests.push({path:p,method,query:Object.fromEntries(u.searchParams),input:r.postData()?JSON.parse(r.postData()):null});
    let body;
    if(p==='/api/research/projects/start')body={project_id:F.project.id,draft_id:F.id(700),turn_id:F.id(701)};
    else if(p.endsWith('/drafts/'+F.id(700)+'/workspace'))body={draft:{id:F.id(700),project_id:F.project.id,current_project_id:source==='strategy'?F.project.id:null,codex_promoted:false,revision:1,research_kind:null,subjects:[{kind:source,id:sourceId,name:F.strategy.name,version:1}],initial_text:'验证来源版本的研究归属',proposal:null,topic_id:null,initial_turn_id:null,handoff_status:'intake',handoff_error:null,source_topic_id:null,created_at:F.now,updated_at:F.now},conversation_id:F.project.id,conversation_kind:'project',chat:{...F.chatState,current_turn:null}};
    else if(p.includes('/drafts/')&&p.endsWith('/messages'))body={items:[],total:0,offset:0,limit:10};
    else if(p.endsWith('/events'))return route.fulfill({status:200,headers:{...headers,'content-type':'text/event-stream'},body:':fixture\n\n'});
    else if(p==='/api/research/topics'&&method==='POST')body={...F.topic,...requests.at(-1).input};
    else if(p==='/api/research/topics'){
     const offset=Number(u.searchParams.get('offset')||0);
     body={items:Array.from({length:Math.min(5,6-offset)},(_,i)=>({...F.topic,id:F.id(600+offset+i),question:`来源课题 ${offset+i+1}`,summary:F.summary})),total:6,limit:5,offset,owner_topic:null};
    }else if(p.endsWith('/versions'))body=[F.strategy];
    else if(p.endsWith('/engineering'))body={items:[],preparation:{base_commit:'a'.repeat(40),allowed_paths:[],supported_features:[],candidate_test_path:'backend/tests/test_engineering_candidate.py'}};
    else if(p.endsWith('/outcomes'))body=[];
    else body=F.response(u);
    await route.fulfill({status:method==='POST'&&p==='/api/research/topics'?201:200,headers,body:JSON.stringify(body)});
   });
   const page=await context.newPage();page.setDefaultTimeout(15000);page.on('pageerror',error=>errors.push(error.message));
   await page.goto(`${base}/${source==='strategy'?'strategies':'backtests'}/${sourceId}`);
   const related=page.locator('details').filter({has:page.locator('summary').filter({hasText:'从此来源发起的研究'})});
   await related.locator('summary').click();await related.getByText('来源课题 1',{exact:true}).waitFor();
   await related.getByRole('button',{name:'下一页',exact:true}).click();await related.getByText('来源课题 6',{exact:true}).waitFor();
   assert(await related.getByRole('button',{name:'下一页',exact:true}).isDisabled());
   assert.equal(await related.locator('a[href^="/research?"]').count(),0);
   assert(requests.some(r=>r.path==='/api/research/topics'&&r.query.offset==='5'&&r.query.source_type===source&&r.query.source_id===sourceId));
   await page.getByRole('button',{name:'添加到研究',exact:true}).click();
   const dialog=page.getByRole('dialog'),independent=dialog.getByRole('checkbox',{name:'独立对话'});
   assert(await independent.isChecked());
   if(source==='strategy'){
    await independent.uncheck();
    await dialog.getByRole('combobox',{name:'所属项目',exact:true}).click();
    await page.getByRole('option',{name:F.project.name,exact:true}).click();
   }
   await dialog.getByRole('link',{name:'新建研究',exact:true}).click();
   await page.getByLabel('你想研究什么？',{exact:true}).fill('验证来源版本的研究归属');
   await page.getByText('后续消息持续参考；不会自动用于实验审批。',{exact:true}).waitFor();
   await page.getByRole('button',{name:'发送并开始讨论',exact:true}).click();await page.waitForURL(`**/research/projects/${F.project.id}?draft_id=${F.id(700)}`);
   const created=requests.find(r=>r.path==='/api/research/projects/start'&&r.method==='POST').input;
   assert.equal(created.project_id,source==='strategy'?F.project.id:undefined);assert.deepEqual(created.context_references,[{kind:source,id:sourceId}]);assert.deepEqual(created.subjects,[]);assert(!('research_kind' in created));
   assert.deepEqual(errors,[]);await context.close();
  }
 }finally{await browser.close();}
});
