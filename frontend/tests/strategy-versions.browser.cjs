/* Strategy-family acceptance against intercepted APIs; no runtime or broker mutations. */
const {chromium}=require('playwright');const assert=require('node:assert/strict');const fs=require('node:fs');
const f=require('./fixtures/terminal.cjs');const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3014',out=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/quant-strategy-versions-ui-qa';
let browser,page;
(async()=>{fs.mkdirSync(out,{recursive:true});browser=await chromium.launch({channel:'chrome',headless:true});const context=await browser.newContext({viewport:{width:1440,height:1000},locale:'zh-CN'});await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','zh-CN'));const errors=[],writes=[];
let versions=[{...f.strategy,parent_strategy_id:null,algorithm_revision:1,is_current:true,execution_unavailable_reason:null},{...f.strategy,id:f.id(501),version:2,parent_strategy_id:f.strategyId,algorithm_revision:2,is_current:false,execution_unavailable_reason:null,params:{...f.params,signal:{...f.params.signal,zscore_entry:2.5}}}];
await context.route('**/api/**',async route=>{const req=route.request(),u=new URL(req.url()),p=u.pathname,method=req.method();const headers={'content-type':'application/json','access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,OPTIONS'};if(method==='OPTIONS')return route.fulfill({status:204,headers});if(method!=='GET')writes.push(p);let body={};
if(p.endsWith('/set-current')){const target=p.split('/').at(-2);versions=versions.map(v=>({...v,is_current:v.id===target}));body=versions.find(v=>v.id===target);}
else if(p.endsWith('/usage')){
 const target=versions.find(v=>v.id===p.split('/').at(-2));
 body={...f.strategyUsage(target),current_strategy_id:versions.find(v=>v.is_current).id,
  origin:{kind:'research',visibility:'visible',topic_id:f.topicId,topic_title:f.topic.title,plan_id:f.planId,plan_revision:1,href:'/research/'+f.topicId+'?tab=plan&plan_id='+f.planId},
  following_signal_plans:{total:2,enabled_count:1,paused_count:1,limit:null,items:[
   {id:f.id(510),name:'Morning scan fixture',enabled:true},{id:f.id(511),name:'Seasonal scan fixture',enabled:false}]}};
}
else if(p.endsWith('/versions'))body=versions;
else if(p==='/api/strategies/catalog')body=[{strategy_type:'mean_reversion',label:'Mean reversion',defaults:f.params,parameter_schema:{},algorithm_revision:2,required_features:[],history_length:20}];
else if(p==='/api/strategies/evidence')body={items:[{...f.evidence,source_match:'none',issues:[]}]};
else if(p.endsWith('/runtime'))body={...versions[1],strategy_id:versions[1].id};
else if(p.startsWith('/api/strategies/'))body=versions.find(v=>v.id===p.split('/').at(-1));
else if(p==='/api/backtests')body=[];
else if(p==='/api/research/topics')body={items:[],total:0,limit:50,offset:0,owner_topic:null};
return route.fulfill({status:200,headers,body:JSON.stringify(body)});});
page=await context.newPage();page.setDefaultTimeout(12000);page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text());});
await page.goto(`${base}/strategies/${versions[1].id}`);const history=page.getByRole('region',{name:'策略版本历史',exact:true});await history.getByText('与来源版本比较',{exact:false}).click();const diff=history.locator('table');await diff.locator('th[title="signal.zscore_entry"]').waitFor();assert.equal(await diff.locator('tr').filter({has:page.locator('th[title="signal.zscore_entry"]')}).innerText(),'Z-score 入场阈值\t2\t2.5');
const child=history.locator('li').filter({has:page.getByRole('link',{name:'v2',exact:true})});const setCurrent=child.getByRole('button',{name:'设为当前',exact:true});
await setCurrent.click();
const impact=page.getByRole('dialog',{name:'切换当前版本',exact:true});
await impact.getByText('Morning scan fixture',{exact:false}).waitFor();
await impact.getByText('Seasonal scan fixture',{exact:false}).waitFor();
assert.deepEqual(writes,[]);
await impact.getByRole('button',{name:'取消',exact:true}).click();
await impact.waitFor({state:'hidden'});
assert.deepEqual(writes,[]);
await setCurrent.click();
await impact.getByRole('button',{name:'确认设为当前',exact:true}).click();
await child.getByText('当前',{exact:true}).waitFor();assert.deepEqual(writes,[`/api/strategies/${versions[1].id}/set-current`]);assert.equal(versions[0].is_current,false);
for(const width of [1440,1024,390]){await page.setViewportSize({width,height:1000});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`version detail overflow ${width}`);await page.screenshot({path:`${out}/version-${width}.png`,fullPage:true});}
versions[0]={...versions[0],algorithm_revision:null,execution_unavailable_reason:'algorithm_revision_unknown'};await page.goto(`${base}/strategies/${versions[0].id}`);await page.getByRole('status').filter({hasText:'此版本的算法身份未知'}).waitFor();assert.equal(await page.getByRole('link',{name:'用它回测',exact:true}).count(),0);assert.equal(await page.getByText('这个策略还没有回测记录。你可以直接点上面的“用它回测”，把最近一次运行结果回挂到这里。',{exact:true}).count(),0);
await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','en-US'));await page.goto(`${base}/strategies/${versions[1].id}`);await page.getByText('Compare with parent',{exact:false}).click();await page.getByRole('region',{name:'Strategy version history',exact:true}).waitFor();
await page.goto(`${base}/strategies/${versions[0].id}`);await page.getByRole('status').filter({hasText:'unknown algorithm identity'}).waitFor();assert.equal(await page.getByText('This strategy does not have any backtest records yet. Use the backtest action above and the latest run will show up here.',{exact:true}).count(),0);assert.deepEqual(errors,[]);fs.writeFileSync(`${out}/result.json`,JSON.stringify({passed:true,widths:[1440,1024,390],locales:['zh-CN','en-US'],writes,consoleErrors:errors},null,2));console.log('Strategy version browser acceptance passed');await browser.close();
})().catch(async error=>{console.error(error);if(page){await page.screenshot({path:`${out}/failure.png`,fullPage:true}).catch(()=>{});fs.writeFileSync(`${out}/failure.txt`,await page.locator('body').innerText());}await browser?.close();process.exitCode=1;});
