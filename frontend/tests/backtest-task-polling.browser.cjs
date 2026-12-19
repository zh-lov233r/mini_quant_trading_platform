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
  const browser = await chromium.launch({channel: 'chrome', headless: true});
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
  const browser = await chromium.launch({channel: 'chrome', headless: true});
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
