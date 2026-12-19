const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs');
const {chromium}=require('playwright'),F=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000',out=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/research-organization-qa';
for(const locale of ['zh-CN','en-US'])test(`research organization and lazy panels: ${locale}`,async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try{
  const zh=locale==='zh-CN',context=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
  await context.addInitScript(value=>localStorage.setItem('quant-trading-system.locale',value),locale);
  const second={...F.project,id:F.id(2800),name:'Second project',navigation_title:'Second progress'};
  const entries=Array.from({length:25},(_,i)=>({entry_id:`topic:${F.id(2900+i)}`,topic_id:F.id(2900+i),draft_id:null,project_id:F.project.id,kind:'topic',title:`Research ${String(i).padStart(2,'0')}`,stage:'planning',notice:i===2?'concluded':i===3?'cancelled':i%2?'awaiting_approval':'ai_working',ai_state:'idle',needs_attention:!!(i%2),progressing:!(i%2),last_activity_at:F.now}));
  const current={...entries[0],entry_id:`topic:${F.topic.id}`,topic_id:F.topic.id,title:F.topic.title};entries[0]=current;
  const gets=[],writes=[],errors=[];let fail=false;
  await context.route('**/api/**',async route=>{
   const req=route.request(),url=new URL(req.url()),p=url.pathname;
   const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,X-Research-CSRF,Idempotency-Key','content-type':'application/json'};
   if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
   if(req.method()!=='GET'&&p!=='/api/research/browser-session')writes.push(p);
   gets.push(p);
   if(p.endsWith('/events'))return route.fulfill({headers:{...headers,'content-type':'text/event-stream'},body:': fixture\n\n'});
   if(p===`/api/research/topics/${F.topic.id}`&&fail)return route.fulfill({status:413,headers,body:JSON.stringify({detail:{error_code:'response_too_large',message:'Use a smaller page or a specific evidence resource.'}})});
   let body;
   if(p==='/api/research/projects')body={items:[F.project,second],total:2,offset:0,limit:20};
   else if(p===`/api/research/projects/${second.id}`)body={project:second,overview:F.projectOverview,current_summary:null,counts:{},previews:{attention:[],progressing:[],conclusions:[]}};
   else if(p.endsWith('/research')&&p.startsWith('/api/research/projects/')){
    let list=p.includes(second.id)?[]:entries;
    const ids=url.searchParams.getAll('entry_ids'),q=url.searchParams.get('q')||'',view=url.searchParams.get('view')||'all',offset=Number(url.searchParams.get('offset')||0);
    list=list.filter(item=>ids.length?ids.includes(item.entry_id):item.title.includes(q)&&(view==='all'||view==='attention'&&item.needs_attention||view==='running'&&item.progressing));
    const limit=Number(url.searchParams.get('limit')||20);body={items:list.slice(offset,offset+limit),total:list.length,offset,limit};
   }else body=F.response(url);
   return route.fulfill({headers,body:JSON.stringify(body)});
  });
  const page=await context.newPage();page.setDefaultTimeout(12000);page.on('pageerror',error=>errors.push(error.message));
  await page.goto(`${base}/research/${F.topic.id}`);
  const active=()=>page.locator('[data-workspace-tab]:not([hidden])');
  const nav=()=>active().getByRole('navigation',{name:zh?'项目与研究':'Projects and research',exact:true});
  await active().locator('textarea').first().fill('Keep main input');
  await nav().locator('[data-research-entry]').first().waitFor();
  assert.equal(await nav().locator('[data-research-entry]').count(),5);
  assert.equal(await nav().locator('[data-research-status=concluded]').getAttribute('data-tone'),'success');
  assert.equal(await nav().locator('[data-research-status=cancelled]').getAttribute('data-tone'),'warning');
  for(const key of ['Home','ArrowLeft','ArrowLeft','ArrowLeft','ArrowLeft','ArrowLeft','ArrowLeft','Home','End']){
   await page.getByRole('separator').first().press(key);
   await page.waitForFunction(()=>{const nav=document.querySelector('[data-workspace-tab]:not([hidden]) nav[aria-label]');const tab=nav?.querySelector('[role=tab]');return tab&&Math.abs(tab.getBoundingClientRect().width-tab.parentElement.clientWidth)<2;});
   assert.equal(await nav().getByRole('tab').first().locator('strong').evaluate(node=>getComputedStyle(node).whiteSpace),'nowrap');
  }
  assert.equal(gets.filter(p=>p.includes('/panels/')).length,0);
  assert.equal(gets.filter(p=>p===`/api/research/topics/${F.topic.id}`).length,1);
  await page.screenshot({path:(fs.mkdirSync(out,{recursive:true}),`${out}/after-workspace-${locale}.png`)});
  const before=page.url();await nav().getByRole('tab',{name:/Second progress/}).click();
  assert.equal(page.url(),before);assert.equal(await active().locator('textarea').first().inputValue(),'Keep main input');
  await nav().getByRole('button',{name:zh?'定位当前研究':'Locate current research',exact:true}).click();
  await nav().locator('[data-research-entry]').first().waitFor();
  await nav().getByRole('textbox',{name:zh?'搜索当前项目研究':'Search research in this project'}).fill('Research 24');
  await nav().locator('[data-research-entry]').filter({hasText:'Research 24'}).waitFor();
  assert.equal(await nav().locator('[data-research-entry]').count(),1);
  await nav().getByText(zh?'当前研究（不计入筛选结果）':'Current research (outside results)',{exact:true}).waitFor();
  await nav().getByRole('textbox',{name:zh?'搜索当前项目研究':'Search research in this project'}).fill('');
  await page.waitForFunction(()=>document.querySelectorAll('[data-workspace-tab]:not([hidden]) [data-research-entry]').length===5);
  assert.equal(await nav().getByRole('combobox').count(),0);
  assert.equal(await nav().getByRole('button',{name:zh?'下一页':'Next',exact:true}).count(),0);
  assert.equal(await nav().getByRole('link',{name:zh?'项目概览':'Project overview',exact:true}).count(),0);
  assert.equal(await nav().locator('[data-research-entry] [data-research-status]').count(),5);
  await nav().getByRole('button',{name:zh?'全部项目':'All projects',exact:true}).click();
  await page.getByRole('button',{name:/Second progress Second project/}).click();assert.equal(page.url(),before);
  await nav().getByRole('button',{name:zh?'定位当前研究':'Locate current research',exact:true}).click();assert.equal(await nav().locator('[data-research-entry]').count(),5);
  await page.getByRole('button',{name:zh?'显示详情':'Show details',exact:true}).click();
  await active().getByRole('button',{name:zh?'方案':'Plan',exact:true}).first().click();
  const feedback=active().locator('aside textarea');await feedback.fill('Keep revision feedback');
  await page.getByRole('button',{name:zh?'隐藏详情':'Hide details',exact:true}).click();
  await page.getByRole('button',{name:zh?'显示详情':'Show details',exact:true}).click();assert.equal(await feedback.inputValue(),'Keep revision feedback');
  for(const width of [1024,390,1920,2560,1440]){
   await page.setViewportSize({width,height:width===1920?650:1000});
   await page.waitForFunction(()=>document.documentElement.scrollWidth<=innerWidth+1);
   await page.screenshot({path:`${out}/after-detail-${locale}-${width}.png`});
  }
  assert.equal(await feedback.inputValue(),'Keep revision feedback');
  await page.getByRole('button',{name:zh?'隐藏详情':'Hide details',exact:true}).click();
  await page.getByRole('button',{name:zh?'已打开页面（1）':'Open pages (1)',exact:true}).click();
  await page.getByRole('textbox',{name:zh?'搜索已打开页面':'Search open pages'}).fill(F.topic.title.slice(0,4));
  await page.getByRole('button',{name:new RegExp('✓ '+F.topic.title.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'))}).click();
  assert.equal(await active().locator('textarea').first().inputValue(),'Keep main input');
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
  fail=true;await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));await active().locator('main').getByRole('alert').first().waitFor();assert.equal(await page.getByRole('tablist',{name:zh?'工作台标签':'Workspace tabs'}).locator('[data-research-status]').count(),1,'failed refresh retains status');const errorPage=await context.newPage();await errorPage.goto(`${base}/research/${F.topic.id}`);
  await errorPage.locator('main').getByRole('alert').waitFor();assert.equal(await errorPage.getByRole('tablist',{name:zh?'工作台标签':'Workspace tabs'}).locator('[data-research-status]').count(),0,'unknown state has no dot');assert.equal(await errorPage.locator('main').getByText(zh?'正在加载研究…':'Loading research…',{exact:true}).count(),0);
  fail=false;await errorPage.getByRole('button',{name:zh?'重新加载':'Reload',exact:true}).click();await errorPage.getByRole('button',{name:zh?'＋ 添加上下文':'＋ Add context',exact:true}).waitFor();
 }finally{await browser.close();}
});

test('many restored tabs remain searchable and lazy in a short mobile window',async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});try{
  const context=await browser.newContext({viewport:{width:390,height:600},reducedMotion:'reduce'}),reads=[],errors=[];
  const tabs=Array.from({length:36},(_,i)=>({id:`saved-${i}`,href:`/research/${i?F.id(3100+i):F.topic.id}`,title:`Long research ${i} — a stable project identity and a meaningful research summary`}));
  await context.addInitScript(tabs=>{localStorage.setItem('quant-trading-system.locale','en-US');sessionStorage.setItem('quant.workspace.tabs.v1',JSON.stringify({tabs,activeId:tabs[0].id}));},tabs);
  await context.route('**/api/**',route=>{
   const url=new URL(route.request().url()),p=url.pathname,headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,X-Research-CSRF','content-type':'application/json'};
   if(route.request().method()==='OPTIONS')return route.fulfill({status:204,headers});
   if(p.endsWith('/events'))return route.fulfill({headers:{...headers,'content-type':'text/event-stream'},body:': fixture\n\n'});
   if(/^\/api\/research\/topics\/[^/]+$/.test(p)){reads.push(p);const item=tabs.find(tab=>tab.href===p.replace('/api/research/topics','/research'));const data=F.response(new URL(base+`/api/research/topics/${F.topic.id}`));return route.fulfill({headers,body:JSON.stringify({...data,topic:{...data.topic,id:p.split('/').at(-1),title:item.title}})});}
   return route.fulfill({headers,body:JSON.stringify(F.response(url))});
  });
  const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));await page.goto(base+tabs[0].href);
  const menu=page.getByRole('button',{name:'Open pages (36)',exact:true});await menu.waitFor();assert.equal(new Set(reads).size,1);
  await menu.click();const dialog=page.getByRole('dialog');await dialog.getByRole('textbox',{name:'Search open pages'}).fill('Long research 35');
  await dialog.getByRole('button',{name:tabs[35].title,exact:true}).click();await page.getByRole('heading',{name:tabs[35].title,exact:true}).waitFor();assert.equal(new Set(reads).size,2);
  await page.waitForFunction(()=>document.documentElement.scrollWidth<=innerWidth+1);
  await page.screenshot({path:`${out}/many-tabs-390.png`});assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
