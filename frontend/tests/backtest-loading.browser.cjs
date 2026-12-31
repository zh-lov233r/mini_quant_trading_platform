const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require('playwright');
const F = require('./fixtures/terminal.cjs');
const base = process.env.QUANT_UI_TEST_URL || 'http://localhost:3000';
const output = process.env.QUANT_UI_TEST_OUTPUT || '/tmp/quant-backtest-loading-qa';
const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; };
const transactions = [
  { id: F.id(201), symbol: 'AAPL', side: 'BUY', qty: 10, price: 105, fee: 1, ts: '2024-01-05T21:00:00Z' },
  { id: F.id(202), symbol: 'AAPL', side: 'SELL', qty: 10, price: 120, fee: 1, ts: '2024-01-20T21:00:00Z' },
];
async function setup(browser, { locale = 'en-US', width = 1440, height = 1000, hasTouch = false, respond } = {}) {
  const context = await browser.newContext({ viewport: { width, height }, hasTouch, reducedMotion: 'reduce' });
  await context.addInitScript(locale => localStorage.setItem('quant-trading-system.locale', locale), locale);
  const calls = [], errors = [], consoleErrors = [];
  await context.route('**/api/**', async route => {
    const request = route.request(), url = new URL(request.url());
    const headers = { 'access-control-allow-origin': base, 'access-control-allow-credentials': 'true', 'access-control-allow-headers': 'Content-Type', 'content-type': 'application/json' };
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    calls.push(url.pathname);
    assert.equal(request.method(), 'GET', 'loading must not mutate business state');
    const custom = await respond?.(url);
    let body = custom?.body;
    if (body === undefined) {
      if (url.pathname.endsWith('/summary')) body = { ...F.fullRun, id: url.pathname.split('/')[3], transaction_count: 2 };
      else if (url.pathname.endsWith('/transactions')) body = { items: transactions, total: 2, next_cursor: null };
      else body = F.response(url);
    }
    await route.fulfill({ status: custom?.status || 200, headers, body: JSON.stringify(body) });
  });
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => { if (m.type() === 'error') consoleErrors.push(m.text()); });
  return { context, page, calls, errors, consoleErrors };
}
const chart = page => page.locator('[role="img"] canvas').first();
const windowText = page => page.getByText(/^(Current Window|当前窗口):/);
const frame = page => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));

test('transaction controls operate on all fills and restore filters after reloading', async () => {
  const browser=await chromium.launch({channel:process.env.QUANT_UI_BROWSER||'chrome',headless:true});
  const gate=deferred();
  try {
    const fills=Array.from({length:52},(_,i)=>({
      id:F.id(5000+i),symbol:i===10?'BRK.A':'AAPL',side:i===10?'SELL':'BUY',
      qty:1,price:i===10?618769.14:10+i,fee:0,ts:new Date(Date.UTC(2024,0,1,21,-i)).toISOString()
    }));
    const {page,errors}=await setup(browser,{respond:async url=>{
      if(url.pathname.endsWith('/summary'))return {body:{...F.fullRun,transaction_count:fills.length,research_context:null}};
      if(url.pathname==='/api/research/topics')return {body:{total:0,items:[],owner_topic:{id:F.topic.id,title:'Owner study'}}};
      if(!url.pathname.endsWith('/transactions'))return;
      if(!url.searchParams.has('cursor'))return {body:{items:fills.slice(0,10),total:fills.length,next_cursor:'more'}};
      await gate.promise;
      return {body:{items:fills.slice(10),total:fills.length,next_cursor:null}};
    }});
    await page.goto(base+'/backtests/'+F.run.id);
    await page.getByRole('link',{name:/Owner study/}).waitFor();
    await page.getByRole('tab',{name:'Transactions'}).click();
    await page.getByText(/Loading all transactions .*10 \/ 52/).waitFor();
    const table=page.getByRole('table',{name:'Transactions',exact:true});
    assert.equal(await table.count(),0);
    gate.resolve();
    const price=table.getByRole('button',{name:/^Price/});
    await price.click();
    if(await price.locator('xpath=ancestor::th').getAttribute('aria-sort')!=='descending')await price.click();
    const first=table.locator('tbody tr').first();
    await first.getByText('BRK.A').waitFor();
    await page.getByRole('button',{name:'Next',exact:true}).click();
    assert.equal(await table.locator('tbody tr').count(),2);
    await page.reload();
    await first.waitFor();
    assert.equal(await table.locator('tbody tr').count(),2);
    const side=table.getByLabel('Side filter');
    await side.fill('SELL');
    await first.getByText('BRK.A').waitFor();
    assert.equal(await table.locator('tbody tr').count(),1);
    await page.reload();
    await first.getByText('BRK.A').waitFor();
    assert.equal(await side.inputValue(),'SELL');
    assert.equal(await price.locator('xpath=ancestor::th').getAttribute('aria-sort'),'descending');
    await side.fill('missing');
    await table.getByText('No matching trades').waitFor();
    await side.fill('');
    await first.getByText('BRK.A').waitFor();
    assert.deepEqual(errors,[]);
  } finally {gate.resolve();await browser.close();}
});

test('summary persistence shows saved fill count instead of zero persisted transaction rows', async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const { context, page, calls, errors } = await setup(browser, { respond: async url => {
      if (url.pathname.endsWith('/summary')) return { body: { ...F.fullRun, persist_level: 'summary', available_details: ['summary','equity'], transaction_count: 0,
        summary_metrics: { ...F.fullRun.summary_metrics, trade_count: 233, closed_batch_count: 42, win_rate: .5, profit_factor: 2.3456 } } };
      if (url.pathname.endsWith('/transactions')) return { body: { items: [], total: 0, next_cursor: null } };
      if (url.pathname.endsWith('/equity')) return { body: [
        {ts:'2024-01-01T21:00:00-08:00', equity:100000},
        {ts:'2024-12-30T21:00:00-08:00', equity:98139.49},
      ] };
      if (url.pathname.endsWith('/comparison-curves')) return { body: {run_id:F.run.id, comparison_curves:{}} };
    } });
    try {
      await page.goto(`${base}/backtests/${F.run.id}`);
      const card = page.getByRole('region', { name: 'Backtest Overview' }).getByRole('article').filter({ hasText: 'Transactions' });
      await card.getByText('233', { exact: true }).waitFor();
      assert.equal(await card.getByText('0', { exact: true }).count(), 0);
      await page.getByText('Closed lots', { exact: true }).locator('..').getByText('42', { exact: true }).waitFor();
      await page.getByText('Win Rate', { exact: true }).locator('..').getByText('50.00%', { exact: true }).waitFor();
      await page.getByText('Net profit factor', { exact: true }).locator('..').getByText('2.346', { exact: true }).waitFor();
      assert.equal(await page.locator('tr[aria-expanded]').count(), 0);
      assert.equal(calls.filter(path => path.endsWith('/transactions')).length, 0);
      await page.getByText('Current Window: 2024-01-02 → 2024-12-31 · 2/2', {exact:true}).waitFor();
      await page.getByRole('button', {name:'Run Configuration', exact:true}).press('Enter');
      const dialog = page.getByRole('dialog');
      await dialog.getByText('Not persisted', {exact:true}).first().waitFor();
      assert.equal(await dialog.getByText('Not persisted', {exact:true}).count(), 2);
      await dialog.getByRole('button', {name:'Close', exact:true}).press('Escape');
      await dialog.waitFor({state:'hidden'});
      await page.getByRole('tab', {name:'Latest Positions', exact:true}).click();
      await page.getByText('The current persistence level did not save position details.', {exact:true}).waitFor();
      assert.equal(await page.getByText('There are no positions, or all positions were closed by the end of the backtest', {exact:true}).count(), 0);
      await page.getByRole('tab', {name:'Signal Strength', exact:true}).click();
      await page.getByText('The current persistence level did not save signal details.', {exact:true}).waitFor();
      assert.deepEqual(errors, []);
    } finally { await context.close(); }
  } finally { await browser.close(); }
});

test('equity and lifecycle render before benchmarks; late series and locale preserve zoom', async () => {
  fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    for (const locale of ['zh-CN', 'en-US']) for (const width of [1440, 1024, 390]) {
      const gate = deferred();
      const fixture = await setup(browser, { locale, width, respond: async url => {
        if (url.pathname.endsWith('/comparison-curves')) await gate.promise;
      } });
      const { page, context, errors, consoleErrors } = fixture;
      try {
        await page.goto(`${base}/backtests/${F.run.id}`);
        await chart(page).waitFor();
        await page.locator('tr[aria-expanded]').first().waitFor();
        assert.equal(await page.getByRole('status').filter({ hasText: /Loading comparison|正在加载基准/ }).count(), 1);
        const initial = await windowText(page).innerText();
        await page.getByRole('button', { name: locale === 'zh-CN' ? '放大' : 'Zoom In', exact: true }).click();
        await frame(page);
        const zoomed = await windowText(page).innerText();
        assert.notEqual(zoomed, initial);
        gate.resolve();
        await page.getByRole('status').filter({ hasText: /Loading comparison|正在加载基准/ }).waitFor({ state: 'hidden' });
        await page.getByRole('button', { name: /SPY/ }).waitFor();
        await frame(page);
        assert.equal(await windowText(page).innerText(), zoomed);
        // Switch language without navigation or remounting the chart.
        const switcher = width === 1024
          ? page.getByRole('button', { name: locale === 'zh-CN' ? '切换到 English' : 'Switch to Chinese', exact: true })
          : page.getByRole('button', { name: locale === 'zh-CN' ? 'EN' : /^中\s*文?$/, exact: true }).filter({ visible: true });
        await switcher.first().click();
        await frame(page);
        assert.equal((await windowText(page).innerText()).split(': ')[1], zoomed.split(': ')[1]);
        await page.getByRole('button', { name: locale === 'zh-CN' ? 'Reset' : '还原', exact: true }).first().click();
        await frame(page);
        assert.equal((await windowText(page).innerText()).split(': ')[1], initial.split(': ')[1]);
        await page.waitForFunction(() => document.documentElement.scrollWidth <= innerWidth + 1);
        const displayedLocale = locale === 'zh-CN' ? 'en-US' : 'zh-CN';
        await page.screenshot({ path: `${output}/loading-${displayedLocale}-${width}.png`, fullPage: true });
        await page.locator('tr[aria-expanded]').first().click();
        const lifecycle = page.getByRole('group', { name: displayedLocale === 'zh-CN' ? '生命周期蜡烛图' : 'Lifecycle candlestick chart', exact: true });
        await lifecycle.locator('canvas').first().waitFor();
        await frame(page);
        await lifecycle.screenshot({ path: `${output}/lifecycle-${displayedLocale}-${width}.png` });
        assert.deepEqual(errors, []);
        assert.deepEqual(consoleErrors, []);
      } finally { gate.resolve(); await context.close(); }
    }
  } finally { await browser.close(); }
});

test('detail requests fail independently and empty responses leave no loading indicators', async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    for (const failed of ['equity', 'signals', 'transactions', 'comparison-curves', 'empty']) {
      const { context, page, errors } = await setup(browser, { respond: async url => {
        if (url.pathname.endsWith('/' + failed)) return { status: 503, body: { detail: `Fixture ${failed} failure` } };
        if (failed === 'empty') {
          if (url.pathname.endsWith('/equity')) return { body: [] };
          if (url.pathname.endsWith('/comparison-curves')) return { body: { run_id: F.run.id, comparison_curves: {} } };
          if (/\/(signals|transactions)$/.test(url.pathname)) return { body: { items: [], total: 0, next_cursor: null } };
        }
      } });
      try {
        await page.goto(`${base}/backtests/${F.run.id}`);
        if (failed !== 'empty') await page.getByText(`Fixture ${failed} failure`, { exact: true }).first().waitFor();
        if (!['equity', 'empty'].includes(failed)) await chart(page).waitFor();
        if (!['transactions', 'empty'].includes(failed)) await page.locator('tr[aria-expanded]').first().waitFor();
        if (failed === 'empty') await page.getByText(/At least two valid equity points/).first().waitFor();
        await page.getByRole('status').filter({ hasText: /Loading comparison/ }).waitFor({ state: 'hidden' });
        assert.deepEqual(errors, []);
      } finally { await context.close(); }
    }
  } finally { await browser.close(); }
});

test('late responses from a previous run cannot overwrite the new run', async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const gate = deferred(), requested = new Set();
  try {
    const { context, page, errors } = await setup(browser, { respond: async url => {
      if (url.pathname.includes(F.run.id) && /\/(equity|signals|transactions|comparison-curves)$/.test(url.pathname)) {
        requested.add(url.pathname.split('/').at(-1));
        await gate.promise;
        return { status: 503, body: { detail: 'Stale response must stay hidden' } };
      }
    } });
    try {
      await page.goto(`${base}/backtests/${F.run.id}`);
      await page.getByRole('heading', { name: 'Equity Curve', exact: true }).waitFor();
      // Wait for the first run's requests to reach the gates before changing routes.
      for (let i = 0; requested.size < 4 && i < 100; i++) await new Promise(r => setTimeout(r, 20));
      assert.equal(requested.size, 4);
      await page.evaluate(id => window.next.router.push(`/backtests/${id}`), F.id(209));
      await chart(page).waitFor();
      await page.locator('tr[aria-expanded]').first().waitFor();
      const responses = Promise.all([...requested].map(endpoint => page.waitForResponse(r => r.url().includes(`${F.run.id}/${endpoint}`))));
      gate.resolve();
      await responses;
      await frame(page);
      const activeTab = page.locator('[data-workspace-tab]:not([hidden])');
      assert.equal(await activeTab.getByText('Stale response must stay hidden').count(), 0);
      assert.deepEqual(errors, []);
    } finally { gate.resolve(); await context.close(); }
  } finally { gate.resolve(); await browser.close(); }
});

test('active runs poll only summary and worker status, never heavy detail endpoints', async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    for (const status of ['queued', 'running', 'failed', 'cancelled']) {
      const { context, page, calls } = await setup(browser, { respond: async url => {
        if (url.pathname.endsWith('/summary')) return { body: { ...F.fullRun, status,
          progress: { phase: 'preparing', preparing_stage: 'warmup', percent: 0, attempt: 1, max_attempts: 1 } } };
      } });
      try {
        await page.goto(`${base}/backtests/${F.run.id}`);
        await page.getByRole('button', { name: 'Run Configuration', exact: true }).waitFor();
        if (['queued', 'running'].includes(status)) {
          await page.getByText('Warming up strategy state', { exact: true }).waitFor();
          assert.equal(await page.getByRole('progressbar').getAttribute('aria-valuenow'), null);
          assert.equal(await page.getByRole('progressbar').getAttribute('aria-valuetext'), 'In progress');
          await page.waitForResponse(r => r.url().endsWith('/summary'));
        }
        assert.equal(calls.filter(p => /\/(equity|signals|transactions|comparison-curves)$/.test(p)).length, 0);
      } finally { await context.close(); }
    }
  } finally { await browser.close(); }
});

test('completed SR reports expose recorded geometry timings in either locale', async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  try {
    for (const locale of ['en-US', 'zh-CN']) {
      const {page, context} = await setup(browser, {locale, respond: async url => {
        if (url.pathname.endsWith('/summary')) return {body: {...F.fullRun, summary_metrics: {
          ...F.fullRun.summary_metrics, performance: {sr_geometry_cache: {status: 'hit', wait_ms: 2, build_ms: 0, read_ms: 4, bytes: 128}},
        }}};
      }});
      try {
        await page.goto(base + '/backtests/' + F.run.id);
        const detail = page.locator('details').filter({hasText: locale === 'zh-CN' ? '支撑 / 压力区域缓存' : 'Support / resistance geometry cache'});
        await detail.locator('summary').click();
        await detail.getByText(locale === 'zh-CN' ? '已复用' : 'Reused', {exact: true}).waitFor();
        assert.deepEqual(await detail.locator('dd').allTextContents(), [locale === 'zh-CN' ? '已复用' : 'Reused', '2 ms', '0 ms', '4 ms', '128 B']);
      } finally { await context.close(); }
    }
  } finally { await browser.close(); }
});

test('overview metrics are compact, lifecycle headers stay on one line and chart descriptions are omitted', async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    for (const locale of ['zh-CN', 'en-US']) for (const width of [1440, 390]) {
      const zh = locale === 'zh-CN';
      const { context, page, errors } = await setup(browser, { locale, width });
      try {
        await page.goto(`${base}/backtests/${F.run.id}`);
        const overview = page.getByRole('region', { name: zh ? '回测概览' : 'Backtest Overview' });
        const metrics = overview.getByRole('article');
        await metrics.first().waitFor();
        assert.equal(await metrics.count(), 4);
        assert.equal(await overview.getByText('?', { exact: true }).count(), 0);
        const metricRows = await metrics.evaluateAll(cards => new Set(cards.map(card => Math.round(card.getBoundingClientRect().top))).size);
        assert.equal(metricRows, width === 1440 ? 1 : 2);
        const detailsToggle = overview.getByText(zh ? '回测详情' : 'Run Details', { exact: true });
        const runIdLabel = overview.getByText('Run ID', { exact: true });
        assert.equal(await runIdLabel.isVisible(), false);
        await detailsToggle.focus();
        await detailsToggle.press('Enter');
        assert.equal(await runIdLabel.isVisible(), true);
        await detailsToggle.press('Enter');
        assert.equal(await runIdLabel.isVisible(), false);
        await page.getByRole('tab', { name: zh ? '生命周期' : 'Lifecycles', exact: true }).click();
        const row = page.locator('tr[aria-expanded]').first();
        await row.waitFor();
        const table = page.locator('table').filter({ has: row });
        const headers = await table.locator('thead th').evaluateAll(cells => cells.map(cell => {
          const label = cell.querySelector('button > span') || cell;
          const range = document.createRange();
          range.selectNodeContents(label);
          return { text: label.textContent, lines: new Set([...range.getClientRects()].map(rect => Math.round(rect.top))).size };
        }));
        assert.equal(headers.length, 13);
        for (const header of headers) assert.equal(header.lines, 1, `${locale}/${width}: ${header.text}`);
        const pnl = table.getByRole('columnheader', { name: zh ? /盈亏/ : /PnL/ });
        const previous = await pnl.getAttribute('aria-sort');
        await pnl.getByRole('button').click();
        assert.notEqual(await pnl.getAttribute('aria-sort'), previous);
        await row.click();
        await page.getByText(zh ? 'AAPL #1 · 生命周期图' : 'AAPL #1 · Lifecycle Chart', { exact: true }).waitFor();
        assert.equal(await page.getByText(zh ? /当前额外包含买入前/ : /currently including.*trading days before entry/).count(), 0);
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
        assert.deepEqual(errors, []);
      } finally { await context.close(); }
    }
  } finally { await browser.close(); }
});

test('unmatched sales can include a write-off alongside a marked holding', async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const fills = [...transactions, { ...transactions[0], id: F.id(203), symbol: 'MSFT' },
      { ...transactions[0], id: F.id(204), symbol: 'GONE' }];
    for (const locale of ['zh-CN', 'en-US']) {
      const zh = locale === 'zh-CN';
      const { context, page, errors } = await setup(browser, { locale, width: zh ? 1440 : 390, respond: async url => {
        if (url.pathname.endsWith('/summary')) return { body: { ...F.fullRun, transaction_count: fills.length,
          latest_snapshot: { ts: '2024-01-30T21:00:00Z', positions: { MSFT: { qty: 10, close: 110, market_value: 1100 } } },
          summary_metrics: { ...F.fullRun.summary_metrics, delisting_zero_write_off: 1050 } } };
        if (url.pathname.endsWith('/transactions')) return { body: { items: fills, total: fills.length, next_cursor: null } };
      } });
      try {
        await page.goto(`${base}/backtests/${F.run.id}`);
        const rows = page.locator('tr[aria-expanded]');
        const gone = rows.filter({ hasText: 'GONE' });
        await gone.waitFor();
        const unmatched = zh ? '未匹配卖出' : 'No matching sale';
        assert.equal(await gone.locator('td').nth(2).innerText(), unmatched);
        assert.equal(await gone.locator('td').nth(10).innerText(), '-');
        assert.equal(await gone.locator('td').last().innerText(), zh ? '缺少期末估值' : 'No closing mark');
        assert.equal(await rows.filter({ hasText: 'MSFT' }).locator('td').nth(10).innerText(), zh ? '25 天' : '25 d');
        const panel = page.getByText(zh ? '已平仓批次' : 'Closed lots', { exact: true }).locator('../..');
        const metric = label => panel.getByText(label, { exact: true }).locator('..').locator('div').last().innerText();
        assert.equal(await metric(unmatched), '2');
        assert.equal(await metric(zh ? '平均持有天数' : 'Avg Hold Days'), '20');
        assert.equal(await metric(zh ? '胜率' : 'Win Rate'), '100.00%');
        assert.equal(await metric(zh ? '净获利因子' : 'Net profit factor'), zh ? '无亏损' : 'No losses');
        assert.match(await panel.locator('..').innerText(), zh ? /核销.*期末快照/ : /write-offs.*final snapshot/);
        await gone.click();
        await gone.locator('xpath=following-sibling::tr[1]').getByText(unmatched, { exact: true }).waitFor();
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
        assert.deepEqual(errors, []);
      } finally { await context.close(); }
    }
  } finally { await browser.close(); }
});

test('lifecycles reuse the complete shared fill stream and retain the oldest tiny closed trade', async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    for (const locale of ['zh-CN', 'en-US']) {
      const zh = locale === 'zh-CN', gate = deferred(), qty = 2.835704595607984e-15;
      const fills = Array.from({ length: 61 }, (_, cycle) => ['BUY', 'SELL'].map((side, part) => ({
        id: F.id(5000 + cycle * 2 + part), symbol: cycle === 0 ? 'MSI' : 'ZZZ', side,
        qty: cycle === 0 ? qty : 1, price: 100 + part, fee: 0,
        ts: new Date(Date.UTC(2024, 0, 2 + cycle * 2 + part, 15)).toISOString(),
      }))).flat().reverse();
      let tailAttempts = 0;
      const { page, context, calls, errors } = await setup(browser, { locale, respond: async url => {
        if (url.pathname.endsWith('/summary')) return { body: { ...F.fullRun, transaction_count: fills.length } };
        if (!url.pathname.endsWith('/transactions')) return;
        if (!url.searchParams.has('cursor')) return { body: { items: fills.slice(0, 100), total: fills.length, next_cursor: 'oldest-fills' } };
        tailAttempts++;
        if (tailAttempts === 1) { await gate.promise; return { status: 503, body: { detail: 'Fixture tail failure' } }; }
        return { body: { items: fills.slice(100), total: fills.length, next_cursor: null } };
      } });
      try {
        await page.goto(`${base}/backtests/${F.run.id}`);
        await page.getByRole('status').filter({ hasText: zh ? '正在加载完整周期生命周期明细 100 / 122' : 'Loading full-period lifecycle details 100 / 122' }).waitFor();
        assert.equal(await page.locator('tr[aria-expanded]').count(), 0, 'partial FIFO must not invent positions');
        gate.resolve();
        const failed = page.getByRole('alert').filter({ hasText: zh ? '全周期成交尚未完整加载' : 'Full-period transactions are incomplete' });
        await failed.waitFor();
        assert.equal(await page.locator('tr[aria-expanded]').count(), 0);
        await failed.getByRole('button', { name: zh ? '继续加载' : 'Resume Loading', exact: true }).click();
        await page.getByText(zh ? /当前显示 12 \/ 61 段生命周期；基于完整周期 122 \/ 122/ : /Showing 12 \/ 61 lifecycles, based on all 122 \/ 122/).waitFor();
        assert.equal(await page.locator('tr[aria-expanded]').count(), 12);
        await page.getByText(zh ? '无亏损' : 'No losses', { exact: true }).waitFor();
        await page.getByRole('columnheader', { name: zh ? /^标的/ : /^Symbol/ }).getByRole('button').click();
        const tiny = page.locator('tr[aria-expanded]').filter({ hasText: 'MSI' });
        await tiny.waitFor();
        assert.equal(await tiny.locator('td').nth(2).innerText(), zh ? '平仓' : 'Closed');
        assert.equal(Number(await tiny.locator('td').nth(5).innerText()), qty);
        await page.getByRole('button', { name: zh ? '再显示 12 段' : 'Show 12 More', exact: true }).click();
        assert.equal(await page.locator('tr[aria-expanded]').count(), 24);
        assert.equal(calls.filter(path => path.endsWith('/transactions')).length, 3, 'row pagination must reuse the shared transactions');
        if (!zh) {
          const selected=page.locator('tr[aria-expanded]').nth(19);
          await selected.click();
          const panel = page.getByRole('tabpanel',{name:'Lifecycles'});
          await panel.evaluate(el=>el.scrollTop=252);
          await frame(page);
          assert.equal(await panel.evaluate(el=>el.scrollTop),252);
          await page.getByRole('tab',{name:'Transactions'}).click();
          await page.reload();
          await page.getByRole('tab',{name:'Lifecycles'}).click();
          await selected.waitFor();
          assert.equal(await selected.getAttribute('aria-expanded'),'true');
          await frame(page);
          assert.equal(await panel.evaluate(el=>el.scrollTop),252);
          assert.equal(await page.locator('tr[aria-expanded]').count(),24);
        }
        assert.deepEqual(errors, []);
      } finally { gate.resolve(); await context.close(); }
    }
  } finally { await browser.close(); }
});

async function chartState(group, state) {
  await group.and(group.page().locator(`[data-chart-interaction="${state}"]`)).waitFor();
  assert.equal(await group.evaluate(el => getComputedStyle(el, '::after').borderStyle === 'solid'), state === 'active');
}

async function scrollPosition(group) {
  return group.evaluate(el => {
    let offset = 0;
    for (let node = el.parentElement; node; node = node.parentElement) offset += node.scrollTop;
    return offset;
  });
}

async function candlePane(group) {
  await group.locator('canvas').first().waitFor();
  await group.evaluate(el => el.scrollIntoView({ block: 'center' }));
  return group.locator('canvas').first().boundingBox();
}

async function candleDateAt(page, group, position = .2) {
  const box = await group.locator('canvas').first().boundingBox();
  await page.mouse.move(box.x + box.width * position, box.y + 100);
  await frame(page);
  const title = await group.locator('[class*="tooltip"] > div').first().innerText();
  assert.match(title, /^\d{4}-\d{2}-\d{2}$/);
  return title;
}

test('equity chart selects before wheel zoom and exits without resetting the viewport', async () => {
  fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ channel: 'chrome' });
  try {
    for (const locale of ['zh-CN', 'en-US']) {
      const { context, page, errors } = await setup(browser, { locale, width: 1240, height: 750 });
      try {
        await page.goto(`${base}/backtests/${F.run.id}`);
        const equity = page.getByRole('group', { name: locale === 'zh-CN' ? '回测权益曲线交互图' : 'Interactive backtest equity chart', exact: true });
        let pane = await candlePane(equity);
        await chartState(equity, 'inactive');
        const initial = await windowText(page).innerText();
        const scroll = await scrollPosition(equity);
        await page.mouse.move(pane.x + pane.width * .6, pane.y + 100);
        await page.mouse.wheel(0, 105);
        await page.waitForFunction(top => document.scrollingElement.scrollTop > top, scroll);
        await chartState(equity, 'inactive');
        assert.equal(await windowText(page).innerText(), initial);

        pane = await candlePane(equity);
        await page.mouse.click(pane.x + pane.width * .6, pane.y + 100);
        await chartState(equity, 'active');
        const activeScroll = await scrollPosition(equity);
        for (let i = 0; i < 4; i++) { await page.mouse.wheel(0, -150); await frame(page); }
        const zoomed = await windowText(page).innerText();
        assert.notEqual(zoomed, initial);
        assert.equal(await scrollPosition(equity), activeScroll);
        await page.mouse.move(pane.x + pane.width * .4, pane.y + 110);
        await page.mouse.down();
        await page.mouse.move(pane.x + pane.width * .6, pane.y + 110, { steps: 8 });
        await page.mouse.up();
        await chartState(equity, 'active');
        const panned = await windowText(page).innerText();
        assert.notEqual(panned, zoomed);
        await equity.screenshot({ path: `${output}/equity-selected-${locale}.png` });
        await page.keyboard.press('Escape');
        await chartState(equity, 'inactive');
        assert.equal(await windowText(page).innerText(), panned);

        for (const key of ['Enter', 'Space']) {
          await equity.focus();
          await equity.press(key);
          await chartState(equity, 'active');
          await page.getByRole('heading', { name: locale === 'zh-CN' ? '权益曲线' : 'Equity Curve', exact: true }).click();
          await chartState(equity, 'inactive');
        }
        await equity.press('Enter');
        await chartState(equity, 'active');
        await page.getByRole('tab', { name: locale === 'zh-CN' ? '生命周期' : 'Lifecycles', exact: true }).focus();
        await chartState(equity, 'inactive');
        await page.getByRole('button', { name: locale === 'zh-CN' ? '还原' : 'Reset', exact: true }).first().click();
        await frame(page);
        assert.equal(await windowText(page).innerText(), initial, 'explicit controls remain usable without selection');
        assert.deepEqual(errors, []);
      } finally { await context.close(); }
    }
  } finally { await browser.close(); }
});

test('equity chart permits mobile page swipes before tap selection', async () => {
  const browser = await chromium.launch({ channel: 'chrome' });
  try {
    const { context, page, errors } = await setup(browser, { locale: 'zh-CN', width: 390, height: 800, hasTouch: true });
    try {
      await page.goto(`${base}/backtests/${F.run.id}`);
      const equity = page.getByRole('group', { name: '回测权益曲线交互图', exact: true });
      let pane = await candlePane(equity);
      await chartState(equity, 'inactive');
      const initial = await windowText(page).innerText();
      const session = await context.newCDPSession(page);
      const scroll = await scrollPosition(equity);
      const x = Math.round(pane.x + pane.width * .5), y = Math.round(pane.y + 120);
      await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
      for (const delta of [15, 35, 55, 80]) {
        await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y: y + delta }] });
        await frame(page);
      }
      await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      await frame(page);
      assert(await scrollPosition(equity) < scroll);
      await chartState(equity, 'inactive');
      assert.equal(await windowText(page).innerText(), initial);
      pane = await candlePane(equity);
      await page.touchscreen.tap(pane.x + pane.width * .5, pane.y + 100);
      await chartState(equity, 'active');
      const centerX = Math.round(pane.x + pane.width * .5), centerY = Math.round(pane.y + 120);
      const fingers = distance => [{ x: centerX - distance, y: centerY, id: 1 }, { x: centerX + distance, y: centerY, id: 2 }];
      await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: fingers(20) });
      for (const distance of [30, 45, 60, 75]) {
        await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: fingers(distance) });
        await frame(page);
      }
      await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      await chartState(equity, 'active');
      // The logical range change can be painted after touchEnd.
      await windowText(page).filter({hasNotText:initial}).waitFor();
      assert.notEqual(await windowText(page).innerText(), initial);
      assert.deepEqual(errors, []);
    } finally { await context.close(); }
  } finally { await browser.close(); }
});

test('candlestick selection gates wheel zoom and preserves the first marker click across chart views', async () => {
  const browser = await chromium.launch({ channel: 'chrome' });
  try {
    const { context, page, errors } = await setup(browser, { width: 1240, height: 750 });
    // The marker lives on a canvas. Capture its drawn center to exercise the first real click.
    await context.addInitScript(() => {
      const arc = CanvasRenderingContext2D.prototype.arc;
      CanvasRenderingContext2D.prototype.arc = function (x, y, radius, ...args) {
        if (radius === 6 && this.canvas.closest('[aria-label="AAPL Signal observation report"]')) {
          const point = new DOMPoint(x, y).matrixTransform(this.getTransform());
          this.canvas.dataset.signalMarker = JSON.stringify([point.x / this.canvas.width, point.y / this.canvas.height]);
        }
        return arc.call(this, x, y, radius, ...args);
      };
    });
    await page.goto(`${base}/signals/reports/${F.report.id}`);
    await page.getByRole('button', { name: /^AAPL/ }).click();
    const signal = page.getByRole('group', { name: 'AAPL Signal observation report' });
    await candlePane(signal);
    await chartState(signal, 'inactive');
    const before = await candleDateAt(page, signal);
    const startScroll = await scrollPosition(signal);
    await page.mouse.wheel(0, 105);
    await page.waitForFunction(top => document.scrollingElement.scrollTop > top, startScroll);
    await chartState(signal, 'inactive');
    const pane = await candlePane(signal);
    assert.equal(await candleDateAt(page, signal), before);

    const markerCanvas = signal.locator('canvas[data-signal-marker]').first();
    await markerCanvas.waitFor();
    const marker = await markerCanvas.evaluate(el => {
      const [fx, fy] = JSON.parse(el.dataset.signalMarker);
      const rect = el.getBoundingClientRect();
      return { x: rect.left + fx * rect.width, y: rect.top + fy * rect.height };
    });
    await page.mouse.click(marker.x, marker.y);
    await signal.getByRole('dialog', { name: 'buy', exact: true }).waitFor();
    await chartState(signal, 'active');
    await signal.getByRole('button', { name: 'Close details' }).click();
    const activeScroll = await scrollPosition(signal);
    await page.mouse.move(pane.x + pane.width * .75, pane.y + 110);
    for (let i = 0; i < 4; i++) { await page.mouse.wheel(0, -150); await frame(page); }
    const zoomed = await candleDateAt(page, signal);
    assert.notEqual(zoomed, before, 'the candle date under the same pixel changes on zoom');
    assert.equal(await scrollPosition(signal), activeScroll);
    await page.mouse.move(pane.x + pane.width * .45, pane.y + 110);
    await page.mouse.down();
    await page.mouse.move(pane.x + pane.width * .57, pane.y + 110, { steps: 8 });
    await page.mouse.up();
    await chartState(signal, 'active');
    const panned = await candleDateAt(page, signal);
    assert.notEqual(panned, zoomed, 'dragging moves the candle under the same pixel');
    await page.keyboard.press('Escape');
    await chartState(signal, 'inactive');
    assert.equal(await candleDateAt(page, signal), panned, 'leaving zoom keeps the visible dates');

    await page.getByRole('button', { name: 'Stock Candles', exact: true }).click();
    const widget = page.getByRole('dialog', { name: 'Stock Candles', exact: true });
    await widget.getByPlaceholder('For example AAPL').fill('AAPL');
    await widget.getByRole('button', { name: 'Load Chart', exact: true }).click();
    const stock = widget.getByRole('group', { name: 'Daily OHLC', exact: true });
    await chartState(stock, 'inactive');
    await stock.locator('canvas').first().click({ position: { x: 70, y: 80 }, force: true });
    await chartState(stock, 'active');
    const exposed = await signal.locator('canvas').first().evaluate(el => {
      const rect = el.getBoundingClientRect();
      for (const fx of [.2, .8, .5]) for (const fy of [.3, .7]) {
        const x = rect.left + rect.width * fx, y = rect.top + rect.height * fy;
        if (el.closest('[role=group]').contains(document.elementFromPoint(x, y))) return { x, y };
      }
      throw Error('no exposed part of the report candle pane');
    });
    await page.mouse.click(exposed.x, exposed.y);
    await chartState(signal, 'active');
    await chartState(stock, 'inactive');
    await stock.locator('canvas').first().click({ position: { x: 70, y: 80 }, force: true });
    await chartState(signal, 'inactive');
    await chartState(stock, 'active');
    await page.keyboard.press('Escape');
    await chartState(stock, 'inactive');
    assert(await widget.isVisible());
    await page.keyboard.press('Escape');
    await widget.waitFor({ state: 'hidden' });
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
});

test('lifecycle candlestick allows touch scrolling before tap and keyboard entry and exit', async () => {
  const browser = await chromium.launch({ channel: 'chrome' });
  try {
    const { context, page, errors } = await setup(browser, { locale: 'zh-CN', width: 600, height: 800, hasTouch: true });
    await page.goto(`${base}/backtests/${F.run.id}`);
    await page.locator('tr[aria-expanded]').first().click();
    const life = page.getByRole('group', { name: '生命周期蜡烛图' });
    let pane = await candlePane(life);
    await chartState(life, 'inactive');
    const session = await context.newCDPSession(page);
    const scroll = await scrollPosition(life);
    const x = Math.round(pane.x + pane.width * .55), y = Math.round(pane.y + 125);
    await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
    for (const delta of [15, 35, 55, 80]) {
      await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y: y + delta }] });
      await frame(page);
    }
    await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await frame(page);
    assert(await scrollPosition(life) < scroll, 'swiping over an idle chart scrolls the review panel or page');
    await chartState(life, 'inactive');
    pane = await candlePane(life);
    await page.touchscreen.tap(pane.x + pane.width * .5, pane.y + 90);
    await chartState(life, 'active');
    const initialDate = await candleDateAt(page, life);
    const centerX = Math.round(pane.x + pane.width * .55), centerY = Math.round(pane.y + 125);
    const fingers = distance => [{ x: centerX - distance, y: centerY, id: 1 }, { x: centerX + distance, y: centerY, id: 2 }];
    await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: fingers(22) });
    for (const distance of [34, 48, 64, 82]) {
      await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: fingers(distance) });
      await frame(page);
    }
    await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await chartState(life, 'active');
    assert.notEqual(await candleDateAt(page, life), initialDate, 'spreading two fingers zooms the active candle chart');
    await page.keyboard.press('Escape');
    await chartState(life, 'inactive');
    await life.focus();
    await chartState(life, 'inactive');
    for (const key of ['Enter', 'Space']) {
      await life.press(key);
      await chartState(life, 'active');
      if (key === 'Enter') {
        await page.keyboard.press('Escape');
      } else {
        // Tab past the chart's attribution link to the next control outside the chart.
        await page.keyboard.press('Tab');
        if (await life.evaluate(el => el.contains(document.activeElement))) await page.keyboard.press('Tab');
      }
      await chartState(life, 'inactive');
    }
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
});


test('changing lifecycle windows refits the candles and price axis after manual zoom', async () => {
  const browser = await chromium.launch({ channel: 'chrome' });
  const postExit = deferred();
  try {
    const bars = Array.from({ length: 215 }, (_, i) => {
      const date = new Date(Date.UTC(2023, 9, i + 1));
      if ([0, 6].includes(date.getUTCDay())) return null;
      const trade_date = date.toISOString().slice(0, 10);
      const open = trade_date > '2024-01-20' ? 550 + i : 95 + i / 4;
      return { trade_date, open, high: open + 2, low: open - 1, close: open + 1, volume: 10000 };
    }).filter(Boolean);
    const { context, page, errors } = await setup(browser, { width: 1720, respond: async url => {
      if (url.pathname !== '/api/market-data/candles') return;
      const start_date = url.searchParams.get('start_date'), end_date = url.searchParams.get('end_date');
      if (end_date > '2024-01-20') await postExit.promise;
      const window = bars.filter(bar => bar.trade_date >= start_date && bar.trade_date <= end_date);
      return { body: { symbol: 'AAPL', adjusted: true, start_date, end_date, bars: window, bar_count: window.length } };
    } });
    // Capture the actual tick labels painted on the price axis, including on a replacement canvas.
    await context.addInitScript(() => {
      const fillText = CanvasRenderingContext2D.prototype.fillText;
      CanvasRenderingContext2D.prototype.fillText = function (text, ...args) {
        const tick = Number(String(text).replaceAll(',', ''));
        if (Number.isFinite(tick) && this.canvas.closest('[aria-label="Lifecycle candlestick chart"]')) {
          this.canvas.dataset.highestTick = String(Math.max(tick, Number(this.canvas.dataset.highestTick || 0)));
        }
        return fillText.call(this, text, ...args);
      };
    });
    await page.goto(`${base}/backtests/${F.run.id}`);
    await page.locator('tr[aria-expanded]').first().click();
    const life = page.getByRole('group', { name: 'Lifecycle candlestick chart' });
    const priceAxis = life.locator('tr').first().locator('td').last().locator('canvas').first();
    async function zoom() {
      const box = await candlePane(life);
      await page.mouse.click(box.x + box.width * .70, box.y + 90);
      await chartState(life, 'active');
      for (let i = 0; i < 8; i++) { await page.mouse.wheel(0, -150); await frame(page); }
    }
    await candlePane(life);
    await frame(page);
    const initial = await candleDateAt(page, life, .08);
    await zoom();
    assert((await candleDateAt(page, life, .08)) > initial, 'manual zoom narrows the time axis');
    const preEntry = page.getByText('Pre-entry Window', { exact: true }).locator('..');
    await preEntry.getByRole('button', { name: '10d', exact: true }).click();
    await candlePane(life);
    const start = await candleDateAt(page, life, .08);
    assert(start >= '2023-12-22' && start <= '2023-12-27', `the narrowed pre-entry window begins near Dec 22, got ${start}`);

    await zoom();
    await priceAxis.scrollIntoViewIfNeeded();
    const scale = await priceAxis.boundingBox();
    const autoScale = await priceAxis.evaluate(el => el.toDataURL());
    await page.mouse.move(scale.x + scale.width / 2, scale.y + scale.height * .35);
    await page.mouse.down();
    await page.mouse.move(scale.x + scale.width / 2, scale.y + scale.height * .7, { steps: 8 });
    await page.mouse.up();
    await frame(page);
    assert(await priceAxis.evaluate(el => el.toDataURL()) !== autoScale, 'dragging the price axis changes its scale');
    assert(Number(await priceAxis.getAttribute('data-highest-tick')) < 500);
    const beforeFetch = await candleDateAt(page, life, .08);

    const post = page.getByText('Post-exit Window', { exact: true }).locator('..');
    await post.getByRole('button', { name: '30d', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Updating chart' }).waitFor();
    await candlePane(life);
    assert.equal(await candleDateAt(page, life, .08), beforeFetch, 'the open request preserves the displayed view');
    postExit.resolve();
    await page.getByRole('status').filter({ hasText: 'Updating chart' }).waitFor({ state: 'hidden' });
    await candlePane(life);
    const first = await candleDateAt(page, life, .08);
    assert(first >= '2023-12-22' && first <= '2023-12-29', `the expanded window still covers pre-entry candles, got ${first}`);
    const end = await candleDateAt(page, life, .83);
    assert(end >= '2024-02-19' && end <= '2024-03-01', `the refitted view includes the post-exit candles, got ${end}`);
    assert(Number(await priceAxis.getAttribute('data-highest-tick')) >= 600, 'the price axis fits the newly loaded post-exit prices');
    assert.deepEqual(errors, []);
  } finally { postExit.resolve(); await browser.close(); }
});
