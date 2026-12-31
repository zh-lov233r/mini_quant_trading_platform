/* Read-only fixtures: tab navigation must never submit a business operation. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const F=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000';
const fs=require('node:fs');
const output=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/quant-workspace-tabs-qa';
test('workspace tabs preserve independent routes, buffers, history and lazy restoration',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:1440,height:900},reducedMotion:'reduce'});
  await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','zh-CN'));
  const errors=[],writes=[],reads=[];
  const secondTopic={...F.topic,id:F.id(991),title:'第二个研究 / Second topic'};
  const secondRun={...F.fullRun,id:F.id(992),strategy_name:'第二个回测 / Second run'};
  await context.route('**/api/**',async route=>{
   const req=route.request(),url=new URL(req.url());
   const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,X-Research-CSRF,Idempotency-Key','access-control-allow-methods':'GET,POST,OPTIONS','content-type':'application/json'};
   if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
   if(req.method()!=='GET'&&url.pathname!=='/api/research/browser-session'){writes.push(req.method()+' '+url.pathname);return route.abort();}
   reads.push(url.pathname);
   if(url.pathname.endsWith('/events'))return route.fulfill({status:200,headers:{...headers,'content-type':'text/event-stream'},body:': fixture\n\n'});
   let data;
   if(url.pathname==='/api/research/conversations'){
    const first=F.response(new URL(base+url.pathname)).items[0],ids=url.searchParams.getAll('entry_ids');
    const items=[first,{...first,entry_id:`topic:${secondTopic.id}`,topic_id:secondTopic.id,title:secondTopic.title}].filter(item=>!ids.length||ids.includes(item.entry_id));
    data={items,total:items.length,offset:0,limit:20};
   }
   else if(url.pathname==='/api/research/topics')data={items:[F.topic,secondTopic],total:2,offset:0,limit:20};
   else if(url.pathname===`/api/research/topics/${secondTopic.id}`)data={...F.response(new URL(base+`/api/research/topics/${F.topic.id}`)),topic:{...secondTopic,status:'running'},summary:{...F.summary,guide:{...F.summary.guide,notice:'executing'}}};
   else if(url.pathname==='/api/backtests')data=[F.fullRun,secondRun];
   else if(url.pathname===`/api/backtests/${secondRun.id}/summary`)data=secondRun;
   else data=F.response(url);
   return route.fulfill({status:200,headers,body:JSON.stringify(data)});
  });
  const page=await context.newPage();page.setDefaultTimeout(15000);
  page.on('pageerror',e=>errors.push(e.message));
  await page.clock.install();
  await page.goto(`${base}/research/${F.topic.id}`);
  const active=()=>page.locator('[data-workspace-tab]:not([hidden])');
  const waitActive=href=>page.waitForFunction(value=>document.querySelector('[data-workspace-tab]:not([hidden])')?.getAttribute('data-workspace-href')?.split('?')[0]===value,href);
  const tabs=()=>page.getByRole('tablist',{name:'工作台标签'}).getByRole('tab');
  await page.getByRole('tablist',{name:'工作台标签'}).waitFor();
  const firstId=await active().getAttribute('data-workspace-tab');
  await active().getByRole('button',{name:'研究对话',exact:true}).click();
  await active().locator('textarea').first().fill('first unsent question');
  await active().locator(`a[href="/research/${secondTopic.id}"]`).first().click();
  await active().getByRole('heading',{name:secondTopic.title,exact:true}).waitFor();
  await active().getByRole('button',{name:'研究对话',exact:true}).click();
  await active().locator('textarea').first().fill('second unsent question');
  const secondId=await active().getAttribute('data-workspace-tab');
  const recentOrder=async ids=>page.waitForFunction(expected=>{
   const nodes=document.querySelectorAll('[data-workspace-tab]:not([hidden]) [data-recent-conversations] [data-research-entry]');
   return JSON.stringify(Array.from(nodes,node=>node.dataset.researchEntry))===JSON.stringify(expected)
    &&localStorage.getItem('quant-trading-system.recent-conversations')===JSON.stringify(expected);
  },ids.map(id=>`topic:${id}`));
  await recentOrder([secondTopic.id,F.topic.id]);
  assert.equal(await tabs().count(),2);
  await tabs().nth(1).locator('[data-research-status=executing]').waitFor();
  assert.equal(await tabs().nth(1).locator('[data-research-status]').getAttribute('data-tone'),'accent');
  assert.equal(await tabs().nth(0).locator('[data-research-status]').count(),1);
  assert(!await page.evaluate(()=>localStorage.getItem('quant.workspace.tabs.v1').includes('researchNotice')));
  await tabs().nth(0).click();
  await page.waitForFunction(id=>document.querySelector('[data-workspace-tab]:not([hidden])')?.getAttribute('data-workspace-tab')===id,firstId);
  assert.equal(await active().locator('textarea').first().inputValue(),'first unsent question');
  await active().getByRole('button',{name:'方案',exact:true}).click();
  await page.waitForURL('**tab=plan');assert.equal(await tabs().count(),2);
  // Native back/forward synchronize the active tab and keep the other buffer intact.
  await page.goBack();await page.goForward();await page.waitForURL('**tab=plan');
  await recentOrder([F.topic.id,secondTopic.id]);
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
  await recentOrder([F.topic.id,secondTopic.id]);
  await tabs().nth(1).click();await page.waitForFunction(id=>document.querySelector('[data-workspace-tab]:not([hidden])')?.getAttribute('data-workspace-tab')===id,secondId);assert.equal(await active().locator('textarea').first().inputValue(),'second unsent question');
  // Use existing navigation links (not a document reload) to open the other workspaces.
  await active().locator('a[href="/backtests"]').first().click();
  await active().locator('a[href="/backtests?manage=1"]').first().click();
  await active().locator(`a[href="/backtests/${F.run.id}"]`).first().click();await waitActive(`/backtests/${F.run.id}`);
  await active().getByRole('heading',{level:1}).waitFor();
  await tabs().filter({hasText:'回测'}).first().click();await waitActive('/backtests');
  await active().locator(`a[href="/backtests/${secondRun.id}"]`).first().click();await waitActive(`/backtests/${secondRun.id}`);
  await active().getByRole('heading',{name:/第二个回测/}).waitFor();
  assert.equal(await tabs().count(),5);
  await active().locator('a[href="/strategies"]').first().click();await waitActive('/strategies');
  await active().locator(`a[href="/strategies/${F.strategy.id}"]`).first().click();await waitActive(`/strategies/${F.strategy.id}`);
  await active().locator(`a[href="/strategies/${F.strategy.id}/edit"]`).first().click();await waitActive(`/strategies/${F.strategy.id}/edit`);
  await active().locator('form').waitFor();
  const input=active().locator('textarea').first();await input.fill('unsaved strategy edit');
  const editorId=await active().getAttribute('data-workspace-tab');
  await page.waitForLoadState('networkidle');
  reads.length=0;await page.clock.runFor(6500);
  assert(!reads.some(path=>path.startsWith('/api/research/')),'hidden research tabs do not poll');
  // Lightweight Charts owns its constant attribution SVG IDs; application IDs are scoped.
  assert.deepEqual(await page.evaluate(()=>{const ids=[...document.querySelectorAll('[id]')].filter(node=>!node.closest('#tv-attr-logo')).map(node=>node.id);return ids.filter((id,index)=>ids.indexOf(id)!==index);}),[],'mounted tabs have unique DOM IDs');
  await page.evaluate(()=>window.scrollTo(0,400));
  await tabs().nth(0).click();await page.waitForURL('**tab=plan');await tabs().last().click();await waitActive(`/strategies/${F.strategy.id}/edit`);
  assert.equal(await active().getAttribute('data-workspace-tab'),editorId);
  assert.equal(await input.inputValue(),'unsaved strategy edit');
  await page.waitForFunction(()=>Math.abs(window.scrollY-400)<2);
  await page.getByRole('button',{name:/关闭标签/}).last().click();
  await page.getByRole('dialog').getByText(/未保存/).waitFor();
  await page.getByRole('dialog').getByRole('button',{name:'取消',exact:true}).click();await page.getByRole('dialog').waitFor({state:'hidden'});
  assert.equal(await input.inputValue(),'unsaved strategy edit');
  fs.mkdirSync(output,{recursive:true});
  await page.screenshot({path:`${output}/multiple-tabs-1440.png`,fullPage:true});
  await tabs().nth(0).click();await page.waitForFunction(id=>document.querySelector('[data-workspace-tab]:not([hidden])')?.getAttribute('data-workspace-tab')===id,firstId);
  await page.screenshot({path:`${output}/research-tabs-1440.png`});
  await tabs().last().click();await waitActive(`/strategies/${F.strategy.id}/edit`);
  const count=await tabs().count();
  page.on('dialog',dialog=>dialog.accept());
  reads.length=0;await page.reload();await active().locator('form').waitFor();
  assert.equal(await tabs().count(),count);
  assert(!reads.some(path=>path.startsWith('/api/backtests/')),'restored background results are lazy');
  assert.equal(await page.getByRole('tablist',{name:'工作台标签'}).locator('[data-research-status]').count(),0,'unloaded restored research has no status');
  for(const width of [2560,1920,1024,390]){
   await page.setViewportSize({width,height:900});
   await page.waitForFunction(()=>{const bar=document.querySelector('[data-workspace-tab]:not([hidden]) [role=tablist]');const tab=bar.querySelector('[aria-selected=true]');const b=bar.getBoundingClientRect(),t=tab.getBoundingClientRect();return t.left>=b.left-1&&t.right<=b.right+1;});
   if(width===390) await page.waitForFunction(()=>getComputedStyle(document.querySelector('[data-workspace-tab]:not([hidden]) main')).marginLeft==='0px');
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`no overflow at ${width}`);
   await page.screenshot({path:`${output}/tabs-${width}.png`,fullPage:true});
  }
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});

test('a save finishing in a hidden editor replaces its tab without stealing focus',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 let release;
 const released=new Promise(resolve=>{release=resolve;});
 let posted;
 const submitted=new Promise(resolve=>{posted=resolve;});
 try{
  const context=await browser.newContext({viewport:{width:1440,height:900},reducedMotion:'reduce'});
  await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','zh-CN'));
  const saved={...F.strategy,id:F.id(993),version:2,name:'Saved version fixture'};
  const writes=[],errors=[];
  await context.route('**/api/**',async route=>{
   const req=route.request(),url=new URL(req.url());
   const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,X-Research-CSRF,Idempotency-Key','access-control-allow-methods':'GET,POST,OPTIONS','content-type':'application/json'};
   if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
   if(url.pathname==='/api/research/browser-session')return route.fulfill({status:200,headers,body:JSON.stringify({csrf_token:'fixture'})});
   if(req.method()==='POST'&&url.pathname===`/api/strategies/${F.strategy.id}/versions`){writes.push(url.pathname);posted();await released;return route.fulfill({status:200,headers,body:JSON.stringify(saved)});}
   if(req.method()!=='GET'){writes.push('unexpected '+url.pathname);return route.abort();}
   let body;
   if(url.pathname===`/api/strategies/${saved.id}`)body=saved;
   else {url.pathname=url.pathname.replace(saved.id,F.strategy.id);body=F.response(url);}
   return route.fulfill({status:200,headers,body:JSON.stringify(body)});
  });
  const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));
  const active=()=>page.locator('[data-workspace-tab]:not([hidden])');
  await page.goto(`${base}/strategies/${F.strategy.id}/edit`);
  await active().locator('form textarea').first().fill('A new saved version');
  const editor=await active().getAttribute('data-workspace-tab');
  await active().locator('form button[type=submit]').first().click();await submitted;
  await active().locator('a[href="/stock-baskets"]').first().click();
  await page.waitForFunction(()=>document.querySelector('[data-workspace-tab]:not([hidden])')?.getAttribute('data-workspace-href')==='/stock-baskets');
  release();
  await page.waitForFunction(({id,href})=>document.querySelector(`[data-workspace-tab="${id}"]`)?.getAttribute('data-workspace-href')===href,{id:editor,href:`/strategies/${saved.id}`});
  assert.equal(await active().getAttribute('data-workspace-href'),'/stock-baskets');
  assert.equal(await page.getByRole('tablist',{name:'工作台标签'}).getByRole('tab').count(),2);
  await page.getByRole('tablist',{name:'工作台标签'}).getByRole('tab').first().click();
  await active().getByRole('heading',{name:saved.name,exact:true}).waitFor();
  assert.equal(await active().getAttribute('data-workspace-tab'),editor);
  assert.equal(await page.getByRole('tablist',{name:'工作台标签'}).getByLabel('未保存').count(),0);
  await page.getByRole('button',{name:`关闭标签 ${saved.name}`,exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('[data-workspace-tab]:not([hidden])')?.getAttribute('data-workspace-href')==='/stock-baskets');
  assert.equal(await page.getByRole('dialog').count(),0);
  assert.deepEqual(writes,[`/api/strategies/${F.strategy.id}/versions`]);assert.deepEqual(errors,[]);
 }finally{release();await browser.close();}
});

test('dialog edits survive tab changes; keyboard selection and close fallback stay accessible',async()=>{
 const {install}=require('./fixtures/research-workspace.cjs');
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:1440,height:900},reducedMotion:'reduce'});
  const {page,errors,requests}=await install(context,{handle:({p})=>p==='/api/stock-screening/industries'?[]:p==='/api/stock-screening/stocks'?{items:[],total:0,missing_market_cap:0}:undefined});
  const active=()=>page.locator('[data-workspace-tab]:not([hidden])');
  const tabs=()=>page.getByRole('tablist',{name:'工作台标签'}).getByRole('tab');
  await page.goto(`${base}/dashboard`);
  await active().locator('a[href="/stock-baskets"]').first().click();
  await active().getByRole('button',{name:'创建股票组合',exact:true}).click();
  await page.getByRole('dialog').getByRole('textbox',{name:'组合名称',exact:true}).fill('Keep basket dialog draft');
  await page.goBack();
  await page.waitForFunction(()=>document.querySelector('[data-workspace-tab]:not([hidden])')?.getAttribute('data-workspace-href')==='/dashboard');
  await page.getByRole('dialog').waitFor({state:'hidden'});
  assert.equal(await page.evaluate(()=>document.body.hasAttribute('data-scroll-locked')),false);
  await tabs().last().click();
  await active().getByRole('button',{name:'创建股票组合',exact:true}).click();
  assert.equal(await page.getByRole('dialog').getByRole('textbox',{name:'组合名称',exact:true}).inputValue(),'Keep basket dialog draft');
  await page.keyboard.press('Escape');await page.getByRole('dialog').waitFor({state:'hidden'});
  await tabs().last().press('Home');
  await page.waitForFunction(()=>document.activeElement?.getAttribute('role')==='tab'&&document.activeElement.getAttribute('aria-selected')==='true'&&document.querySelector('[data-workspace-tab]:not([hidden])')?.getAttribute('data-workspace-href')==='/dashboard');
  await page.getByRole('tab',{selected:true}).press('End');
  await page.waitForFunction(()=>document.querySelector('[data-workspace-tab]:not([hidden])')?.getAttribute('data-workspace-href')==='/stock-baskets');
  await page.getByRole('tab',{selected:true}).press('Delete');await page.getByRole('dialog').getByRole('button',{name:'确认继续',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('[data-workspace-tab]:not([hidden])')?.getAttribute('data-workspace-href')==='/dashboard');
  assert.equal(await tabs().count(),1);
  await page.getByRole('tab',{selected:true}).press('Delete');
  await page.waitForFunction(()=>document.querySelector('[data-workspace-tab]:not([hidden])')?.getAttribute('data-workspace-href')==='/');
  assert.equal(await tabs().count(),1);
  assert.equal(requests.filter(r=>r.method!=='GET'&&r.p!=='/api/research/browser-session').length,0);assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
