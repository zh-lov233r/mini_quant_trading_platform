const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs');
const {chromium}=require('playwright'),F=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000',out=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/signals-daily-qa';
for(const locale of ['zh-CN','en-US'])test(`daily full-market configuration and stock charts: ${locale}`,async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try{
  const zh=locale==='zh-CN',context=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
  await context.addInitScript(value=>localStorage.setItem('quant-trading-system.locale',value),locale);
  const current={...F.strategy,is_current:true,algorithm_revision:1,execution_unavailable_reason:null};
  const older={...current,id:F.id(410),name:'Previous version',version:2,is_current:false};
  const second={...current,id:F.id(411),strategy_key:'second',name:'Second strategy',strategy_type:'trend',algorithm_revision:2,params:{...current.params,signal:{min_strength_score:0,fast_indicator:{kind:'ema',window:15},slow_indicator:{kind:'ema',window:20},volume_multiplier:1}}};
  const legacy={id:F.id(412),name:'Legacy basket',market:'US',universe_mode:'basket',basket_id:F.basket.id,version_policy:'fixed',strategy_keys:[],strategies:[{strategy_id:older.id,strategy_key:older.strategy_key,name:older.name,strategy_type:older.strategy_type,version:older.version}],language:locale,recipients:['fixture@example.invalid'],retention_sessions:3,enabled:false,runtime_status:'disabled',runtime_reason:null,last_session_date:null,last_scan_id:null};
  let plans=[legacy],reportFailure=0;
  const observations=[F.observation,{...F.observation,id:F.id(413),event_type:'condition',strategy_name:second.name,strategy_run_id:F.id(414)},{...F.observation,id:F.id(415),event_type:'confirmation',strategy_name:second.name,strategy_run_id:F.id(414)}];
  const matches=[{strategy_run_id:F.observation.strategy_run_id,strategy_id:current.id,name:current.name,strategy_type:current.strategy_type,version:1,signal_count:1,signal_id:F.observation.id},{strategy_run_id:F.id(414),strategy_id:second.id,name:second.name,strategy_type:second.strategy_type,version:1,signal_count:2,signal_id:F.id(413)}];
  const stocks=Array.from({length:51},(_,i)=>({instrument_id:i+1,symbol:i===0?'AAPL':`STOCK${String(i).padStart(2,'0')}`,name:i===0?'Apple Inc.':`Company ${i}`,signal_count:i===0?3:1,strategies:i===0?matches:[matches[0]]}));
  const report={...F.report,summary:{...F.report.summary,buy_stock_count:51,buy_signal_count:53,strategy_count:2,completed_strategies:2},document:{...F.report.document,strategy_sections:matches.map(s=>({...s,id:s.strategy_run_id,status:'completed',coverage:{expected:51,evaluated:51,not_evaluated:0,reasons:{}},error:null}))}};
  const gets=[],writes=[],errors=[];
  await context.route('**/api/**',async route=>{
   const req=route.request(),url=new URL(req.url()),p=url.pathname;
   const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,X-Research-CSRF,Idempotency-Key','content-type':'application/json'};
   if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
   if(req.method()==='GET')gets.push(url.pathname+url.search);else if(p!=='/api/research/browser-session')writes.push({p,method:req.method(),body:req.postDataJSON()});
   let body;
   if(p==='/api/strategies')body=[current,older,second];
   else if(p==='/api/strategies/catalog')body=[...F.response(url),{...F.response(url)[0],strategy_type:'trend',algorithm_revision:2,label:'Trend Following',defaults:second.params}];
   else if(p==='/api/signal-scans'&&req.method()==='POST')body={id:F.id(417),status:'queued'};
   else if(p==='/api/signal-scan-plans'&&req.method()==='POST'){
    const input=req.postDataJSON();const created={...input,id:F.id(416),strategies:matches.map((match,index)=>({...match,strategy_key:index?second.strategy_key:current.strategy_key})),runtime_status:'disabled',runtime_reason:null,last_scan_id:null,last_session_date:null};plans=[legacy,created];body=created;
   }else if(p===`/api/signal-scan-plans/${legacy.id}`&&req.method()==='PATCH'){body={...legacy,...req.postDataJSON()};plans=[body];}
   else if(p==='/api/signal-scan-plans')body={items:plans,total:plans.length};
   else if(p==='/api/signal-reports')body={items:url.searchParams.get('market')==='CN'?[]:[report],total:url.searchParams.get('market')==='CN'?0:1};
   else if(p===`/api/signal-reports/${report.id}`){if(reportFailure)return route.fulfill({status:reportFailure,headers,body:JSON.stringify({detail:'Fixture report unavailable'})});body=report;}
   else if(p.endsWith('/stocks')){const q=url.searchParams.get('q')||'',offset=Number(url.searchParams.get('offset')||0),rows=stocks.filter(s=>s.symbol.includes(q));body={items:rows.slice(offset,offset+50),total:rows.length};}
   else if(p.endsWith('/observations'))body={items:observations,total:observations.length};
   else if(p.includes('/chart')){const found=observations.find(o=>o.id===url.searchParams.get('signal_id'))||observations[0];body={...F.response(url),observation:found};}
   else body=F.response(url);
   return route.fulfill({headers,body:JSON.stringify(body)});
  });
  fs.mkdirSync(out,{recursive:true});const page=await context.newPage();page.setDefaultTimeout(15000);page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base+'/signals');const form=page.locator('[data-workspace-tab]:not([hidden]) form');
  const schedule=page.getByRole('checkbox',{name:zh?'创建定时任务':'Create scheduled task',exact:true});
  await form.getByRole('checkbox',{name:new RegExp(current.name)}).waitFor();assert.equal(await schedule.isChecked(),false);
  assert.equal(await form.locator('fieldset input[type=checkbox]').count(),3);assert.equal(await form.getByRole('spinbutton').count(),0);
  for(const width of [1440,1024,390]){await page.setViewportSize({width,height:1000});await page.waitForFunction(()=>document.documentElement.scrollWidth<=innerWidth+1);await schedule.scrollIntoViewIfNeeded();await page.screenshot({path:`${out}/manual-default-${locale}-${width}.png`});}await page.setViewportSize({width:1440,height:1000});
  for(const market of ['US','CN'])assert(gets.some(path=>{const url=new URL(path,base);return url.pathname==='/api/signal-reports'&&url.searchParams.get('market')===market&&url.searchParams.get('limit')==='1'&&url.searchParams.get('available')==='true';}),'latest market cards only request available published reports');
  assert.equal(await form.getByRole('combobox',{name:zh?'股票池':'Stock basket',exact:true}).count(),0);
  await form.getByRole('textbox',{name:zh?'名称':'Name',exact:true}).fill('Daily market');
  await form.getByRole('checkbox',{name:new RegExp(current.name)}).check();
  const type= form.getByRole('combobox',{name:zh?'策略类型':'Strategy type',exact:true});
  await type.click();await page.getByRole('option',{name:zh?'趋势跟随':'Trend Following',exact:true}).click();
  assert.equal(await form.locator('fieldset input[type=checkbox]').count(),1);
  await form.getByRole('checkbox',{name:/Second strategy/}).check();
  await type.click();await page.getByRole('option',{name:zh?'均值回归':'Mean Reversion',exact:true}).click();
  assert.equal(await form.getByRole('checkbox',{name:new RegExp(current.name)}).isChecked(),true);assert.equal(await form.getByRole('checkbox',{name:/Second strategy/}).count(),0);
  await form.getByRole('button',{name:zh?'开始扫描':'Start scan',exact:true}).click();
  await page.getByRole('status').filter({hasText:zh?'扫描已提交':'Scan submitted'}).waitFor();
  assert.deepEqual(writes[0].body.strategy_ids,[current.id,second.id]);assert.equal(writes[0].p,'/api/signal-scans');
  await schedule.check();assert.equal(await form.getByRole('textbox',{name:zh?'名称':'Name',exact:true}).inputValue(),'Daily market');
  assert.equal(await form.getByRole('spinbutton').inputValue(),'20');
  assert.equal(await form.getByRole('checkbox',{name:new RegExp(current.name)}).isChecked(),true);
  const recipient=form.getByRole('textbox',{name:zh?'通知邮箱（逗号分隔）':'Email recipients (comma separated)',exact:true});
  const saved=form.getByRole('combobox',{name:zh?'已记录邮箱':'Saved email addresses',exact:true});
  await saved.click();const searched=page.waitForResponse(response=>{const url=new URL(response.url());return url.pathname==='/api/signal-recipients'&&url.searchParams.get('q')==='reuse'&&response.status()===200;});await page.getByRole('searchbox').fill('reuse');await searched;await page.getByRole('option',{name:'reuse@example.invalid',exact:true}).waitFor();await page.screenshot({path:`${out}/recipient-picker-${locale}.png`});await page.getByRole('option',{name:'reuse@example.invalid',exact:true}).click();
  assert.equal(await recipient.inputValue(),'reuse@example.invalid');
  await recipient.fill('reuse@example.invalid, new@example.invalid');
  await saved.click();await page.getByRole('option',{name:'reuse@example.invalid',exact:true}).waitFor();assert.equal(await page.getByRole('option',{name:'reuse@example.invalid',exact:true}).isDisabled(),true);await page.keyboard.press('Escape');
  assert(gets.some(path=>{const url=new URL(path,base);return url.pathname==='/api/signal-recipients'&&url.searchParams.get('q')==='reuse';}),'saved addresses are searched through the read-only endpoint');
  assert.deepEqual((await recipient.inputValue()).split(',').map(value=>value.trim()),['reuse@example.invalid','new@example.invalid']);
  await recipient.fill('new@example.invalid');
  await form.getByRole('button',{name:zh?'保存定时任务':'Save scheduled task',exact:true}).click();
  await page.getByRole('status').filter({hasText:zh?'任务已保存':'Task saved'}).waitFor();
  const created=writes.find(write=>write.p==='/api/signal-scan-plans').body;
  assert.deepEqual(created.strategy_keys,[current.strategy_key,second.strategy_key]);assert.deepEqual(created.strategy_ids,[]);assert.equal(created.universe_mode,'market');assert.equal(created.basket_id,null);assert.deepEqual(created.recipients,['new@example.invalid']);
  assert.equal(writes.length,2,'browsing/filtering/selecting recipients does not write separately');
  await page.getByRole('row').filter({hasText:'Legacy basket'}).getByRole('button',{name:zh?'编辑':'Edit',exact:true}).click();
  assert.equal(await form.getByRole('spinbutton').inputValue(),'3');
  await form.getByRole('textbox',{name:zh?'名称':'Name',exact:true}).fill('Renamed legacy');
  await form.getByRole('button',{name:zh?'保存定时任务':'Save scheduled task',exact:true}).click();
  await page.getByRole('row').filter({hasText:'Renamed legacy'}).waitFor();
  const edit=writes.find(w=>w.method==='PATCH').body;assert.equal(edit.version_policy,'fixed');assert.equal(edit.universe_mode,'basket');assert.equal(edit.basket_id,F.basket.id);assert.deepEqual(edit.strategy_ids,[older.id]);assert.equal(edit.retention_sessions,3);
  fs.mkdirSync(out,{recursive:true});await page.screenshot({path:`${out}/daily-config-${locale}.png`});
  await page.goto(base+`/signals/reports/${report.id}`);
  await page.locator('[data-signal-stock]').first().waitFor();assert.equal(await page.locator('[data-signal-stock]').count(),50);
  const next=page.getByRole('button',{name:zh?'下一页':'Next page',exact:true});await next.click();await page.getByRole('button',{name:/^STOCK50/}).waitFor();assert.equal(await page.locator('[data-signal-stock]').count(),1);
  await page.getByRole('button',{name:zh?'上一页':'Previous page',exact:true}).click();await page.getByRole('button',{name:/^AAPL/}).click();
  await page.getByRole('group',{name:zh?'AAPL 信号观察报告':'AAPL Signal observation report'}).waitFor();
  const events=page.locator(`[aria-label="${zh?'命中信号':'Matching signals'}"]`);assert.equal(await events.getByRole('button').count(),3);
  await events.getByRole('button').filter({hasText:'condition'}).click();await page.waitForFunction(()=>new URLSearchParams(location.search).get('signal_id')==='00000000-0000-4000-8000-000000000413');
  assert(gets.some(g=>g.includes('/observations?')&&g.includes('direction=bullish')&&g.includes('passes=true')));
  await page.getByRole('combobox',{name:zh?'定位本信号':'Locate signal'}).click();await page.getByRole('option',{name:'60',exact:true}).click();
  for(const width of [1440,1024,390]){await page.setViewportSize({width,height:1000});await page.waitForFunction(()=>document.documentElement.scrollWidth<=innerWidth+1);await page.evaluate(()=>window.scrollTo(0,0));await page.screenshot({path:`${out}/daily-stocks-${locale}-${width}.png`});await page.locator('[id$=signal-chart]').scrollIntoViewIfNeeded();assert(await page.locator('[id$=signal-chart]').evaluate(node=>node.getBoundingClientRect().right<=innerWidth+1));await page.screenshot({path:`${out}/daily-chart-${locale}-${width}.png`});}
  const deepLink=page.url();await page.reload();await page.getByRole('group',{name:zh?'AAPL 信号观察报告':'AAPL Signal observation report'}).waitFor();assert.equal(page.url(),deepLink);
  await page.getByRole('button',{name:zh?'全部观察':'All observations',exact:true}).click();await page.getByRole('combobox',{name:zh?'状态':'Status',exact:true}).waitFor();assert(gets.some(g=>g.includes('/observations?')&&g.includes('passes=all')&&!g.includes('direction=')));
  assert.equal(writes.length,3);assert.deepEqual(errors,[]);
  reportFailure=410;await page.reload();await page.getByRole('status').filter({hasText:zh?'报告已过期':'Report expired'}).waitFor();assert.equal(await page.locator('[data-signal-stock]').count(),0);
 }finally{await browser.close();}
});

test('signal reports preserve loaded results on refresh failure, distinguish incomplete zero and pause hidden polling',async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
  await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','en-US'));
  let fail=false,partial=true;const reads=[],writes=[],errors=[];
  await context.route('**/api/**',async route=>{
   const req=route.request(),url=new URL(req.url()),p=url.pathname;
   const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,X-Research-CSRF,Idempotency-Key','content-type':'application/json'};
   if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
   if(req.method()!=='GET'&&p!=='/api/research/browser-session'){writes.push(p);return route.abort();}
   reads.push(p);let body;
   if(p===`/api/signal-reports/${F.report.id}`){if(fail)return route.fulfill({status:503,headers,body:JSON.stringify({detail:'Fixture refresh unavailable'})});body={...F.report,summary:{...F.report.summary,buy_stock_count:0,buy_signal_count:0,status:partial?'partial':'completed'}};}
   else if(p.endsWith('/stocks'))body={items:[],total:0};
   else body=F.response(url);
   return route.fulfill({headers,body:JSON.stringify(body)});
  });
  const page=await context.newPage();page.setDefaultTimeout(12000);page.on('pageerror',e=>errors.push(e.message));await page.clock.install();
  await page.goto(base+`/signals/reports/${F.report.id}`);
  await page.getByText('No buy signals available; incomplete coverage or calculation prevents a no-signal conclusion.',{exact:true}).waitFor();
  const input=page.getByRole('textbox',{name:'Email recipients (comma separated)',exact:true});await input.fill('keep@example.invalid');
  fail=true;await page.clock.runFor(5100);await page.locator('main').getByRole('alert').waitFor();assert.equal(await input.inputValue(),'keep@example.invalid');
  fail=false;partial=false;await page.getByRole('button',{name:'Retry',exact:true}).click();await page.getByText('No buy signals for this session',{exact:true}).waitFor();assert.equal(await input.inputValue(),'keep@example.invalid');
  await page.getByRole('link',{name:'Back to Signal Center',exact:true}).click();await page.locator('[data-workspace-tab]:not([hidden]) form').waitFor();
  await page.waitForLoadState('networkidle');reads.length=0;await page.clock.runFor(5500);
  assert(!reads.includes(`/api/signal-reports/${F.report.id}`),'hidden reports do not poll');
  await page.getByRole('tablist',{name:'Workspace tabs'}).getByRole('tab').first().click();
  await page.getByText('No buy signals for this session',{exact:true}).waitFor();assert.equal(await input.inputValue(),'keep@example.invalid');
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});

test('signal chart fits the delivered session window and keeps its viewport while loading older bars', async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  let releaseWindow;
  const pendingWindow = new Promise(resolve => { releaseWindow = resolve; });
  try {
    const context = await browser.newContext({viewport: {width: 1280, height: 900}, reducedMotion: 'reduce'});
    await context.addInitScript(() => localStorage.setItem('quant-trading-system.locale', 'en-US'));
    const bars = [];
    const day = new Date('2024-01-30T00:00:00Z');
    while (bars.length < 300) {
      if (day.getUTCDay() !== 0 && day.getUTCDay() !== 6) {
        bars.unshift({trade_date: day.toISOString().slice(0, 10), open: 100, high: 110, low: 90, close: 105, volume: 10000});
      }
      day.setUTCDate(day.getUTCDate() - 1);
    }
    await context.route('**/api/**', async route => {
      const url = new URL(route.request().url());
      const headers = {'access-control-allow-origin': base, 'access-control-allow-credentials': 'true',
        'access-control-allow-headers': 'Content-Type,X-Research-CSRF,Idempotency-Key','content-type': 'application/json'};
      if (route.request().method() === 'OPTIONS') return route.fulfill({status: 204, headers});
      let data = F.response(url);
      if (url.pathname.endsWith('/chart')) {
        const range = Number(url.searchParams.get('limit'));
        const before = url.searchParams.get('before');
        if (!before && range === 250) await pendingWindow;
        const end = before ? bars.findIndex(bar => bar.trade_date === before) : bars.length;
        const start = Math.max(0, end - range);
        data = {...data, available_from: bars[0].trade_date, available_to: bars.at(-1).trade_date,
          bars: bars.slice(start, end), next_cursor: start > 0 ? bars[start].trade_date : null};
      }
      return route.fulfill({headers, body: JSON.stringify(data)});
    });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    await page.goto(base + '/signals/reports/' + F.report.id);
    await page.getByRole('button', {name: /^AAPL/}).click();
    const workspace = page.locator('[id$="signal-chart"]');
    const group = workspace.getByRole('group', {name: 'AAPL Signal observation report'});
    const canvas = group.locator('canvas').first();
    const frame = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const dateAt = async () => {
      await canvas.scrollIntoViewIfNeeded();
      const box = await canvas.boundingBox();
      await page.mouse.move(box.x + box.width * .25, box.y + box.height * .3);
      await frame();
      const value = await group.locator('[class*="tooltip"] > div').first().innerText();
      assert.match(value, /^\d{4}-\d{2}-\d{2}$/);
      return value;
    };
    const zoom = async () => {
      const box = await canvas.boundingBox();
      await page.mouse.click(box.x + 80, box.y + 70);
      await page.mouse.move(box.x + box.width * .75, box.y + box.height * .4);
      for (let i = 0; i < 8; i++) { await page.mouse.wheel(0, -150); await frame(); }
    };
    const selectRange = async limit => {
      await workspace.getByRole('combobox', {name: 'Locate signal'}).click();
      await page.getByRole('option', {name: String(limit), exact: true}).click();
    };
    await workspace.getByRole('checkbox', {name: 'Show layers'}).uncheck();
    await canvas.waitFor();
    const initial = await dateAt();
    await zoom();
    const zoomed = await dateAt();
    assert.notEqual(zoomed, initial);
    const started = page.waitForRequest(req => req.url().includes('/chart?') && new URL(req.url()).searchParams.get('limit') === '250');
    await selectRange(250);
    await started;
    assert.equal(await dateAt(), zoomed, 'an outstanding request preserves the manually zoomed 120-session chart');
    releaseWindow();
    await workspace.getByRole('status').waitFor({state: 'hidden'});
    const wide = await dateAt();
    assert(wide < bars.at(-120).trade_date, 'the 250-session response fits dates earlier than the old window');
    await zoom();
    const beforePrepend = await dateAt();
    const earlier = page.waitForResponse(response => response.url().includes('/chart?') && new URL(response.url()).searchParams.has('before'));
    await workspace.getByRole('button', {name: 'Load earlier bars'}).click();
    await earlier;
    await workspace.getByRole('status').waitFor({state: 'hidden'});
    assert.equal(await dateAt(), beforePrepend, 'prepending an older page preserves the zoomed dates');
    await workspace.getByRole('button', {name: 'Locate signal', exact: true}).click();
    await frame();
    assert.equal(await dateAt(), wide, 'locating the signal restores the selected 250-session window');
    await selectRange(60);
    await workspace.getByRole('status').waitFor({state: 'hidden'});
    assert(await dateAt() >= bars.at(-60).trade_date);
  } finally {
    releaseWindow();
    await browser.close();
  }
});
