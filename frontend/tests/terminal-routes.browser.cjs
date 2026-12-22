/* Every API call is intercepted; fixtures never contact a broker or backend. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const F=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000';
const output=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/quant-terminal-ui-qa';
const dynamic={
 '/research/[topicId]':`/research/${F.topic.id}?tab=discussion`,
 '/research/projects/[projectId]':`/research/projects/${F.project.id}`,
 '/research/experiments/[experimentId]':`/research/experiments/${F.experiment.id}`,
 '/strategies/[strategyId]':`/strategies/${F.strategy.id}`,
 '/strategies/[strategyId]/edit':`/strategies/${F.strategy.id}/edit`,
 '/backtests/[runId]':`/backtests/${F.run.id}`,
 '/paper-trading/portfolios/[portfolioId]':`/paper-trading/portfolios/${F.portfolio.id}?accountId=${F.account.id}`,
 '/signals/reports/[reportId]':`/signals/reports/${F.report.id}`,
 '/404':'/this-page-does-not-exist',
};
function files(dir){return fs.readdirSync(dir,{withFileTypes:true}).flatMap(e=>e.isDirectory()?files(path.join(dir,e.name)):[path.join(dir,e.name)]);}
const pages=path.resolve(__dirname,'../src/pages');
const routes=files(pages).filter(p=>p.endsWith('.tsx')&&!path.basename(p).startsWith('_')).map(p=>'/'+path.relative(pages,p).split(path.sep).join('/').replace(/\.tsx$/,'').replace(/(^|\/)index$/,'')).sort();
test('all Pages Router routes: bilingual terminal layout at 1440, 1024 and 390',async()=>{
 fs.mkdirSync(output,{recursive:true});const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});const records=[],failures=[];
 try{for(const locale of ['zh-CN','en-US']){
  const context=await browser.newContext({reducedMotion:'reduce',locale});await context.addInitScript(v=>localStorage.setItem('quant-trading-system.locale',v),locale);
  let errors=[],unexpected=[];await context.route('**/api/**',async route=>{const req=route.request(),url=new URL(req.url());const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,PATCH,DELETE,OPTIONS','content-type':'application/json'};
   if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
   if(url.pathname.endsWith('/chat/events'))return route.fulfill({status:200,headers:{...headers,'content-type':'text/event-stream'},body:': fixture\n\n'});
   if(req.method()!=='GET'&&url.pathname!=='/api/research/browser-session'){unexpected.push(req.method()+' '+url.pathname);return route.fulfill({status:400,headers,body:'{}'});}
   try{return await route.fulfill({status:200,headers,body:JSON.stringify(F.response(url))});}catch(e){unexpected.push(e.message);return route.fulfill({status:500,headers,body:JSON.stringify({detail:e.message})});}
  });
  const page=await context.newPage();page.setDefaultTimeout(15000);page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error'&&!m.text().includes('404'))errors.push(m.text());});
  for(const route of routes){assert(!route.includes('[')||dynamic[route],`Missing dynamic route fixture: ${route}`);
   errors=[];unexpected=[];
   await page.setViewportSize({width:1440,height:1000});
   await page.goto(base+(dynamic[route]||route));
   await page.waitForLoadState('networkidle');
   for(const [width,height] of [[1440,1000],[1024,700],[390,1000],[320,568],[667,375]]){
    await page.setViewportSize({width,height});
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
    if(route==='/research/[topicId]'){
     const composer=page.locator('main form textarea:visible').first();
     assert(await composer.evaluate(el=>{
      for(let parent=el.parentElement;parent;parent=parent.parentElement){
       if(['hidden','clip'].includes(getComputedStyle(parent).overflowY)&&parent.scrollHeight>parent.clientHeight+1)return false;
      }
      return true;
     }),locale+' '+width+'px research composer is clipped');
     await composer.scrollIntoViewIfNeeded();
     assert(await composer.evaluate(el=>{
      const r=el.getBoundingClientRect();
      return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===el;
     }),locale+' '+width+'px research input is obscured');
    }
    // Exercise the real mobile controls. Closed details can retain desktop geometry after a resize.
    const settings=page.locator('main details[class*="settingsMenu"]:visible').first();
    const openSettings=width===390&&await settings.count()&&!(await settings.evaluate(el=>el.open));
    if(openSettings){
     await settings.locator('summary').first().click();
     await page.waitForFunction(()=>[...document.querySelectorAll('main details[open] input[type=number]')].some(el=>el.checkVisibility()&&el.getBoundingClientRect().height>=43.5));
    }
    const slug=(route==='/'?'home':route.slice(1)).replace(/[^a-z0-9-]/gi,'_');const screenshot=`${slug}-${locale}-${width}.png`;
    const layout=await page.evaluate(()=>({overflow:document.documentElement.scrollWidth>innerWidth+1,heading:document.querySelector('h1')?.textContent,background:getComputedStyle(document.body).backgroundColor,smallControls:innerWidth===390?[...document.querySelectorAll('button,[role=combobox],input:not([type=checkbox]):not([type=radio])')].filter(el=>{const r=el.getBoundingClientRect();return el.checkVisibility()&&r.height>0&&r.height<43.5;}).map(el=>[el.tagName,el.textContent?.slice(0,50),el.getBoundingClientRect().height]):[],fonts:[...document.querySelectorAll('h1')].map(el=>getComputedStyle(el).fontSize),overflowElements:[...document.querySelectorAll('main *')].filter(el=>{const r=el.getBoundingClientRect();return r.right>innerWidth+1&&r.width>0&&!el.closest('[class*="tableScroll"],[class*="scroll"],[class*="Scroll"]');}).slice(0,6).map(el=>[el.tagName,el.className])}));
    if(openSettings)await settings.locator('summary').first().click();
    await page.screenshot({path:path.join(output,screenshot),fullPage:true});
    const record={route,resolved:page.url().replace(base,''),locale,width,height,...layout,errors:[...new Set(errors)],unexpected:[...new Set(unexpected)],screenshot};records.push(record);
    if(layout.overflow||layout.smallControls.length||!layout.heading||errors.length||unexpected.length)failures.push(record);
    console.log(`${route} ${locale} ${width}: ${layout.overflow?'OVERFLOW':errors.length||unexpected.length?'ERROR':'ok'}`);
   }
  }
  await context.close();
 }
 }finally{fs.writeFileSync(path.join(output,'routes.json'),JSON.stringify(records,null,2));fs.writeFileSync(path.join(output,'routes.md'),'| Route | Locale | Width | Layout | Console | Screenshot |\n|---|---|---:|---|---|---|\n'+records.map(r=>`| ${r.route} | ${r.locale} | ${r.width} | ${r.overflow?'Overflow':'Pass'} | ${r.errors.length+r.unexpected.length} | [View](${r.screenshot}) |`).join('\n'));await browser.close();}
 assert.deepEqual(failures,[],`Route acceptance failures; see ${output}/routes.json`);
});
