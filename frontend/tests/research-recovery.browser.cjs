const {test}=require('node:test');
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const {F,base,install}=require('./fixtures/research-workspace.cjs');
const cumulative={allocated:24,completed:0,failed:12,cancelled:12,plan_count:5};
const ready={status:'ready',checked_at:F.now,checks:[{code:'scope',status:'ready',message:'Fixture scope is ready',details:{}}],latest_observed_date:'2026-10-02',latest_research_ready_date:'2026-09-30',scope_fingerprint:'fixture'};
const service={...F.codexStatus,worker_state:'online',heartbeat_at:F.now,checked_at:F.now};

test('forward-only maintenance remains visibly limited with the full failure retained',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:390,height:900}});
  const {page,requests,errors}=await install(context,{handle:({p,url})=>{
   if(p==='/api/dashboard/overview'){const data=F.response(url);return {...data,system:[{key:'market_data',status:'degraded',reason:'maintenance_forward_only',checked_at:F.now,observed_at:F.now,enabled:null,submit_orders:null,active:null,capacity:null,queued:null,last_run_status:null,validation_scope:'forward_only',quality_report:{status:'PASS',global_full:{status:'FAIL',failures:['unresolved_multiclass_action']}}}]};}
  }});
  await page.goto(`${base}/dashboard`);await page.getByRole('button',{name:'系统状态详情',exact:true}).click();
  const dialog=page.getByRole('dialog');await dialog.getByText(/全库前后复权未通过/).waitFor();
  await dialog.locator('summary').filter({hasText:'质量校验范围与结果'}).click();await dialog.getByText(/unresolved_multiclass_action/).waitFor();
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));assert.equal(requests.filter(r=>r.method==='POST'&&r.p!=='/api/research/browser-session').length,0);assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});

test('strategy attachments show current-default parameter changes without asserting historical identity',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{for(const locale of ['zh-CN','en-US']){
  const zh=locale==='zh-CN',context=await browser.newContext({viewport:{width:390,height:900}});
  const {page,requests,errors}=await install(context,{locale,handle:({p})=>{
   if(p==='/api/research/codex/status')return service;
   if(p==='/api/strategies/catalog')return [{strategy_type:'support_resistance',algorithm_revision:12,defaults:{signal:{pivot_left_bars:3}},required_features:[],history_length:163,parameter_schema:{}}];
   if(p==='/api/research/context/objects')return {items:[{reference:{kind:'strategy',id:F.strategy.id},title:'Legacy SR',status:'ready',strategy_type:'support_resistance',version:1,summary:{execution_status:'algorithm_unknown',strategy_snapshot:{algorithm_revision:null,params:{signal:{pivot_left_bars:5}}}}}],total:1,offset:0,limit:20};
  }});
  await page.goto(`${base}/research/new`);await page.getByRole('button',{name:zh?'＋ 添加上下文':'＋ Add context',exact:true}).click();
  const panel=page.getByRole('dialog');await panel.getByText('Legacy SR',{exact:true}).waitFor();
  await panel.locator('summary').filter({hasText:zh?'与当前默认参数差异：1 项':'Differences from current defaults: 1'}).click();
  await panel.getByText(/3 → 5/).waitFor();await panel.getByText(zh?/仅比较参数，不代表算法相同/:/matching parameters do not establish algorithm identity/).waitFor();
  assert(await panel.getByText(zh?/算法: 未知/:/Algorithm: Unknown/).count());assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  assert.equal(requests.filter(r=>r.method==='POST'&&r.p!=='/api/research/browser-session').length,0);assert.deepEqual(errors,[]);await context.close();
 }}finally{await browser.close();}
});

test('initial browser-session failure clears when the state query reconnects',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:1440,height:1000}});let online=false,attempts=0;
  const {page,requests,errors}=await install(context,{handle:({p})=>p==='/api/research/codex/status'?service:undefined});
  await context.route('**/api/research/browser-session',async route=>{
   attempts++;if(!online)return route.abort('failed');
   return route.fulfill({status:200,headers:{'access-control-allow-origin':base,'access-control-allow-credentials':'true','content-type':'application/json'},body:JSON.stringify({csrf_token:'fixture'})});
  });
  await page.goto(`${base}/research/${F.topicId}?tab=discussion`);
  await page.getByRole('alert').filter({hasText:'Failed to fetch'}).first().waitFor();online=true;
  await page.getByLabel('对话状态').getByText('等待对话',{exact:true}).waitFor();
  assert.equal(await page.getByRole('alert').filter({hasText:'Failed to fetch'}).count(),0);
  assert(attempts>=2);assert.equal(requests.filter(r=>r.method==='POST').length,0);
  assert.deepEqual(errors.filter(message=>!message.includes('net::ERR_FAILED')),[]);
 }finally{await browser.close();}
});

test('offline queue retains one request and recovers without another message',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:1440,height:1000}});let online=false;
  const turn={id:F.id(960),status:'queued',error_code:null,created_at:F.now};
  const {page,requests,errors}=await install(context,{handle:({p,url})=>{
   if(p==='/api/research/codex/status')return {...service,available:online,worker_state:online?'online':'offline',checked_at:'2026-09-09T10:01:03Z'};
   if(p.endsWith('/chat'))return {...F.chatState,current_turn:turn,paused:true,approved_plan_id:null};
   if(p===`/api/research/topics/${F.topicId}`)return {...F.response(url),summary:{...F.summary,cumulative_budget:cumulative,ai_state:online?'queued':'worker_unavailable',guide:F.guideFor('planning',{notice:online?'ai_working':'service_offline'})}};
  }});
  await page.goto(`${base}/research/${F.topicId}?tab=discussion`);
  await page.getByLabel('对话状态').getByText('研究服务离线',{exact:true}).waitFor();
  await page.getByText('已排队: 63 秒',{exact:true}).waitFor();
  assert.equal(await page.getByText('后续自动分析已暂停',{exact:true}).count(),0);
  await page.locator('summary').filter({hasText:'连接与服务详情'}).click();online=true;
  await page.getByRole('button',{name:'重新检查连接',exact:true}).click();
  await page.getByLabel('对话状态').getByText('等待处理',{exact:true}).waitFor();
  assert.equal(turn.id,F.id(960));assert.equal(requests.filter(r=>r.method==='POST'&&r.p!=='/api/research/browser-session').length,0);assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});

test('approval refreshes an already opened historical page and keeps long notes folded',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:1440,height:1000}});let approved=false,historyReads=0;
  const current=()=>({...F.plan,revision:5,approved_at:approved?F.now:null,spec:{...F.plan.spec,hypothesis:'Review fixture long notes '.repeat(160)},snapshot:{...F.plan.snapshot,initial_trial_count:12,holdout_reserved:2,verification_reserved:1,preflight:ready,execution_protocol:{candidate_selection:'pareto_rank_then_params_hash',objectives:F.plan.spec.search_policy.objectives,metric_basis:'base out-of-sample'}}});
  const {page,requests,errors}=await install(context,{handle:({p,url,method})=>{
   if(p==='/api/research/codex/status')return service;
   if(p===`/api/research/topics/${F.topicId}`)return {...F.response(url),topic:{...F.topic,status:approved?'running':'waiting_user'},plan:current(),experiments:[],cumulative_budget:cumulative,summary:{...F.summary,cumulative_budget:cumulative,phase:approved?'experiment':'approval',guide:F.guideFor(approved?'experiment':'approval'),budget:{...F.summary.budget,approved}}};
   if(p.endsWith('/plans')){historyReads++;const offset=Number(url.searchParams.get('offset'));return {items:[offset?{...F.plan,revision:4}:current()],previous_approved:{...F.plan,revision:4},total:2,limit:1,offset};}
   if(method==='POST'&&p.endsWith('/approve')){approved=true;return {plan_id:F.planId,status:'approved'};}
  }});
  await page.goto(`${base}/research/${F.topicId}?tab=plan`);
  await page.getByText('Fixture scope is ready',{exact:false}).first().waitFor();
  const history=page.locator('details').filter({has:page.locator(':scope > summary').filter({hasText:/方案历史/})}).first();
  await history.locator(':scope > summary').click();
  await history.getByRole('button',{name:'下一页',exact:true}).click();
  await history.locator('summary').filter({hasText:/v4/}).waitFor();
  const before=historyReads;
  await page.getByRole('button',{name:/批准方案与预算 · v5/}).click();
  const approval=page.getByRole('dialog');await approval.getByText('计划执行后累计预计',{exact:true}).waitFor();assert.equal(await approval.getByText('计划执行后累计预计',{exact:true}).locator('..').locator('dd').textContent(),'38');
  await approval.getByRole('button',{name:'批准方案与预算',exact:true}).click();
  await history.locator('summary').filter({hasText:/v5.*已批准/}).waitFor();
  assert(historyReads>before);assert.equal(requests.filter(r=>r.method==='POST'&&r.p.endsWith('/approve')).length,1);assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});

test('approved maintenance failure is visible before any experiment exists at narrow width',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:390,height:900}});
  const {page,requests,errors}=await install(context,{handle:({p,url})=>{
   if(p==='/api/research/codex/status')return service;
   if(p===`/api/research/topics/${F.topicId}/panels/evidence`)return {...F.response(url),experiments:[]};
   if(p===`/api/research/topics/${F.topicId}`)return {...F.response(url),steps:[{id:'blocked-step',status:'blocked',error_code:'market_data_maintenance',error_detail:'Fixture maintenance failed',started_at:F.now}],summary:{...F.summary,cumulative_budget:cumulative,phase:'blocked',guide:F.guideFor('blocked'),block_reason:'Fixture maintenance failed'}};
  }});
  await page.goto(`${base}/research/${F.topicId}?tab=evidence`);
  const dialog=page.getByRole('region',{name:'实验',exact:true});await dialog.getByRole('alert').filter({hasText:'Fixture maintenance failed'}).waitFor();
  assert.equal(await dialog.getByText(/批准方案后将在此显示实验/).count(),0);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  await page.getByRole('button',{name:'研究对话',exact:true}).click();await dialog.waitFor({state:'hidden'});
  assert.equal(requests.filter(r=>r.method==='POST'&&r.p!=='/api/research/browser-session').length,0);assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
