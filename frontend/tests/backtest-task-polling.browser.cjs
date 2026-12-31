const {test} = require('node:test');
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const F = require('./fixtures/terminal.cjs');

const base = process.env.QUANT_UI_TEST_URL || 'http://localhost:3000';
const endpoints = ['/api/backtests/tasks', '/api/backtests/worker-status', '/api/research/worker-status'];
const deferred = () => {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return {promise, resolve};
};

async function setup(browser, respond) {
  const context = await browser.newContext({locale: 'en-US', viewport: {width: 1440, height: 1000}});
  await context.addInitScript(() => localStorage.setItem('quant-trading-system.locale', 'en-US'));
  const page = await context.newPage();
  const calls = [0, 0, 0], errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await context.route('**/api/**', async route => {
    const url = new URL(route.request().url());
    const headers = {'access-control-allow-origin': '*', 'access-control-allow-headers': 'Content-Type', 'content-type': 'application/json'};
    if (route.request().method() === 'OPTIONS') return route.fulfill({status: 204, headers});
    assert.equal(route.request().method(), 'GET');
    const index = endpoints.indexOf(url.pathname);
    let value = F.response(url);
    if (index >= 0) {
      calls[index]++;
      if (index === 0) {
        const {stage = 'running', name, total = 35} = await respond(url, calls[0]);
        value = {items: [{...value.items[0], stage, strategy_name: name}], total, counts: {[stage]: total}};
      }
    }
    await route.fulfill({headers, body: JSON.stringify(value)});
  });
  await page.clock.install();
  await page.goto(base + '/backtest-tasks');
  return {page, calls, errors, context};
}

const row = (page, name) => page.locator('tbody').getByText(name, {exact: true});

test('active task polling waits for slow responses, stops at completion and pauses with the workspace or document hidden', async () => {
  const browser = await chromium.launch({channel: process.env.QUANT_UI_BROWSER || 'chrome', headless: true});
  const wait = deferred(), started = deferred();
  try {
    const {page, calls, errors} = await setup(browser, async (_url, iteration) => {
      if (iteration === 3) {
        started.resolve();
        await wait.promise;
      }
      return {name: 'Task result ' + iteration, stage: iteration >= 6 ? 'completed' : 'running'};
    });
    await row(page, 'Task result 1').waitFor();
    await page.clock.fastForward(4100);
    await row(page, 'Task result 2').waitFor();
    await page.clock.fastForward(1900);
    assert.deepEqual(calls, [2, 2, 2], 'six seconds include the initial three requests');
    await page.clock.fastForward(2300);
    await started.promise;
    await page.clock.fastForward(7000);
    assert.deepEqual(calls, [3, 3, 3]);
    wait.resolve();
    await row(page, 'Task result 3').waitFor();
    await page.evaluate(() => {
      Object.defineProperty(document, 'hidden', {value: true, configurable: true});
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await page.clock.fastForward(9000);
    assert.deepEqual(calls, [3, 3, 3]);
    await page.evaluate(() => {
      delete document.hidden;
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await row(page, 'Task result 4').waitFor();
    await page.locator('a[href="/strategies"]').first().click();
    await page.locator('[data-workspace-tab]:not([hidden])').getByRole('heading', {name: 'Strategy Library', exact: true}).waitFor();
    await page.clock.fastForward(9000);
    assert.deepEqual(calls, [4, 4, 4]);
    await page.getByRole('tab', {name: /Backtest Task Center/}).click();
    await row(page, 'Task result 5').waitFor();
    await page.clock.fastForward(4100);
    await row(page, 'Task result 6').waitFor();
    await page.clock.fastForward(12000);
    assert.deepEqual(calls, [6, 6, 6]);
    assert.deepEqual(errors, []);
  } finally {
    wait.resolve();
    await browser.close();
  }
});

test('filter and page changes discard delayed results from the previous query', async () => {
  const browser = await chromium.launch({channel: process.env.QUANT_UI_BROWSER || 'chrome', headless: true});
  const wait = deferred(), started = deferred();
  try {
    const {page, calls, errors} = await setup(browser, async (url, iteration) => {
      if (iteration === 2) {
        started.resolve();
        await wait.promise;
      }
      const source = url.searchParams.get('source') || 'all';
      return {name: source + ' offset ' + url.searchParams.get('offset')};
    });
    await row(page, 'all offset 0').waitFor();
    await page.clock.fastForward(4100);
    await started.promise;
    await page.getByRole('search').getByRole('combobox').first().click();
    await page.getByRole('option', {name: 'Research trial', exact: true}).click();
    await row(page, 'research offset 0').waitFor();
    await page.getByRole('button', {name: 'Next', exact: true}).click();
    await row(page, 'research offset 25').waitFor();
    wait.resolve();
    await page.clock.fastForward(1000);
    assert.equal(await row(page, 'all offset 0').count(), 0);
    assert.equal(await row(page, 'research offset 25').count(), 1);
    assert.deepEqual(calls, [4, 4, 4]);
    assert.deepEqual(errors, []);
  } finally {
    wait.resolve();
    await browser.close();
  }
});

test('idle home slows polling, active work refreshes, and task actions stay visible', async () => {
  const browser = await chromium.launch({channel: process.env.QUANT_UI_BROWSER || 'chrome', headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1280,height:800},reducedMotion:'reduce'});
    page.setDefaultTimeout(12000);
    await page.addInitScript(() => localStorage.setItem('quant-trading-system.locale','zh-CN'));
    const errors = [];
    page.on('pageerror', err => errors.push(err.message));
    let polls = 0;
    await page.route('**/api/**',async route => {
      const req=route.request(),url=new URL(req.url()),p=url.pathname;
      const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,X-Research-CSRF','access-control-allow-methods':'GET,POST,OPTIONS'};
      if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
      if(p!=='/api/research/browser-session')assert.equal(req.method(),'GET');
      let json=F.response(url);
      if(p==='/api/research/conversations'&&json.items.length){
        json.items[0]={...json.items[0],title:'SR · 重复前缀'.repeat(8)+'差异后缀',notice:'failed'};
      }
      if(p===endpoints[0]){
        if(url.searchParams.get('stage')==='active'){
          polls++;
          json=polls===1?{items:[],total:0,counts:{}}:{items:[{...F.task,stage:'running',strategy_name:'Active '+polls}],total:1,counts:{running:1}};
        }else{
          json={items:[{...F.task,source:'research',experiment_name:'SR demo',trial_ordinal:0,experiment_id:F.experiment.id,deletable:false,retryable:false},F.task],total:2,counts:{failed:2}};
        }
      }
      if(p===endpoints[1])json={...json,manager_state:'idle'};
      return route.fulfill({headers,json});
    });
    await page.clock.install();
    await page.goto(base+'/');
    await page.getByRole('heading',{name:/运行中任务 · 0/}).waitFor();
    await page.getByText('失败需处理',{exact:false}).first().waitFor();
    const title=page.getByText(/差异后缀/).first();
    assert(await title.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.clock.fastForward(15000);
    assert.equal(polls,1);
    await page.clock.fastForward(16000);
    await page.getByText('Active 2',{exact:true}).waitFor();
    await page.clock.fastForward(5500);
    await page.getByText('Active 3',{exact:true}).waitFor();
    await page.goto(base+'/backtest-tasks');
    await page.getByText('空闲',{exact:true}).waitFor();
    await page.locator('tbody').getByText('SR demo · 试验 #1',{exact:true}).waitFor();
    const first=page.locator('tbody tr').first();
    for(const width of [1280,1440]){
      await page.setViewportSize({width,height:800});
      for(const name of ['查看','实验']){
        const link=first.getByRole('link',{name,exact:true});
        assert(await link.evaluate(el=>{
          const box=el.getBoundingClientRect(),pane=el.closest('table').parentElement;
          return pane.scrollLeft===0&&box.right<=pane.getBoundingClientRect().right&&box.right<=innerWidth;
        }));
      }
    }
    await page.getByRole('button',{name:'更多操作',exact:true}).last().click();
    await page.getByRole('menuitem',{name:'删除任务'}).click();
    await page.getByRole('dialog').waitFor();
    await page.keyboard.press('Escape');
    assert.deepEqual(errors,[]);
  } finally { await browser.close(); }
});
