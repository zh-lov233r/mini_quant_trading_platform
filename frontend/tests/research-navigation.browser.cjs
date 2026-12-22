/* API fixtures only: navigation/search must not submit research, model or trading work. */
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs');
const {chromium}=require('playwright'),F=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000',out=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/research-navigation-qa';
for(const locale of ['zh-CN','en-US'])test(`context filters, removal, project tree and details: ${locale}`,async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try{
  const zh=locale==='zh-CN',context=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
  await context.addInitScript(value=>localStorage.setItem('quant-trading-system.locale',value),locale);
  const second={...F.project,id:F.id(1600),name:'Second project',navigation_title:'Second project progress'};
  let firstTitle='First project progress';
  const objects=Array.from({length:26},(_,i)=>({reference:{kind:'strategy',id:F.id(1700+i)},title:`Filter candidate ${String(i).padStart(2,'0')}`,strategy_type:i%2?'mean_reversion':'support_resistance',version:i<20?1:2,status:'ready',summary:{},created_at:`2026-10-${String(i%9+1).padStart(2,'0')}T12:00:00Z`}));
  const old={reference:{kind:'document',id:F.id(1790),revision:1},title:'Old document',version:1,status:'ready',summary:{}};
  const file={reference:{kind:'file',id:F.id(1791)},title:'Attached notes.txt',status:'ready',summary:{}};
  let saved=[objects[0],old,file],revision=1,failNext=false;const writes=[],queries=[],errors=[];
  await context.route('**/api/**',async route=>{
   const req=route.request(),url=new URL(req.url()),p=url.pathname,method=req.method();
   const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,X-Research-CSRF,Idempotency-Key','access-control-allow-methods':'GET,POST,PUT,OPTIONS','content-type':'application/json'};
   if(method==='OPTIONS')return route.fulfill({status:204,headers});
   if(p.endsWith('/events'))return route.fulfill({headers:{...headers,'content-type':'text/event-stream'},body:': fixture\n\n'});
   let body;
   if(p==='/api/research/context/objects'){
    queries.push(Object.fromEntries(url.searchParams));const kind=url.searchParams.get('kind'),selected=JSON.parse(url.searchParams.get('selected')||'[]'),selection=url.searchParams.get('selection');
    const matched=(kind==='strategy'?objects:[]).filter(item=>(!url.searchParams.get('q')||item.title.includes(url.searchParams.get('q')))&&(!url.searchParams.get('strategy_type')||item.strategy_type===url.searchParams.get('strategy_type'))&&(!url.searchParams.get('version')||item.version===Number(url.searchParams.get('version')))&&(!url.searchParams.get('created_from')||new Date(item.created_at)>=new Date(url.searchParams.get('created_from')))&&(!url.searchParams.get('created_before')||new Date(item.created_at)<new Date(url.searchParams.get('created_before')))&&(selection==='all'||!selection||(selected.some(ref=>ref.id===item.reference.id)===(selection==='added'))));
    const offset=Number(url.searchParams.get('offset'));body={items:matched.slice(offset,offset+20),total:matched.length,offset,limit:20};
   }else if(p===`/api/research/context/topic/${F.topic.id}`){
    if(method==='PUT'){
     const input=req.postDataJSON();writes.push({p,input,key:req.headers()['idempotency-key']});assert.equal(input.revision,revision);
     if(failNext){failNext=false;return route.fulfill({status:503,headers,body:JSON.stringify({detail:'Removal fixture failed'})});}
     saved=input.references.map(ref=>[...objects,old,file].find(item=>JSON.stringify(item.reference)===JSON.stringify(ref)));assert(saved.every(Boolean));revision++;
    }
    body={scope_kind:'topic',scope_id:F.topic.id,revision,items:saved,documents:[]};
   }else if(p==='/api/research/projects'){const list=[{...F.project,navigation_title:firstTitle},second,...Array.from({length:28},(_,i)=>({...F.project,id:F.id(1800+i),name:`Project ${i+3}`,navigation_title:'A long project progress title / 很长的项目进展标题 '.repeat(3)}))],offset=Number(url.searchParams.get('offset')||0);body={items:list.slice(offset,offset+20),total:list.length,offset,limit:20};}
   else if(p===`/api/research/projects/${second.id}`)body={project:second,overview:F.projectOverview,current_summary:null,counts:{},previews:{attention:[],progressing:[],conclusions:[]}};
   else if(p.startsWith(`/api/research/projects/${second.id}/`))body={items:[],total:0,offset:0,limit:20};
   else if(p==='/api/research/topics'&&url.searchParams.get('project_id')===second.id)body={items:[],total:0,offset:0,limit:20};
   else if(p.endsWith('/read'))body={reference:req.postDataJSON().reference,content:'Read-only fixture'};
   else {if(method!=='GET'&&p!=='/api/research/browser-session')writes.push({p});body=F.response(url);}
   return route.fulfill({headers,body:JSON.stringify(body)});
  });
  const page=await context.newPage();page.setDefaultTimeout(15000);page.on('pageerror',e=>errors.push(e.message));
  await page.goto(`${base}/research/${F.topic.id}`);
  const active=()=>page.locator('[data-workspace-tab]:not([hidden])'),appTabs=()=>page.getByRole('tablist',{name:zh?'工作台标签':'Workspace tabs',exact:true}),projects=()=>active().getByRole('navigation',{name:zh?'项目与研究':'Projects and research',exact:true});
  const composer=active().locator('textarea').first();await composer.fill('Keep this unsent question');const originalUrl=page.url();
  const secondBranch=projects().getByRole('button',{name:/Second project progress/});await secondBranch.click();assert.equal(page.url(),originalUrl);assert.equal(await composer.inputValue(),'Keep this unsent question');assert.equal(await appTabs().getByRole('tab').count(),1);
  await secondBranch.press('Enter');assert.equal(await secondBranch.getAttribute('aria-expanded'),'false');await projects().getByRole('button',{name:/First project progress/}).waitFor();
  firstTitle='Updated project conclusion';await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));await projects().getByRole('button',{name:/Updated project conclusion/}).waitFor();assert.equal(await active().getByRole('link',{name:zh?'项目概览':'Project overview',exact:true}).count(),0);assert.equal(await composer.inputValue(),'Keep this unsent question');
  const show=()=>page.getByRole('button',{name:zh?'显示详情':'Show details',exact:true});await show().click();await page.getByRole('button',{name:zh?'隐藏详情':'Hide details',exact:true}).waitFor();assert(page.url().includes('tab=overview'));
  await active().getByRole('button',{name:zh?'方案':'Plan',exact:true}).first().click();await page.getByRole('button',{name:zh?'隐藏详情':'Hide details',exact:true}).click();await show().click();assert(page.url().includes('tab=plan'));
  const launch=()=>page.getByRole('button',{name:zh?'＋ 添加上下文':'＋ Add context',exact:true});await launch().click();
  const dialog=()=>page.getByRole('dialog'),results=()=>dialog().getByRole('list',{name:zh?'搜索参考材料':'Search reference materials',exact:true}),added=()=>dialog().getByRole('list',{name:zh?'已添加上下文':'Added context',exact:true});
  await added().getByText('Old document',{exact:false}).waitFor();assert(!page.url().includes('tab='));
  await show().click();await dialog().waitFor({state:'hidden'});assert(page.url().includes('tab=plan'));
  await launch().click();await results().getByText(objects[0].title,{exact:true}).waitFor();
  failNext=true;await added().getByRole('button',{name:zh?'移除 Attached notes.txt':'Remove Attached notes.txt',exact:true}).click();await dialog().getByRole('alert').filter({hasText:'Removal fixture failed'}).waitFor();assert(saved.some(x=>x===file));await added().getByText('Attached notes.txt',{exact:false}).waitFor();
  await dialog().getByRole('button',{name:zh?'重试':'Retry',exact:true}).click();await page.waitForFunction(label=>!document.querySelector('[role=dialog]')?.textContent.includes(label),'Attached notes.txt');assert.equal(writes[0].key,writes[1].key);assert(saved.some(x=>x===old));
  await dialog().getByText(zh?'更多筛选':'More filters',{exact:true}).click();
  const version=dialog().getByRole('spinbutton',{name:zh?'版本号':'Version number',exact:true});await version.fill('2');await results().getByText(objects[20].title,{exact:true}).waitFor();assert.equal(await results().getByRole('listitem').count(),6);
  await dialog().getByRole('combobox',{name:zh?'策略类别':'Strategy category',exact:true}).click();await page.getByRole('option',{name:zh?'均值回归':'Mean Reversion',exact:true}).click();await page.waitForFunction(()=>document.querySelector('[role=dialog] ul[aria-label="搜索参考材料"]')?.children.length===3||document.querySelector('[role=dialog] ul[aria-label="Search reference materials"]')?.children.length===3);
  fs.mkdirSync(out,{recursive:true});await page.screenshot({path:`${out}/selected-filters-${locale}.png`});
  await dialog().getByLabel(zh?'创建日期从':'Created from',{exact:true}).fill('2026-10-01');await dialog().getByLabel(zh?'创建日期至':'Created through',{exact:true}).fill('2026-10-08');
  await page.waitForResponse(r=>r.url().includes('created_before='));assert(queries.at(-1).version==='2');
  await dialog().getByRole('button',{name:zh?'清空筛选':'Clear filters',exact:true}).click();await results().getByText(objects[0].title,{exact:true}).waitFor();
  await dialog().getByRole('combobox',{name:zh?'添加状态':'Added status',exact:true}).click();await page.getByRole('option',{name:zh?'已添加':'Added',exact:true}).click();await page.waitForFunction(()=>[...document.querySelectorAll('[role=dialog] ul')].find(x=>/^(搜索参考材料|Search reference materials)$/.test(x.getAttribute('aria-label')))?.children.length===1);
  await results().getByRole('button',{name:zh?'移除':'Remove',exact:true}).click();await results().getByRole('listitem').waitFor({state:'hidden'});assert.equal(saved.length,1);assert.equal(saved[0].reference.revision,1);
  fs.mkdirSync(out,{recursive:true});for(const width of [1440,1024,390]){await page.setViewportSize({width,height:1000});await page.waitForFunction(()=>document.documentElement.scrollWidth<=innerWidth+1);await page.screenshot({path:`${out}/filters-${locale}-${width}.png`});}
  await page.keyboard.press('Escape');await dialog().waitFor({state:'hidden'});await page.getByRole('button',{name:zh?'打开导航':'Open navigation',exact:true}).click();await page.getByRole('dialog').getByRole('button',{name:/Second project progress/}).click();assert.equal(await composer.inputValue(),'Keep this unsent question');assert.equal(page.url(),originalUrl);assert.deepEqual(await page.evaluate(()=>{const ids=[...document.querySelectorAll('[id]')].map(x=>x.id);return ids.filter((id,i)=>ids.indexOf(id)!==i);}),[]);await page.keyboard.press('Escape');await page.getByRole('dialog').waitFor({state:'hidden'});await page.setViewportSize({width:1440,height:1000});assert.equal(await composer.inputValue(),'Keep this unsent question');assert.equal(await appTabs().getByRole('tab').count(),1);assert(writes.every(x=>x.p===`/api/research/context/topic/${F.topic.id}`));assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
