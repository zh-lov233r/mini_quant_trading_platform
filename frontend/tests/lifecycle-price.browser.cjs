const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {chromium}=require('playwright');
const F=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000';
const output=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/quant-lifecycle-price-qa';

// RZLT prices and decision points from the reviewed run; intervening candles are a fixed UI fixture.
const entry={close:9.17,support_resistance:{zone_key:'support',stop_price:8.4364,target_price:12.9355485291}};
const exit={close:1.4,support_resistance:{zone_key:'support',stop_price:8.4364,exit_stop_price:9.16458,exit_target_price:12.9355485291}};
const signals=[
 {id:F.id(801),symbol:'RZLT',signal:'BUY',ts:'2025-12-01T05:00:00Z',features:entry},
 {id:F.id(802),symbol:'RZLT',signal:'SELL',ts:'2025-12-11T05:00:00Z',features:exit},
];
const transactions=[
 {id:F.id(803),symbol:'RZLT',side:'BUY',qty:711.930343366591,price:9.16458,fee:.65245426,ts:'2025-12-02T05:00:00Z',meta:{signal_ts:signals[0].ts,entry_signal_features:entry}},
 {id:F.id(804),symbol:'RZLT',side:'SELL',qty:711.930343366591,price:1.45927,fee:.10388986,ts:'2025-12-12T05:00:00Z',meta:{signal_ts:signals[1].ts}},
];
const bars=Array.from({length:40},(_,i)=>{
 const date=new Date(Date.UTC(2025,10,i+3));if([0,6].includes(date.getUTCDay()))return null;
 const trade_date=date.toISOString().slice(0,10);
 if(trade_date==='2025-12-11')return {trade_date,open:1.225,high:1.61,low:1.07,close:1.4,volume:128724603};
 if(trade_date==='2025-12-12')return {trade_date,open:1.46,high:1.84,low:1.42,close:1.8,volume:30000000};
 return {trade_date,open:9.16,high:11.165,low:9,close:trade_date==='2025-12-10'?10.94:9.17,volume:1000000};
}).filter(Boolean);

test('lifecycle prices, missing daily risk path and phase ending are clear in both locales and viewport sizes',async()=>{
 fs.mkdirSync(output,{recursive:true});const browser=await chromium.launch({channel:'chrome',headless:true});
 try{for(const locale of ['zh-CN','en-US'])for(const width of [1440,390]){
  const context=await browser.newContext({viewport:{width,height:1000}});const errors=[];
  const instrument_id=width===1440?71:null;
  await context.addInitScript(locale=>{
   localStorage.setItem('quant-trading-system.locale',locale);window.lifecycleTicks=[];
   const draw=CanvasRenderingContext2D.prototype.fillText;
   CanvasRenderingContext2D.prototype.fillText=function(text,...rest){
    if(this.canvas.closest('[aria-label="生命周期蜡烛图"],[aria-label="Lifecycle candlestick chart"]')&&/^-?\d+\.\d+$/.test(String(text)))window.lifecycleTicks.push(Number(text));
    return draw.call(this,text,...rest);
   };
  },locale);
  await context.route('**/api/**',async route=>{
   assert.equal(route.request().method(),'GET');const url=new URL(route.request().url());let body;
   if(url.pathname.endsWith('/summary'))body={...F.fullRun,transaction_count:2,start_date:'2025-01-01',end_date:'2025-12-31'};
   else if(url.pathname.endsWith('/transactions'))body={items:transactions.map(t=>({...t,instrument_id})),total:2,next_cursor:null};
   else if(url.pathname.endsWith('/signals'))body={items:signals.map(s=>({...s,instrument_id})),total:2,next_cursor:null};
   else if(url.pathname.endsWith('/support-resistance')){
    assert.equal(url.searchParams.get('instrument_id'),instrument_id===null?null:'71');
    assert.equal(url.searchParams.get('symbol'),instrument_id===null?'RZLT':null);
    body={run_id:F.run.id,materialization:{id:F.id(805)},zone_versions:[],regime_intervals:[],events:[{id:F.id(806),instrument_id,symbol:instrument_id===null?'RZLT':'NEW',selected:false,event_date:'2025-12-10',event_type:'invalidation',zone_key:'support',payload:{reason:'zone_conflict',effective_to:'2025-12-09'}}]};
   }
   else if(url.pathname==='/api/market-data/candles')body={symbol:'RZLT',adjusted:true,start_date:url.searchParams.get('start_date'),end_date:url.searchParams.get('end_date'),bar_count:bars.length,bars};
   else body=F.response(url);
   await route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)});
  });
  const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));await page.goto(`${base}/backtests/${F.run.id}`);
  await page.getByRole('tab',{name:locale==='zh-CN'?'生命周期':'Lifecycles',exact:true}).click();
  await page.locator('tr[aria-expanded]').filter({hasText:'RZLT'}).click();
  const chart=page.getByRole('group',{name:locale==='zh-CN'?'生命周期蜡烛图':'Lifecycle candlestick chart',exact:true});
  await chart.locator('canvas').first().waitFor();await page.getByText(locale==='zh-CN'?/2025-12-10 阶段终止/:/2025-12-10 phase ended/).waitFor();
  await page.getByText(locale==='zh-CN'?/信号日收盘: 1.4/:/Signal-day close: 1.4/).waitFor();
  const text=await page.locator('body').innerText();for(const value of ['-88.80%','1.225','8.4364','9.1646','-84.08%'])assert(text.includes(value),value);
  await page.getByRole('status').filter({hasText:/Updating chart|正在更新图表|Loading support\/resistance|正在加载支撑/}).first().waitFor({state:'hidden'});
  await chart.scrollIntoViewIfNeeded();await page.mouse.move(1,1);await page.screenshot({path:`${output}/fixture-rzlt-${locale}-${width}.png`});
  const rect=await chart.boundingBox();assert(rect.x+rect.width<=width+1,'chart price axis fits the panel');
  const ticks=await page.evaluate(()=>window.lifecycleTicks);assert(ticks.length>0);assert(ticks.every(x=>x>=0),'no negative price ticks');assert.deepEqual(errors,[]);
  await context.close();
 }}finally{await browser.close();}
});

test('renamed and reused tickers separate saved events without querying ambiguous candles',async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try {
  const context=await browser.newContext({viewport:{width:1440,height:1000}});
  await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','en-US'));
  const pairs=[[71,'OLD','NEW'],[72,'OLD','OLD'],[null,'MULTI','MULTI'],[73,'EARLY','EARLY']];
  const fills=pairs.flatMap(([instrument_id,buy,sell],i)=>transactions.map((t,j)=>({
   ...t,id:F.id(900+2*i+j),instrument_id,symbol:j?sell:buy,
  })));
  const requests=[],candles=[],errors=[];
  let release;
  const delayed=new Promise(resolve=>{release=resolve;});
  await context.route('**/api/**',async route=>{
   const url=new URL(route.request().url()),query=url.searchParams;
   assert.equal(route.request().method(),'GET');
   let body;
   if(url.pathname.endsWith('/summary'))body={...F.fullRun,transaction_count:fills.length};
   else if(url.pathname.endsWith('/transactions'))body={items:fills,total:fills.length,next_cursor:null};
   else if(url.pathname.endsWith('/signals'))body={items:[],total:0,next_cursor:null};
   else if(url.pathname==='/api/market-data/candles'){
    candles.push(query.get('symbol'));
    const series=query.get('symbol')==='MULTI'?bars:[];
    body={symbol:query.get('symbol'),adjusted:true,start_date:query.get('start_date'),end_date:query.get('end_date'),bar_count:series.length,bars:series};
   } else if(url.pathname.endsWith('/support-resistance')){
    const id=query.get('instrument_id'),symbol=query.get('symbol');
    requests.push([id,symbol,query.get('start_date'),query.get('end_date')]);
    if(id==='72')await delayed;
    const ids=id?[Number(id)]:[74,75];
    body={run_id:F.run.id,materialization:{id:F.id(805),status:'completed'},zone_versions:[],regime_intervals:[],
     events:ids.map(identity=>({id:F.id(1000+identity),instrument_id:identity,symbol:symbol||'NEW',selected:false,
      event_date:'2025-12-10',event_type:'invalidation',zone_key:'support',payload:{reason:'evidence-'+identity,effective_to:'2025-12-09'}}))};
   } else body=F.response(url);
   await route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)});
  });
  const page=await context.newPage();page.setDefaultTimeout(6000);
  page.on('pageerror',e=>errors.push(e.message));
  await page.goto(`${base}/backtests/${F.run.id}`);
  const open=async label=>page.locator('tr[aria-expanded]').filter({hasText:label}).click();
  const evidence=page.getByText(/evidence-\d/);
  await open('id:71');
  await page.getByText(/evidence-71/).waitFor();
  await open('id:72');
  await page.getByText('Loading support/resistance zones...').waitFor();
  assert.equal(await evidence.count(),0);
  await open('id:71');
  await page.getByText(/evidence-71/).waitFor();
  const lateResponse=page.waitForResponse(r=>new URL(r.url()).searchParams.get('instrument_id')==='72');
  release();
  await (await lateResponse).finished();
  assert.match(await evidence.innerText(),/evidence-71/);
  await open('id:72');
  await page.getByText(/evidence-72/).waitFor();
  assert.equal(await evidence.count(),1);
  assert.deepEqual(candles,[]);
  await open('MULTI');
  await page.getByText(/Cannot confirm the security/).waitFor();
  assert.equal(await evidence.count(),0);
  assert.equal(await page.getByRole('group',{name:'Lifecycle candlestick chart'}).count(),0);
  await open('EARLY');
  await page.getByText('evidence-73',{exact:false}).waitFor();
  assert.deepEqual(requests,[['71',null,'2025-12-01','2025-12-12'],['72',null,'2025-12-01','2025-12-12'],
   [null,'MULTI',bars[0].trade_date,bars.at(-1).trade_date],['73',null,'2025-12-01','2025-12-12']]);
  assert.deepEqual(errors,[]);
 } finally { await browser.close(); }
});
