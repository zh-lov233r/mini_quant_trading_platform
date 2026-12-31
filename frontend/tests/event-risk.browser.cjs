const {test}=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');const {chromium}=require('playwright');
const F=require('./fixtures/terminal.cjs');const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000';const output=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/quant-event-risk-qa';
const source={source_url:'https://example.invalid/issuer/official-announcement',source_authority:'issuer',source_published_at:'2025-11-06T12:00:00Z',source_excerpt:'A fixed official-source UI fixture; no external request.'};
const revision={...source,id:F.id(901),event_id:F.id(902),instrument_id:3280,symbol:'RZLT',event_type:'clinical_result',title:'Pending pivotal result',earliest_date:'2025-12-01',latest_date:'2025-12-31',date_precision:'month',lifecycle:'expected',actual_date:null,revision:2,current_revision:2,status:'pending_review',recorded_at:'2026-11-23T00:00:00Z',reviewed_at:null,review_reason:null,withdrawn_at:null,withdrawal_reason:null,source_sha256:'a'.repeat(64)};
const labels={
 'zh-CN':{registry:'事件登记',new:'新建事件草稿',edit:'编辑新修订',save:'保存待审草稿',reason:'人工审核说明',approve:'确认来源并通过',withdraw:'撤回',title:'事件名称',coverage:'覆盖登记',check:'覆盖检查',start:'覆盖开始日',end:'覆盖结束日',ids:'股票 ID 列表（逗号分隔）',blocked:'覆盖不足，回测受阻',next:'下一页',previous:'上一页',search:'搜索事件',all:'全部状态'},
 'en-US':{registry:'Event registry',new:'New event draft',edit:'Edit new revision',save:'Save pending draft',reason:'Human review reason',approve:'Verify source and approve',withdraw:'Withdraw',title:'Event title',coverage:'Coverage registry',check:'Coverage check',start:'Coverage start',end:'Coverage end',ids:'Instrument IDs (comma separated)',blocked:'Insufficient coverage; backtest blocked',next:'Next',previous:'Previous',search:'Search events',all:'All statuses'},
};

test('event registry review, immutable revisions, pagination and coverage gates work in both locales and sizes with mocked writes',async()=>{
 fs.mkdirSync(output,{recursive:true});const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{for(const locale of Object.keys(labels))for(const width of [1440,390]){
  const m=labels[locale],context=await browser.newContext({viewport:{width,height:1000}}),calls=[],errors=[];let current={...revision};let previous={...revision,id:F.id(903),revision:1,current_revision:2,status:'approved',title:'Approved earlier window',reviewed_at:'2026-11-22T00:00:00Z',review_reason:'Fixture review'};
  await context.addInitScript(locale=>localStorage.setItem('quant-trading-system.locale',locale),locale);
  await context.route('**/api/**',async route=>{
   const request=route.request(),url=new URL(request.url());calls.push({path:url.pathname,query:url.search,method:request.method(),body:request.postDataJSON(),headers:request.headers()});let body;
   if(url.pathname.endsWith('/browser-session'))body={csrf_token:'fixture-csrf'};
   else if(url.pathname==='/api/event-risk/events'&&request.method()==='GET'){
    const offset=Number(url.searchParams.get('offset')||0);body={items:offset?[{...current,event_id:F.id(904),title:'Second page record'}]:[current],total:21,offset,limit:20};
   }else if(url.pathname===`/api/event-risk/events/${revision.event_id}`&&request.method()==='PUT'){
    const data=request.postDataJSON();assert.equal(data.expected_revision,current.revision);previous={...current};current={...current,...data,revision:current.revision+1,current_revision:current.revision+1,status:'pending_review',id:F.id(905)};body={event_id:current.event_id,current_revision:current.revision,revisions:[current,previous]};
   }else if(url.pathname.endsWith('/review')){
    const data=request.postDataJSON();assert.equal(data.expected_status,current.status);current={...current,status:data.decision==='withdraw'?'withdrawn':'approved',review_reason:data.reason,reviewed_at:'2026-11-23T01:00:00Z'};body={event_id:current.event_id,current_revision:current.revision,revisions:[current,previous]};
   }else if(url.pathname===`/api/event-risk/events/${revision.event_id}`)body={event_id:current.event_id,current_revision:current.revision,revisions:[current,previous]};
   else if(url.pathname==='/api/event-risk/coverage/attestations')body={items:[{...revision,id:F.id(907),instrument_id:3280,symbol:'RZLT',date_start:'2024-01-01',date_end:'2026-12-31',sources:[source],note:'Incomplete fixture attestation',status:'pending_review'}],total:1,offset:0,limit:20};
   else if(url.pathname==='/api/event-risk/coverage')body={date_start:'2024-01-01',date_end:'2026-12-31',qualified:false,total_instruments:2,counts:{unknown:1,covered_no_event:1,known_events:0},unknown_instrument_ids:[3280],items:[{instrument_id:3280,symbol:'RZLT',state:'unknown',event_count:0,attestation_ids:[]},{instrument_id:1,symbol:'SPY',state:'covered_no_event',event_count:0,attestation_ids:[F.id(909)]}]};
   else body=F.response(url);
   await route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)});
  });
  const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));await page.goto(`${base}/event-risk`);
  await page.getByRole('button',{name:'RZLT · Pending pivotal result',exact:true}).waitFor();
  await page.getByRole('combobox',{name:locale==='zh-CN'?'按事件类型筛选':'Filter event type'}).click();
  await Promise.all([page.waitForResponse(response=>response.url().includes('event_type=clinical_result')), page.getByRole('option',{name:locale==='zh-CN'?'临床结果':'Clinical result',exact:true}).click()]);
  await page.getByRole('button',{name:m.next,exact:true}).click();await page.getByRole('button',{name:'RZLT · Second page record',exact:true}).waitFor();assert(calls.some(c=>c.query.includes('offset=20')));
  await page.getByRole('button',{name:m.previous,exact:true}).click();await page.getByRole('button',{name:'RZLT · Pending pivotal result',exact:true}).click();
  await page.getByRole('button',{name:m.edit,exact:true}).waitFor();assert(await page.getByRole('button',{name:m.approve,exact:true}).isDisabled());
  assert.equal((await page.getByText('Approved earlier window',{exact:false}).count()),1);
  await page.getByRole('button',{name:m.edit,exact:true}).click();await page.getByLabel(m.title,{exact:true}).fill('Revised official window');
  await page.getByRole('combobox',{name:locale==='zh-CN'?'来源主体':'Source authority'}).click();
  await page.getByRole('option',{name:locale==='zh-CN'?'监管机构':'Regulator',exact:true}).click();
  await page.getByRole('button',{name:m.save,exact:true}).click();await page.getByRole('button',{name:'RZLT · Revised official window',exact:true}).waitFor();
  const put=calls.find(c=>c.method==='PUT');assert.equal(put.body.expected_revision,2);assert.equal(put.body.date_precision,'month');assert(put.headers['idempotency-key']);assert.equal(put.headers['x-research-csrf'],'fixture-csrf');
  assert.equal(put.body.source_authority,'regulator');
  await page.getByLabel(m.reason,{exact:true}).first().fill('Fixture human review; no live record');await page.getByRole('button',{name:m.approve,exact:true}).first().click();await page.getByRole('button',{name:m.withdraw,exact:true}).waitFor();
  assert(calls.some(c=>c.path.endsWith('/revisions/3/review')&&c.body.expected_status==='pending_review'));
  await page.screenshot({path:`${output}/registry-${locale}-${width}.png`});
  await page.getByRole('navigation',{name:locale==='zh-CN'?'事件风险':'Event risk',exact:true}).getByRole('button',{name:m.coverage,exact:true}).click();
  await page.locator('summary').filter({hasText:'RZLT'}).click();await page.getByText('Incomplete fixture attestation',{exact:true}).waitFor();
  await page.getByRole('navigation',{name:locale==='zh-CN'?'事件风险':'Event risk',exact:true}).getByRole('button',{name:m.check,exact:true}).click();
  await page.getByLabel(m.ids,{exact:true}).fill('3280, 1');await page.getByLabel(m.start,{exact:true}).fill('2024-01-01');await page.getByLabel(m.end,{exact:true}).fill('2026-12-31');
  await page.locator('form').getByRole('button',{name:m.check,exact:true}).click();await page.getByRole('status').filter({hasText:m.blocked}).waitFor();
  await page.screenshot({path:`${output}/coverage-${locale}-${width}.png`});assert.deepEqual(errors,[]);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'page does not overflow horizontally');
  assert(calls.filter(c=>!['GET','HEAD','OPTIONS'].includes(c.method)).every(c=>c.path.endsWith('/browser-session')||c.method==='PUT'||c.path.endsWith('/revisions/3/review')));
  await context.close();
 }}finally{await browser.close();}
});

test('a backtest reads only its frozen event pages and only after the sources panel opens',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});try{
  const context=await browser.newContext({viewport:{width:1440,height:1000}}),calls=[],errors=[];
  await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','en-US'));
  const risk={policy:{version:'event-risk-v1',entry_blackout_sessions:5,resume_after_complete_sessions:2},context_sha256:'b'.repeat(64),snapshot_sha256:'c'.repeat(64),coverage_qualified:true,coverage_counts:{unknown:0,covered_no_event:1,known_events:1},covered_instruments:2,blocked_entries:7,exit_signals:3};
  await context.route('**/api/**',async route=>{
   assert.equal(route.request().method(),'GET');const url=new URL(route.request().url());calls.push(url.pathname+url.search);let body;
   if(url.pathname.endsWith('/summary'))body={...F.fullRun,event_risk:risk};
   else if(url.pathname.endsWith('/event-risk')){
    const offset=Number(url.searchParams.get('offset')||0);body={run_id:F.run.id,event_risk:risk,items:[{...revision,id:F.id(950+offset),revision:1,status:'approved',title:offset?'Frozen second page':'Frozen original announcement'}],total:21,offset,limit:20};
   }else body=F.response(url);
   await route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)});
  });
  const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));await page.goto(`${base}/backtests/${F.run.id}`);
  const panel=page.getByRole('region',{name:'Event risk policy',exact:true});await panel.waitFor();
  assert.equal(calls.filter(path=>path.includes('/event-risk')).length,0,'summary never fetches frozen source pages');
  assert((await panel.innerText()).includes('Blocked entry signals'));assert((await panel.innerText()).includes('7'));
  await panel.getByText('View frozen events and sources',{exact:true}).click();await panel.getByText(/Frozen original announcement/).waitFor();
  await panel.getByRole('button',{name:'Next',exact:true}).click();await panel.getByText(/Frozen second page/).waitFor();
  assert(calls.some(path=>path.endsWith('/event-risk?limit=20&offset=20')));
  assert(!calls.some(path=>path.startsWith('/api/event-risk/')),'report never reads mutable current registry');
  assert.deepEqual(errors,[]);await context.close();
 }finally{await browser.close();}
});
