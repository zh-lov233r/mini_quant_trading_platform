const {test}=require('node:test');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const F=require('./fixtures/terminal.cjs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3000';
const experiment={source:'research',topic_id:F.topic.id,topic_title:F.topic.title,experiment_id:F.experiment.id,
  experiment_name:'Sample sweep',count:27,completed:27,requested_at:F.now};
const runs=Array.from({length:experiment.count},(_,i)=>({...experiment,trial_id:F.id(530+i),run_id:i?F.id(630+i):F.run.id,ordinal:i,candidate_number:i+1,
  sample_kind:'out_of_sample',cost_scenario:'stress',window_start:'2022-01-03',window_end:'2024-12-31',
  strategy_name:'Fixture '+i,params:{n:i},status:'completed',initial_cash:100000,total_return:i<8?0.1*i:-.01*i,sharpe:10-i,max_drawdown:.01*i}));
const manual={...runs[1],ordinal:null,source:'manual',strategy_name:'Standalone run'};
const verification={...runs[2],ordinal:null,source:'verification',strategy_name:'Verification run'};
test('comparison refreshes the entire ranking, keeps cross-scenario colors and fits narrow panels', async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:840},reducedMotion:'reduce'});
  page.setDefaultTimeout(12000);
  await page.clock.install();
  await page.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','en-US'));
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  let complete=false;
  const groups=[{...runs[0],cost_scenario:'base',total:26},{...runs[26],total:1}];
  await page.route('**/api/**',async route=>{
    const url=new URL(route.request().url()),p=url.pathname,q=url.searchParams;
    const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true',
      'access-control-allow-headers':'Content-Type,X-Research-CSRF','access-control-allow-methods':'GET,POST,OPTIONS'};
    if(route.request().method()==='OPTIONS')return route.fulfill({status:204,headers});
    if(!p.endsWith('/browser-session'))assert.equal(route.request().method(),'GET');
    let json;
    if(p==='/api/backtests/catalog'&&q.has('experiment_id')){
      const data=runs.map((r,i)=>({...r,cost_scenario:i===26?'stress':'base',candidate_number:i===26?1:i+1,
        status:i===25&&!complete?'running':'completed',total_return:i===25?(complete ? .9 : null):(i+1)/100,
        params:{days:i===26?50:20},win_rate:.5,payoff_ratio:2.1,capital_utilization:.45,annualized_return:.17}));
      const items=q.has('trial_ids')?data.filter(r=>q.getAll('trial_ids').includes(r.trial_id)):
        q.get('scenario')==='26'?[data[26]]:data.slice(0,26).sort((a,b)=>b.total_return-a.total_return);
      json={items:items.slice(0,Number(q.get('limit'))),total:items.length,groups,active_count:complete?0:1,differing_params:['days']};
    }else if(p.endsWith('/equity')){
      json=[{ts:'2024-02-01',equity:100000,trading_day:1},{ts:'2024-04-02',equity:105000,trading_day:43}];
    }else json=F.response(url);
    await route.fulfill({headers,json});
  });
  await page.goto(base+'/backtests?experiment='+experiment.experiment_id);
  const compare=page.locator('[class*="Workbench_compare"]');
  const first=compare.locator('tbody tr').first(),legend=compare.locator('[class*="legend"]');
  await first.getByText(/Trial #25$/).waitFor();
  await first.getByText('days=20').waitFor();
  assert.match(await first.innerText(),/50.00%.*2.10.*45.00%/);
  complete=true;
  await page.clock.fastForward(5200);
  await first.getByText(/Trial #26$/).waitFor();
  await legend.getByText(/Trial #26$/).waitFor();
  const color=()=>legend.getByText(/Trial #25$/).locator('..').locator('i').evaluate(el=>el.style.background);
  const before=await color();
  await first.getByRole('checkbox').uncheck();
  await compare.getByRole('combobox').click();
  await page.getByRole('option',{name:/Stress cost/}).click();
  await first.getByText('days=50').waitFor();
  await first.getByRole('checkbox').check();
  await legend.getByText(/Trial #27$/).waitFor();
  assert.equal(await color(),before);
  const chart=compare.getByRole('slider');
  await chart.getByText('Day 43').waitFor();
  await chart.press('End');
  assert.match(await chart.getAttribute('aria-valuetext'),/5.00%/);
  await chart.hover();
  await chart.locator('g[stroke-dasharray] circle').first().waitFor();
  await compare.getByRole('button',{name:'Calendar dates'}).click();
  await chart.getByText('2024-04-02').waitFor();
  for(const width of [768,390]){
    await page.setViewportSize({width,height:800});
    await page.waitForFunction(()=>{
      const svg=document.querySelector('svg[role=slider]');
      if(!svg)return false;
      const bounds=svg.getBoundingClientRect();
      return bounds.width<=innerWidth&&[...svg.querySelectorAll('text')].every(text=>{
        const b=text.getBoundingClientRect();
        return b.left>=bounds.left-1&&b.right<=bounds.right+1&&b.height>=11;
      });
    });
  }
  assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
test('home, split persistence, directory and manual curve selection',async()=>{
 const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:820},reducedMotion:'reduce'});
  page.setDefaultTimeout(8500);
  const errors=[];
  const secondTopic=F.id(905);
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','en-US'));
  await page.route('**/api/**',async route=>{
    const url=new URL(route.request().url()),p=url.pathname,q=url.searchParams;
    const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true',
      'access-control-allow-headers':'Content-Type,X-Research-CSRF','access-control-allow-methods':'GET,POST,OPTIONS'};
    if(route.request().method()==='OPTIONS')return route.fulfill({status:204,headers});
    if(p.endsWith('/chat/events'))return route.fulfill({headers,contentType:'text/event-stream',body:': fixture\n\n'});
    if(p!=='/api/research/browser-session')assert.equal(route.request().method(),'GET');
    let json;
    if(p==='/api/backtests/catalog'){
      const items=q.has('experiment_id')?runs.filter(r=>!q.has('trial_ids')||q.getAll('trial_ids').includes(r.trial_id)).sort((a,b)=>(a[q.get('sort')||'ordinal']-b[q.get('sort')||'ordinal'])*(q.get('descending')==='true'?-1:1)):
        [experiment,manual,verification].filter(r=>!q.has('source')||q.get('source')===r.source);
      const offset=Number(q.get('offset')||0);
      json={items:items.slice(offset,offset+Number(q.get('limit')||50)),total:items.length,active_count:0,
        groups:[{...runs[0],total:runs.length}],differing_params:['n']};
    }else if(p.endsWith('/equity')){
      json=F.response(url).map((point,index)=>({...point,trading_day:index+1}));
    }else if(p==='/api/backtests/tasks'){
      const tasks=F.response(url);
      json={...tasks,items:[{...tasks.items[0],source:'research',stage:'running',experiment_id:F.experiment.id,experiment_name:'Active study'}],counts:{running:1,total:1}};
    }else if(p.startsWith('/api/backtests/')&&p.endsWith('/summary')){
      const run=runs.find(r=>p.includes(r.run_id));
      json={...F.fullRun,id:run.run_id,strategy_name:run.strategy_name,strategy_params:run.params};
    }else if(p==='/api/research/topics/'+secondTopic){
      const data=F.response(new URL(base+'/api/research/topics/'+F.topic.id));
      json={...data,topic:{...data.topic,id:secondTopic,title:'Other research'}};
    }else json=F.response(url);
    await route.fulfill({headers,json});
  });
  const active=page.locator('[data-workspace-tab]:not([hidden])');
  const split=active.locator('[data-split=true]');
  await page.goto(base+'/backtest-tasks');
  const target='/research/experiments/'+F.experiment.id;
  await active.locator('a[href="'+target+'"]').filter({hasText:'Experiment'}).first().waitFor();
  await page.goto(base);
  await active.locator('a[href="'+target+'"]').filter({hasText:'Active study'}).first().waitFor();
  await active.locator('section').filter({has:page.getByRole('heading',{name:'Recent research',exact:true})}).getByRole('button',{name:/View all/}).click();
  await page.getByRole('dialog').getByRole('searchbox').waitFor();
  await page.keyboard.press('Escape');
  await active.getByRole('button',{name:/Sample sweep/}).last().click();
  await active.locator('a[href^="/research/'+F.topic.id+'?"][href*="run='+F.run.id+'"]').click();
  await split.getByRole('heading',{name:/Fixture 0/}).waitFor();
  const handle=split.getByRole('separator',{name:'Resize split'});
  await handle.press('ArrowLeft');
  assert.equal(await handle.getAttribute('aria-valuenow'),'47');
  const left=split.locator('[class*="detailBody"] [role=tabpanel]');
  const right=split.locator('[class*="right"] [class*="scroll"]').first();
  await left.locator('a[href="/backtests/'+F.run.id+'"]').first().waitFor();
  await left.evaluate(el=>el.scrollTop=42);
  const pos=await left.evaluate(el=>el.scrollTop);
  assert.equal(pos,42);
  await split.getByRole('tab',{name:'Transactions'}).click();
  const filter=split.getByLabel('Filter transaction symbol');
  await filter.fill('AAPL');
  await right.evaluate(el=>el.scrollTo(70,330));
  assert.equal(await left.evaluate(el=>el.scrollTop),pos);
  await split.getByRole('button',{name:'Maximize'}).click();
  await filter.fill('MSFT');
  await split.getByRole('button',{name:'Restore split'}).click();
  assert.equal(await filter.inputValue(),'MSFT');
  assert.equal(await handle.getAttribute('aria-valuenow'),'47');
  assert(await right.evaluate(el=>el.scrollWidth<=el.clientWidth));
  await page.setViewportSize({width:920,height:820});
  await page.waitForFunction(()=>{const pane=document.querySelector('[data-split=true] [class*="right"] [class*="scroll"]');return pane.scrollWidth-pane.clientWidth>=60;});
  await right.evaluate(el=>el.scrollTo(60,315));
  await page.waitForFunction(()=>Object.keys(localStorage).some(k=>k.endsWith('.scroll')&&localStorage.getItem(k)==='60,315'));
  await page.reload();
  await filter.waitFor();
  assert.equal(await filter.inputValue(),'MSFT');
  await page.waitForFunction(()=>document.querySelector('[data-split=true] [class*="right"] [class*="scroll"]')?.scrollTop===315);
  await page.waitForFunction(()=>document.querySelector('[data-split=true] [class*="detailBody"] [role=tabpanel]')?.scrollTop===42);
  await page.setViewportSize({width:1440,height:820});
  await page.goto(base+'/research/'+secondTopic+'?tab=evidence&run='+runs[2].run_id);
  await split.getByRole('heading',{name:/Fixture 2/}).waitFor();
  assert.equal(await handle.getAttribute('aria-valuenow'),'50');
  await active.locator('[data-research-entry="topic:'+F.topic.id+'"]').first().click();
  await page.waitForURL(url=>url.searchParams.get('experiment')===F.experiment.id&&url.searchParams.get('tab')==='evidence');
  await filter.waitFor();
  assert.equal(await filter.inputValue(),'MSFT');
  assert.equal(await handle.getAttribute('aria-valuenow'),'47');
  await active.locator('nav a[href="/"]').first().click();
  await page.waitForURL(base+'/');
  await active.getByRole('button',{name:/Sample sweep/}).last().waitFor();
  await active.getByRole('link',{name:'Research Workspace',exact:true}).click();
  await filter.waitFor();
  assert.equal(await filter.inputValue(),'MSFT');
  await split.getByRole('button',{name:'Close backtest'}).click();
  await active.locator('a[href="/backtests/'+F.run.id+'"]').first().click();
  await filter.waitFor();
  assert.equal(await filter.inputValue(),'MSFT');
  await active.locator('a[href="/backtests/'+runs[1].run_id+'"]').first().click();
  await split.getByRole('heading',{name:/Fixture 1/}).waitFor();
  assert.equal(await filter.inputValue(),'');
  await active.locator('nav a[href="/backtests"]').first().click();
  await active.getByRole('link',{name:/Sample sweep/}).first().click();
  await active.locator('tbody input[type=checkbox]').first().waitFor();
  const chosen=()=>active.locator('tbody input:checked').evaluateAll(nodes=>nodes.map(n=>n.getAttribute('aria-label')).sort());
  const first=await chosen();
  assert.equal(first.length,5);
  await active.locator('tbody input').first().click();
  const selected=await chosen();
  await active.getByRole('button',{name:/Sharpe/}).click();
  await active.locator('tbody tr:first-child a').filter({hasText:'#1'}).waitFor();
  assert.equal(selected.length,4);
  assert.deepEqual(await chosen(),selected);
  const legend=active.locator('[class*="legend"]').filter({hasText:'Out of sample'});
  await legend.getByText(/2022-01-03.*2024-12-31.*Out of sample.*Stress cost/).first().waitFor();
  await active.locator('[class*="compare"] [class*="pager"] button').last().click();
  await active.getByRole('checkbox',{name:'Candidate 26 · Trial #26',exact:true}).check();
  await active.getByRole('link',{name:'Candidate 26 · Trial #26',exact:true}).click();
  await active.getByRole('heading',{name:/Fixture 25/}).waitFor();
  await page.goBack();
  await active.locator('th[aria-sort=descending]').filter({hasText:'Sharpe'}).waitFor();
  await active.getByRole('checkbox',{name:'Candidate 26 · Trial #26',exact:true}).waitFor();
  assert.deepEqual(await chosen(),['Candidate 26 · Trial #26']);
  await legend.getByText('Candidate 26 · Trial #26',{exact:false}).first().waitFor();
  await active.locator('[class*="compare"] [class*="pager"] button').first().click();
  await active.locator('tbody tr:first-child a').filter({hasText:'#1'}).waitFor();
  assert.deepEqual(await chosen(),selected);
  await active.getByRole('button',{name:'Restore top 5'}).click();
  assert.notDeepEqual(await chosen(),first);
  const dock=active.locator('[id^=directory-workspace-sidebar-]');
  const width=await dock.boundingBox();
  await dock.getByRole('separator').press('ArrowRight');
  assert((await dock.boundingBox()).width>width.width);
  await active.locator('nav a[href="/"]').first().click();
  await active.getByRole('link',{name:/Standalone run/}).click();
  await page.waitForURL('**/backtests?run='+manual.run_id);
  await active.getByRole('heading',{name:/Fixture 1/}).waitFor();
  await active.locator('nav a[href="/"]').first().click();
  await active.getByRole('link',{name:/Verification run/}).click();
  await split.getByRole('heading',{name:/Fixture 2/}).waitFor();
  await page.setViewportSize({width:667,height:375});
  await handle.waitFor();
  const dimensions=await split.evaluate(el=>[el.firstElementChild,el.lastElementChild.lastElementChild].map(p=>({
    x:p.getBoundingClientRect().x,width:p.clientWidth,content:p.scrollWidth,height:p.clientHeight
  })));
  assert(dimensions[0].x<dimensions[1].x);
  assert(dimensions.every(p=>p.width>0&&p.content>p.width&&p.height>0&&p.height<=375));
  assert.deepEqual(errors,[]);
 }finally{await browser.close();}
});
