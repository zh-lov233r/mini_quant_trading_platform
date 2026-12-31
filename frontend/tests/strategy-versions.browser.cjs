/* Strategy-family acceptance against intercepted APIs; no runtime or broker mutations. */
const {chromium}=require('playwright');const assert=require('node:assert/strict');const fs=require('node:fs');
const f=require('./fixtures/terminal.cjs');const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3014',out=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/quant-strategy-versions-ui-qa';
let browser,page;
(async()=>{fs.mkdirSync(out,{recursive:true});browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});const context=await browser.newContext({viewport:{width:1440,height:1000},locale:'zh-CN'});await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','zh-CN'));const errors=[],writes=[];
let main=f.strategyId, token="a".repeat(64);
let versions=[{...f.strategy,parent_strategy_id:null,algorithm_revision:1,is_current:true,execution_unavailable_reason:null},{...f.strategy,id:f.id(501),version:2,parent_strategy_id:f.strategyId,algorithm_revision:2,is_current:false,execution_unavailable_reason:null,params:{...f.params,signal:{...f.params.signal,zscore_entry:2.5}}}];
await context.route('**/api/**',async route=>{const req=route.request(),u=new URL(req.url()),p=u.pathname,method=req.method();const headers={'content-type':'application/json','access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,OPTIONS'};if(method==='OPTIONS')return route.fulfill({status:204,headers});if(method!=='GET')writes.push(p);let body={};
if(p==='/api/research/browser-session'){writes.pop();body={csrf_token:'fixture'};}
else if(p==='/api/strategies/validate')body={valid:true,strategy_type:req.postDataJSON().strategy_type,normalized_params:req.postDataJSON().params};
else if(p.endsWith('/history')){
 const refs=[{kind:'branch',name:'main',strategy_id:main}];
 if(versions[2])refs.push({kind:'branch',name:'experiment',strategy_id:versions[2].id});
 body={versions,refs,events:[],current_id:versions.find(v=>v.is_current).id,verified_ids:versions.slice(0,2).map(v=>v.id),released_ids:[f.strategyId,main],preview_token:token,runs:[]};
}
else if(p.endsWith('/merge-preview')){
 const {ai}=req.postDataJSON();
 body={base_id:f.strategyId,source_id:versions[2].id,params:versions[1].params,fast_forward:false,ai_error:null,
  conflicts:[{path:'/signal/zscore_entry',base:2,ours:2.5,theirs:3,suggestion:ai?'theirs':null,reason:ai?'AI recommendation':null}]};
}
else if(p.endsWith('/merge')){
 assert.deepEqual(req.postDataJSON(),{branch:'experiment',base_id:f.strategyId,source_id:versions[2].id,choices:{'/signal/zscore_entry':'ours'},message:'保留主分支'});
 body={...versions[1],version:4,id:f.id(503),parent_strategy_id:main,is_current:false};versions.push(body);
}
else if(p.endsWith('/admit')){
 assert.equal(req.postDataJSON().expected_main_id,main);
 main=p.split('/').at(-2);body=versions[1];
}
else if(p.endsWith('/set-current')){
 assert.equal(req.headers()['x-research-csrf'],'fixture');assert.ok(req.headers()['idempotency-key']);
 if(req.postDataJSON().preview_token!==token)return route.fulfill({status:409,headers,body:JSON.stringify({detail:'publication_preview_changed'})});
 const target=p.split('/').at(-2);versions=versions.map(v=>({...v,is_current:v.id===target}));body=versions.find(v=>v.id===target);
}
else if(p.endsWith('/usage')){
 const target=versions.find(v=>v.id===p.split('/').at(-2));
 body={...f.strategyUsage(target),current_strategy_id:versions.find(v=>v.is_current).id,
  origin:{kind:'research',visibility:'visible',topic_id:f.topicId,topic_title:f.topic.title,plan_id:f.planId,plan_revision:1,href:'/research/'+f.topicId+'?tab=plan&plan_id='+f.planId},
  following_signal_plans:{total:2,enabled_count:1,paused_count:1,limit:null,items:[
   {id:f.id(510),name:'Morning scan fixture',enabled:true},{id:f.id(511),name:'Seasonal scan fixture',enabled:false}]}};
}
else if(p.endsWith('/versions'))body=versions;
else if(p==='/api/strategies/catalog')body=[
 {strategy_type:'mean_reversion',label:'Mean reversion',defaults:f.params,parameter_schema:{},algorithm_revision:2,required_features:[],history_length:20},
 {strategy_type:'support_resistance',label:'Support & resistance',defaults:{signal:{min_line_pivots:3}},parameter_schema:{},algorithm_revision:12,required_features:[],history_length:20},
];
else if(p==='/api/strategies/evidence')body={items:[{...f.evidence,source_match:'none',issues:[]}]};
else if(p==='/api/strategies/feature-support')body=f.response(u);
else if(p.endsWith('/runtime'))body={...versions[1],strategy_id:versions[1].id};
else if(p.startsWith('/api/strategies/'))body=versions.find(v=>v.id===p.split('/').at(-1));
else if(p==='/api/backtests')body=[];
else if(p==='/api/research/topics')body={items:[],total:0,limit:50,offset:0,owner_topic:null};
return route.fulfill({status:200,headers,body:JSON.stringify(body)});});
page=await context.newPage();page.setDefaultTimeout(12000);page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text());});
await page.goto(`${base}/strategies/${versions[1].id}`);const history=page.getByRole('region',{name:'策略版本历史',exact:true});await history.getByText('与来源版本比较',{exact:false}).click();const diff=history.locator('table');await diff.locator('th[title="signal.zscore_entry"]').waitFor();assert.equal(await diff.locator('tr').filter({has:page.locator('th[title="signal.zscore_entry"]')}).innerText(),'Z-score 入场阈值\t2\t2.5');
const child=history.locator('li').filter({has:page.getByRole('link',{name:'v2',exact:true})});const setCurrent=child.getByRole('button',{name:'设为当前',exact:true});
assert.equal(await setCurrent.count(),0);
await child.getByRole('button',{name:'合入 main'}).click();
const admission=page.getByRole('dialog',{name:'合入 main'});
await admission.getByLabel('操作说明').fill('确认审核');
await admission.getByRole('button',{name:'确认 · 合入 main'}).click();
await admission.getByRole('status').waitFor();
await admission.getByRole('button',{name:'关闭',exact:true}).last().click();
assert.deepEqual(writes.splice(0),[`/api/strategies/${versions[1].id}/admit`]);assert.equal(versions[0].is_current,true);
await setCurrent.click();
const impact=page.getByRole('dialog',{name:'切换当前版本',exact:true});
await impact.getByText('Morning scan fixture',{exact:false}).waitFor();
await impact.getByText('Seasonal scan fixture',{exact:false}).waitFor();
assert.deepEqual(writes,[]);
await impact.getByRole('button',{name:'取消',exact:true}).click();
await impact.waitFor({state:'hidden'});
assert.deepEqual(writes,[]);
await setCurrent.click();
await impact.getByLabel('发布或回退原因').fill('预览已过期');
token="b".repeat(64);
await impact.getByRole('button',{name:'确认设为当前',exact:true}).click();
await impact.getByRole('button',{name:'重试影响预览'}).click();
assert.equal(versions[0].is_current,true);assert.deepEqual(writes.splice(0),[`/api/strategies/${versions[1].id}/set-current`]);
await impact.getByLabel('发布或回退原因').fill('确认切换');
await impact.getByRole('button',{name:'确认设为当前',exact:true}).click();
await child.getByText('当前',{exact:true}).waitFor();assert.deepEqual(writes,[`/api/strategies/${versions[1].id}/set-current`]);assert.equal(versions[0].is_current,false);
for(const width of [1440,1024,390]){await page.setViewportSize({width,height:1000});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`version detail overflow ${width}`);await page.screenshot({path:`${out}/version-${width}.png`,fullPage:true});}
writes.splice(0);
versions.push({...versions[1],version:3,id:f.id(502),is_current:false,params:{...f.params,signal:{...f.params.signal,zscore_entry:3}}});
await history.getByRole('button',{name:'刷新',exact:true}).click();
await history.getByRole('button',{name:'合并分支'}).click();
const merge=page.getByRole('dialog',{name:'合并分支'});
await merge.getByRole('button',{name:'预览差异'}).click();
await merge.getByRole('button',{name:'请求 AI 建议'}).click();
await merge.getByText('AI recommendation').waitFor();
await merge.getByLabel('操作说明').fill('保留主分支');
const saveMerge=merge.getByRole('button',{name:'确认 · 合并分支'});
assert(await saveMerge.isDisabled());
await merge.getByRole('combobox',{name:'最终取值'}).click();
await page.getByRole('option',{name:/main/}).click();
await saveMerge.click();
await merge.getByRole('link',{name:/v4/}).waitFor();
assert.deepEqual(writes.map(path=>path.split('/').at(-1)),['merge-preview','merge-preview','merge']);
assert.equal(main,versions[1].id);assert.equal(versions[1].is_current,true);
await merge.getByRole('button',{name:'关闭',exact:true}).last().click();
versions[0]={...versions[0],strategy_type:'support_resistance',algorithm_revision:12,
 params:{...f.params,signal:{decay_half_life:60},risk:{max_holding_days:40,market_filter_symbol:'SPY'}}};
await page.goto(`${base}/strategies/${versions[0].id}/edit`);
const marketSwitch=page.getByRole('checkbox',{name:'启用大盘 200 日均线过滤'});
await marketSwitch.check();
assert.equal(await page.getByLabel('过滤基准代码').inputValue(),'SPY');
for(const name of ['衰减半衰期','最长持有交易日']){
 const input=page.getByRole('spinbutton',{name,exact:true});
 for(const [value,valid] of [['0',false],['1.5',false],['1',true]]){
  await input.fill(value);
  assert.equal(await input.evaluate(el=>el.validity.valid),valid,name+' '+value);
 }
}
versions[0]={...versions[0],strategy_type:'double_bottom',algorithm_revision:3,params:f.params};
await page.goto(`${base}/strategies/${versions[0].id}/edit`);
await page.getByRole('heading',{name:'双底形态参数'}).waitFor();
assert.equal(await marketSwitch.count(),0);
assert.equal(await page.getByLabel('过滤基准代码').count(),0);
versions[0]={...versions[0],strategy_type:'support_resistance',params:{...f.params,signal:{min_line_pivots:3,min_line_span_sessions:15}},
 algorithm_revision:null,execution_unavailable_reason:'algorithm_revision_unknown'};
await page.goto(`${base}/strategies/${versions[0].id}`);await page.getByRole('status').filter({hasText:'此版本的算法身份未知'}).waitFor();assert.equal(await page.getByRole('link',{name:'用它回测',exact:true}).count(),0);assert.equal(await page.getByText('这个策略还没有回测记录。你可以直接点上面的“用它回测”，把最近一次运行结果回挂到这里。',{exact:true}).count(),0);
writes.splice(0);
await history.getByRole('button',{name:'升级为同族草稿'}).click();
const upgrade=page.getByRole('dialog',{name:'升级为同族草稿'});
const saveUpgrade=upgrade.getByRole('button',{name:'确认 · 升级为同族草稿'});
await upgrade.getByRole('status').filter({hasText:'r12 已移除 signal.min_line_span_sessions'}).waitFor();
assert.deepEqual(JSON.parse(await upgrade.getByLabel('策略参数 JSON').inputValue()).signal,{min_line_pivots:3});
await upgrade.getByLabel('操作说明').fill('历史算法升级');
assert(await saveUpgrade.isDisabled());
await upgrade.getByRole('button',{name:'预览差异'}).click();
await upgrade.getByText('algorithm_revision',{exact:false}).waitFor();
await upgrade.getByRole('listitem').filter({hasText:'signal.min_line_span_sessions · 15 → 已移除'}).waitFor();
assert(await saveUpgrade.isEnabled());
await upgrade.getByLabel('策略参数 JSON').fill('{}');
assert(await saveUpgrade.isDisabled());
await upgrade.getByRole('button',{name:'取消'}).click();
assert.deepEqual(writes,['/api/strategies/validate']);
await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','en-US'));await page.goto(`${base}/strategies/${versions[1].id}`);await page.getByText('Compare with parent',{exact:false}).click();await page.getByRole('region',{name:'Strategy version history',exact:true}).waitFor();
await page.goto(`${base}/strategies/${versions[0].id}`);await page.getByRole('status').filter({hasText:'unknown algorithm identity'}).waitFor();assert.equal(await page.getByText('This strategy does not have any backtest records yet. Use the backtest action above and the latest run will show up here.',{exact:true}).count(),0);assert.deepEqual(errors.filter(e=>!e.includes('409')),[]);fs.writeFileSync(`${out}/result.json`,JSON.stringify({passed:true,widths:[1440,1024,390],locales:['zh-CN','en-US'],writes,consoleErrors:errors},null,2));console.log('Strategy version browser acceptance passed');await browser.close();
})().catch(async error=>{console.error(error);if(page){await page.screenshot({path:`${out}/failure.png`,fullPage:true}).catch(()=>{});fs.writeFileSync(`${out}/failure.txt`,await page.locator('body').innerText());}await browser?.close();process.exitCode=1;});
