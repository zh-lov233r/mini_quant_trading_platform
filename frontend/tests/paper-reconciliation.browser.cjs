/* All API traffic is mocked: this test cannot write to a broker or local database. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const F=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000';
test('Paper reconciliation preview/apply/error and bilingual responsive states',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{for(const locale of ['zh-CN','en-US']){
  const context=await browser.newContext({locale,reducedMotion:'reduce'});
  await context.addInitScript(v=>localStorage.setItem('quant-trading-system.locale',v),locale);
  const ledger={status:'unknown',pending_order_count:3,unresolved_intent_count:0,isolation_status:'blocked',warnings:[],changed_orders:[],position_differences:[]};
  const counts={pending:2,submitted:1,filled:3,rejected:1,expired:1};
  const workspace={...F.workspace,portfolios:F.workspace.portfolios.map(p=>({...p,latest_execution_status:'attention',latest_execution_counts:counts,latest_execution_errors:['Order rejected: buying power']}))};
  const requests=[];let fail=false;
  await context.route('**/api/**',async route=>{
   const req=route.request(),url=new URL(req.url());
   const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,OPTIONS','content-type':'application/json'};
   if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
   if(url.pathname.endsWith('/reconcile')){
    requests.push(req.postDataJSON());
    if(fail)return route.fulfill({status:502,headers,body:JSON.stringify({detail:'Broker unavailable'})});
    const applied=req.postDataJSON().apply;
    const result={...ledger,status:'ok',applied,last_success_at:'2026-10-06T01:00:00Z',changed_orders:[{order_id:'one',symbol:'RCKT',before:'accepted',after:'filled',filled_qty:10}],position_differences:[{symbol:'CHW',local_qty:20,broker_qty:0,qty_delta:-20}]};
    if(applied)Object.assign(ledger,result);
    return route.fulfill({status:200,headers,body:JSON.stringify(result)});
   }
   if(req.method()!=='GET')throw new Error('Unexpected mutation: '+url.pathname);
   const payload=url.pathname.endsWith('/workspace')&&url.pathname.includes('/paper-accounts/')?{...workspace,ledger_sync:ledger}:F.response(url);
   return route.fulfill({status:200,headers,body:JSON.stringify(payload)});
  });
  const page=await context.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error'&&!m.text().includes('502 (Bad Gateway)'))errors.push(m.text())});
  await page.goto(base+'/paper-trading');
  const section=page.getByRole('region',{name:locale==='zh-CN'?'本地账本对账':'Local ledger reconciliation'});
  await section.waitFor();
  await section.getByRole('button',{name:locale==='zh-CN'?'预览对账差异':'Preview reconciliation'}).click();
  await section.getByText(/RCKT: accepted/).waitFor();
  assert.deepEqual(requests,[{apply:false}]);
  await section.getByRole('button',{name:locale==='zh-CN'?'同步本地账本':'Synchronize local ledger'}).click();
  await section.getByText(locale==='zh-CN'?'账本已同步':'Ledger synchronized',{exact:true}).waitFor();
  assert.deepEqual(requests,[{apply:false},{apply:true}]);
  fail=true;
  await section.getByRole('button',{name:locale==='zh-CN'?'预览对账差异':'Preview reconciliation'}).click();
  await section.getByRole('alert').waitFor();
  await section.getByText(locale==='zh-CN'?'同步失败，已阻止新单':'Synchronization failed; new orders blocked',{exact:true}).waitFor();
  for(const width of [1440,390]){
   await page.setViewportSize({width,height:1000});
   await page.waitForFunction(()=>document.documentElement.scrollWidth<=innerWidth+1);
   await section.screenshot({path:`/tmp/paper-reconciliation-${locale}-${width}.png`});
  }
  await page.getByRole('button',{name:locale==='zh-CN'?'Portfolio 管理':'Portfolio Management',exact:true}).click();
  await page.getByText(locale==='zh-CN'?'待执行: 2 · 待确认: 1 · 成交: 3 · 失败: 1 · 过期: 1':'To execute: 2 · Awaiting confirmation: 1 · Filled: 3 · Failed: 1 · Expired: 1',{exact:true}).waitFor();
  await page.getByText('Order rejected: buying power',{exact:true}).waitFor();
  assert.deepEqual(errors,[]);await context.close();
 }}finally{await browser.close()}
});

test('restoring and changing paper accounts isolates submission consent and late reconciliation results',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try {
  const page=await browser.newPage({locale:'en-US',viewport:{width:1440,height:960}});
  page.setDefaultTimeout(11000);
  const a={...F.account,name:'Paper Alpha'},b={...F.account,name:'Paper Beta',id:F.id(510)};
  const accounts=[a,b],seen=[],errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.addInitScript(id=>{
    localStorage.setItem('quant-trading-system.locale','en-US');
    if(!sessionStorage.getItem('initialized')){
      localStorage.setItem('paper-trading:last-selected-account-id',id);
      sessionStorage.setItem('initialized','true');
    }
  },b.id);
  let release,started;
  const waiting=new Promise(resolve=>{release=resolve;});
  const pending=new Promise(resolve=>{started=resolve;});
  const ledger={status:'ok',pending_order_count:0,unresolved_intent_count:0,isolation_status:'clear',warnings:[],changed_orders:[],position_differences:[]};
  await page.route('**/api/**',async route=>{
    const req=route.request(),url=new URL(req.url()),p=url.pathname;
    const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,OPTIONS'};
    if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
    if(p==='/api/paper-accounts/'+a.id+'/reconcile'&&req.method()==='POST'){
      assert.deepEqual(req.postDataJSON(),{apply:false});
      started();await waiting;
      return route.fulfill({headers,json:{...ledger,applied:false,warnings:['Alpha warning']}});
    }
    if(req.method()!=='GET'){seen.push(p);return route.abort();}
    if(p==='/api/paper-accounts')return route.fulfill({headers,json:accounts});
    const account=accounts.find(item=>p==='/api/paper-accounts/'+item.id+'/workspace');
    if(account){
      const portfolio={...F.portfolio,name:account===a?'Alpha portfolio':'Beta portfolio',paper_account_id:account.id};
      const portfolios=[portfolio,{...portfolio,id:F.id(511),name:'Other portfolio'}];
      return route.fulfill({headers,json:{...F.workspace,account,portfolios,ledger_sync:ledger}});
    }
    return route.fulfill({headers,json:F.response(url)});
  });
  const button=name=>page.getByRole('button',{name});
  const check=page.getByRole('checkbox',{name:/Submit .* orders to Alpaca/});
  const select=async(from,to)=>{
    await button(new RegExp(from.name+'\\s*▾')).click();
    await page.getByRole('button',{name:to.name,exact:true}).click();
  };
  await page.goto(base+'/paper-trading');
  await button(/Paper Beta.*▾/).waitFor();
  await select(b,a);
  await page.getByText('Alpha portfolio',{exact:true}).first().waitFor();
  await check.first().check();await check.last().check();
  await button('Run Multi').click();
  const dialog=page.getByRole('dialog');
  await dialog.getByText(/Paper Alpha.*Alpha portfolio/).waitFor();
  await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});
  await page.getByRole('combobox').filter({hasText:'Alpha portfolio'}).click();
  await page.getByRole('option',{name:/Other portfolio/}).click();
  assert.equal(await check.first().isChecked(),false);
  assert.equal(await check.last().isChecked(),false);
  await check.first().check();await check.last().check();
  await button('Preview reconciliation').click();
  await pending;
  await select(a,b);
  await page.getByText('Beta portfolio',{exact:true}).first().waitFor();
  const settled=page.waitForResponse(r=>r.url().endsWith('/reconcile'));
  release();await settled;
  assert.equal(await check.first().isChecked(),false);
  assert.equal(await check.last().isChecked(),false);
  assert.equal(await page.getByText('Alpha warning').count(),0);
  await page.reload();
  await button(/Paper Beta.*▾/).waitFor();
  assert.deepEqual(seen,[]);assert.deepEqual(errors,[]);
 } finally {await browser.close();}
});
