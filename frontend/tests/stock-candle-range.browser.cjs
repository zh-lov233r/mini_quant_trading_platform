const { test } = require('node:test');
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const fixture = require('./fixtures/terminal.cjs');

const base = process.env.QUANT_UI_TEST_URL || 'http://localhost:3000';
const frame = page => page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));

function candleSeries(url) {
  const start = url.searchParams.get('start_date'), end = url.searchParams.get('end_date');
  const bars = [];
  for (let day = Date.parse(start); day <= Date.parse(end); day += 86400000) {
    const date = new Date(day);
    if ([0, 6].includes(date.getUTCDay())) continue;
    const trade_date = date.toISOString().slice(0, 10);
    const price = trade_date >= '2024-08-01' && trade_date <= '2024-10-31' ? 800 :
      trade_date >= '2024-04-01' && trade_date <= '2024-06-28' ? 400 : 100;
    const open = price + date.getUTCDate() * .1;
    bars.push({ trade_date, open, high: open + 2, low: open - 1, close: open + 1, volume: 1000 });
  }
  return { symbol: 'AAPL', adjusted: false, start_date: start, end_date: end, bar_count: bars.length, bars };
}

test('Stock Candles fits new date ranges and keeps the zoom when reloading the same range', async () => {
  const browser = await chromium.launch({ channel: 'chrome' });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, reducedMotion: 'reduce' });
    await context.addInitScript(() => {
      localStorage.setItem('quant-trading-system.locale', 'en-US');
      const fillText = CanvasRenderingContext2D.prototype.fillText;
      CanvasRenderingContext2D.prototype.fillText = function (text, ...args) {
        const tick = Number(String(text).replaceAll(',', ''));
        if (Number.isFinite(tick) && this.canvas.closest('[aria-label="Daily OHLC"]')) {
          this.canvas.dataset.highestTick = String(Math.max(tick, Number(this.canvas.dataset.highestTick || 0)));
        }
        return fillText.call(this, text, ...args);
      };
    });
    await context.route('**/api/**', async route => {
      const url = new URL(route.request().url());
      const headers = { 'access-control-allow-origin': base, 'access-control-allow-credentials': 'true' };
      if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
      assert.equal(route.request().method(), 'GET');
      return route.fulfill({ headers, json: url.pathname === '/api/market-data/candles' ? candleSeries(url) : fixture.response(url) });
    });

    const page = await context.newPage();
    await page.goto(base + '/backtests');
    await page.getByRole('button', { name: 'Stock Candles', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Stock Candles' });
    const chart = dialog.getByRole('group', { name: 'Daily OHLC' });
    const pane = chart.locator('canvas').first();
    await pane.waitFor();
    const load = dialog.getByRole('button', { name: 'Load Chart', exact: true });

    async function display(start, end) {
      await dialog.getByLabel('Start Date', { exact: true }).fill(start);
      await dialog.getByLabel('End Date', { exact: true }).fill(end);
      await load.click();
      await dialog.getByText(start + ' - ' + end, { exact: true }).waitFor();
      await frame(page);
    }
    async function at(x) {
      const box = await pane.boundingBox();
      await page.mouse.move(box.x + x, box.y + 100);
      await frame(page);
      return chart.locator('[class*="tooltip"]').evaluate(el => el.offsetWidth ? el.firstElementChild.textContent : null);
    }
    // Find the endpoint by hovering the rendered plot. Dates outside the current viewport cannot be found.
    async function shows(day) {
      const { width } = await pane.boundingBox();
      let left = 0, right = Math.floor(width) - 1;
      while (left <= right) {
        const x = Math.floor((left + right) / 2), date = await at(x);
        if (date === day) return true;
        if (date ? date < day : x < width / 2) left = x + 1;
        else right = x - 1;
      }
      return false;
    }
    async function zoom() {
      const box = await pane.boundingBox();
      await page.mouse.click(box.x + box.width / 2, box.y + 90);
      for (let i = 0; i < 8; i++) { await page.mouse.wheel(0, -150); await frame(page); }
    }
    const axis = chart.locator('tr').first().locator('td').last().locator('canvas').first();
    async function dragPriceAxis() {
      const box = await axis.boundingBox();
      await page.mouse.move(box.x + box.width / 2, box.y + box.height * .3);
      await page.mouse.down();
      await page.mouse.move(box.x + box.width / 2, box.y + box.height * .7, { steps: 8 });
      await page.mouse.up();
      await frame(page);
    }
    await display('2024-01-02', '2024-03-08');
    for (const [start, end, threshold] of [
      ['2024-02-01', '2024-06-28', 400],
      ['2024-08-01', '2024-10-31', 800],
    ]) {
      await zoom();
      await dragPriceAxis();
      await axis.evaluate(el => delete el.dataset.highestTick);
      await display(start, end);
      assert(await shows(start), 'first candle must be visible: ' + start);
      assert(await shows(end), 'last candle must be visible: ' + end);
      assert(Number(await axis.getAttribute('data-highest-tick')) >= threshold, 'price axis must fit the new prices');
    }

    await zoom();
    await dragPriceAxis();
    assert.equal(await shows('2024-08-01'), false, 'manual zoom hides the first candle');
    const { width } = await pane.boundingBox();
    const sampleDates = async () => [await at(width * .1), await at(width * .85)];
    const before = await sampleDates();
    assert(before.every(Boolean));
    const beforeTicks = await axis.evaluate(el => el.toDataURL());
    await load.click();
    await frame(page);
    assert.deepEqual(await sampleDates(), before);
    assert.equal(await axis.evaluate(el => el.toDataURL()), beforeTicks, 'same date range keeps the manual price scale');
  } finally {
    await browser.close();
  }
});
