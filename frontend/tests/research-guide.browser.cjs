/* Lifecycle guide acceptance. All API calls are intercepted; no database, model, or broker writes. */
const {test}=require('node:test');
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const F=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000';
const output=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/quant-research-guide-ui-qa';
const locales={
 'zh-CN':{title:'研究主流程',current:'当前步骤',stages:['拟定方案','审阅批准','执行与分析','审阅结论','验证与采纳'],review:'审阅、验证与采纳',verify:'安排完整验证',noAction:'暂时无需操作',optional:'采纳是可选决定'},
 'en-US':{title:'Research workflow',current:'Current step',stages:['Prepare plan','Review & approve','Execute & analyze','Review conclusion','Verify & adopt'],review:'Review, verify & adopt',verify:'Queue full verification',noAction:'No action is needed',optional:'Adoption is optional'},
};
test('topic guidance keeps stages stable and exposes candidate verification directly',async()=>{
 fs.mkdirSync(output,{recursive:true});
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  for(const [locale,L] of Object.entries(locales)){
   const context=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
   await context.addInitScript(({locale,id})=>{localStorage.setItem('quant-trading-system.locale',locale);sessionStorage.setItem(`research-chat:${id}`,'closed');},{locale,id:F.topicId});
   let mode='planning',verification='not_verified';const errors=[],writes=[];
   const engine={id:F.id(801),topic_id:F.topicId,status:'draft',revision:1,approved_at:null,turn_count:0,build_count:0,result:{},error_message:null,error_code:null,
    spec:{name:'Candidate algorithm',strategy_type:'candidate',rules:'Causal daily signals with next-session execution',acceptance_criteria:['Deterministic execution'],base_commit:'a'.repeat(40),allowed_paths:['backend/native/src'],required_features:['close'],parameter_contract:{},research_plan:F.plan.spec,model:'fixture-model',effort:'medium',max_turns:4,max_builds:2,max_duration_seconds:3600,turn_timeout_seconds:null}};
   function guidance(){
    if(mode==='engineering_draft')return F.guideFor('approval',{primary_target:'engineering',primary_action:'review_engineering',engineering:{id:engine.id,status:'draft',revision:1,error_message:null}});
    if(mode==='developing')return F.guideFor('experiment',{primary_target:'engineering',engineering:{id:engine.id,status:'developing',revision:1,error_message:null}});
    if(mode==='paused')return F.guideFor('analysis',{notice:'paused',primary_action:'resume_ai',primary_target:'discussion'});
    if(mode==='uncertain')return F.guideFor('analysis',{notice:'uncertain',primary_action:'reconcile_ai',primary_target:'discussion'});
    if(mode==='failed')return F.guideFor('analysis',{notice:'failed',primary_action:'resolve_blocker',primary_target:'discussion'});
    if(mode==='candidate')return F.guideFor('completed',{stage:verification==='not_verified'?'conclusion':'adoption',notice:verification==='verified'?'ready_to_adopt':verification==='failed'?'verification_failed':'review_candidates',primary_action:'review_candidates',candidates:[{id:F.candidates[1].id,experiment_id:F.experimentId,status:verification}],candidate_count:1});
    if(mode==='pending_integration')return F.guideFor('completed',{stage:'adoption',notice:'pending_integration',primary_action:'view_outcomes',outcomes:{total:1,pending_integration:1,integrated:0}});
    return F.guideFor(mode);
   }
   await context.route('**/api/**',async route=>{
    const request=route.request(),url=new URL(request.url()),p=url.pathname,method=request.method();
    const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,PATCH,OPTIONS','content-type':'application/json'};
    if(method==='OPTIONS')return route.fulfill({status:204,headers});
    if(method!=='GET')writes.push(p);
    if(p.endsWith('/chat/events'))return route.fulfill({status:200,headers:{...headers,'content-type':'text/event-stream'},body:': fixture\n\n'});
    let body;
    if(p===`/api/research/topics/${F.topicId}`){
     const guide=guidance(),done=['completed','candidate','pending_integration'].includes(mode);
     body={topic:{...F.topic,status:done?'completed':mode==='approval'?'waiting_user':'waiting_ai'},summary:{...F.summary,guide,phase:done?'completed':mode==='approval'?'approval':mode==='revision'?'revision':'planning',next_action:guide.primary_action,ai_state:['paused','uncertain'].includes(mode)?mode:'idle',block_reason:mode==='failed'?'Saved fixture failure':null},source:F.source,plan:mode==='planning'?null:{...F.plan,approved_at:mode==='approval'?null:F.now},steps:[],ai_tasks:[],activity:[],events:[],experiments:mode==='planning'?[]:[F.experiment],evidence:[],conclusion:done?{text:'No improvement is also a valid research conclusion.',evidence_refs:[],created_at:F.now}:null,conclusion_unavailable_reason:null,latest_analysis:null};
    }else if(p.endsWith('/engineering'))body={items:[{...engine,status:mode==='developing'?'developing':'draft'}],preparation:{base_commit:'a'.repeat(40),allowed_paths:[],supported_features:[],candidate_test_path:''}};
    else if(p.includes('/engineering/')&&p.endsWith('/evidence'))body={kind:'diff',text:'',offset:0,next_offset:null,total_chars:0};
    else if(p.endsWith('/adoption'))body={candidate_id:F.candidates[1].id,status:verification,outcome_id:null,verification_run_id:null,strategy_id:null,error:verification==='failed'?'Fixture verification failed':null};
    else if(p.endsWith('/verification')){verification='verified';body={candidate_id:F.candidates[1].id,status:'verified',outcome_id:null,verification_run_id:null,strategy_id:null,error:null};}
    else if(p.endsWith('/outcomes'))body=[];
    else body=F.response(url);
    return route.fulfill({status:200,headers,body:JSON.stringify(body)});
   });
   const page=await context.newPage();page.setDefaultTimeout(15000);page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text());});
   for(const width of [1440,1024,390]){
    await page.setViewportSize({width,height:1000});
    for(const [state,index] of [['planning',0],['approval',1],['engineering_draft',1],['developing',2],['paused',2],['uncertain',2],['failed',2],['revision',0],['completed',3],['pending_integration',4]]){
     mode=state;await page.goto(`${base}/research/${F.topicId}`);
     await page.locator('[role=status] strong').filter({hasText:new RegExp('^'+L.stages[index]+'$')}).waitFor();
     if(state==='developing')await page.getByRole('status').getByText(new RegExp(L.noAction)).waitFor();
     assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`${locale} ${width} ${state} horizontal overflow`);
    }
    mode='candidate';verification='not_verified';await page.goto(`${base}/research/${F.topicId}`);await page.getByRole('button',{name:locale==='zh-CN'?'成果':'Results',exact:true}).first().click();
    await page.getByRole('button',{name:L.review,exact:true}).click();
    await page.getByRole('dialog').getByRole('button',{name:L.verify,exact:true}).waitFor();
    await page.keyboard.press('Escape');
    await page.evaluate(()=>scrollTo(0,0));await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    await page.screenshot({path:`${output}/${locale}-${width}.png`,fullPage:true});
   }
   assert.equal(writes.filter(p=>p!=='/api/research/browser-session').length,0,'Browsing and review do not approve, verify, or adopt');
   mode='candidate';verification='failed';await page.goto(`${base}/research/${F.topicId}?tab=conclusion`);await page.getByRole('button',{name:L.review,exact:true}).click();
   await page.getByRole('dialog').getByRole('button',{name:L.verify,exact:true}).click();
   await page.getByRole('dialog').getByRole('button',{name:locale==='zh-CN'?'采纳研究成果':'Adopt research outcome',exact:true}).waitFor();
   assert.equal(writes.filter(p=>p.endsWith('/verification')).length,1);assert.equal(writes.filter(p=>p.endsWith('/adopt')).length,0);
   assert.deepEqual(errors.filter(text=>!text.includes('ERR_INCOMPLETE_CHUNKED_ENCODING')&&!text.includes('EventSource')),[]);
   await context.close();
  }
 }finally{await browser.close();}
 console.log(`Research lifecycle acceptance passed: ${output}`);
});
