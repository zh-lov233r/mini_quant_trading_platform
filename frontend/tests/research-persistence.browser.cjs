/* All API requests are fixtures; no database, model or backtest is touched. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {F,base,install}=require('./fixtures/research-workspace.cjs');

for(const locale of ['zh-CN','en-US'])test('adaptive persistence saves a narrow revision and freezes after approval · '+locale,async()=>{
 const zh=locale==='zh-CN',browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 const context=await browser.newContext({viewport:{width:1440,height:1000}});
 let revision=1,level='summary',approved=false;
 const original=structuredClone(F.plan.spec);
 const current=()=>({...F.plan,id:revision===1?F.planId:F.id(3981),revision,approved_at:approved?F.now:null,spec:{...original,persist_level:level}});
 const phase=()=>approved?'experiment':'approval';
 const summary=()=>({...F.summary,phase:phase(),guide:F.guideFor(phase()),budget:{...F.summary.budget,approved}});
 const {page,requests,errors}=await install(context,{locale,handle:({p,url,method,input})=>{
  if(method==='POST'&&p.endsWith('/persist-level')){
   assert.deepEqual(input,{persist_level:'full'});assert(p.endsWith(`/plans/${F.planId}/persist-level`));
   level=input.persist_level;revision++;return {plan_id:current().id,revision,status:'waiting_user'};
  }
  if(p===`/api/research/topics/${F.topicId}`){const value=F.response(url);return {...value,topic:{...value.topic,status:approved?'running':'waiting_user',current_plan_id:current().id},plan:{id:current().id,revision,approved_at:current().approved_at},summary:summary()};}
  if(p.endsWith('/panels/overview'))return {...F.response(url),topic:{...F.topic,status:approved?'running':'waiting_user',current_plan_id:current().id},plan:current(),summary:summary()};
  if(p.endsWith('/plans'))return {items:[current()],previous_approved:null,total:revision,limit:1,offset:0};
 }});
 try{
  await page.goto(`${base}/research/${F.topicId}?tab=plan`);
  const region=()=>page.getByRole('region',{name:zh?'结果保存级别':'Result persistence',exact:true}).first();
  const approval=page.getByRole('button',{name:zh?/^批准方案与预算 · v1$/:/^Approve plan and budget · v1$/});
  const mode=region().getByRole('combobox',{name:zh?'搜索方式':'Search mode'});
  await mode.selectOption('gpu');
  await region().getByRole('spinbutton',{name:zh?'最多入围':'Shortlist limit'}).waitFor();
  await approval.and(page.locator(':disabled')).waitFor({timeout:5000});
  await mode.selectOption('exact');
  const device=region().getByRole('combobox',{name:zh?'精确回测设备':'Exact execution'});
  assert.equal(await device.inputValue(),'auto');
  await device.selectOption('verify');
  assert.equal(await device.inputValue(),'verify');
  assert.equal(await region().getByRole('spinbutton',{name:zh?'最多入围':'Shortlist limit'}).count(),0);
  await mode.selectOption('manual');
  const chooser=region().getByRole('combobox',{name:zh?'结果保存级别':'Result persistence',exact:true});await chooser.waitFor();
  assert.match(await chooser.innerText(),/summary/);
  await chooser.click();await page.getByRole('option',{name:zh?'完整复盘（full）':'Full review (full)',exact:true}).click();
  await approval.and(page.locator(':disabled')).waitFor({timeout:5000});
  const saved=page.waitForResponse(response=>response.url().endsWith('/persist-level')&&response.request().method()==='POST');
  await region().getByRole('button',{name:zh?'保存为新方案版本':'Save a new plan revision',exact:true}).click();await saved;
  await page.waitForFunction(label=>[...document.querySelectorAll('section[aria-label] button')].some(button=>button.textContent===label&&button.disabled),zh?'保存为新方案版本':'Save a new plan revision');
  assert.equal(revision,2);assert.equal(level,'full');
  const {persist_level,...scope}=current().spec;assert.equal(persist_level,'full');assert.deepEqual(scope,original);
  assert.equal(requests.filter(request=>request.method==='POST'&&request.p.endsWith('/persist-level')).length,1);
  approved=true;await page.reload();await region().getByText(zh?'完整复盘（full）':'Full review (full)',{exact:true}).waitFor();
  assert.equal(await region().getByRole('combobox').count(),0);
  assert.equal(await region().getByRole('button').count(),0);
  assert.match(await region().innerText(),zh?/已批准.*冻结/:/approved revision.*frozen/);
  const writes=requests.filter(request=>request.method==='POST'&&!request.p.endsWith('/browser-session'));
  assert.equal(writes.length,1);assert.deepEqual(errors,[]);
 }finally{await context.close();await browser.close();}
});
