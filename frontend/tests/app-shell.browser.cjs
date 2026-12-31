/* All API traffic is intercepted; sidebar checks never mutate business data. */
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const F = require('./fixtures/terminal.cjs');
const base = process.env.QUANT_UI_TEST_URL || 'http://localhost:3000';

for (const locale of ['zh-CN', 'en-US']) {
  test(`sidebar resizing, collapse, breakpoints and short windows: ${locale}`, async () => {
    const browser = await chromium.launch({ channel: process.env.QUANT_UI_BROWSER || 'chrome', headless: true });
    try {
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
      await context.addInitScript(value => localStorage.setItem('quant-trading-system.locale', value), locale);
      const failures = [];
      await context.route('**/api/**', async route => {
        const request = route.request();
        const url = new URL(request.url());
        const headers = {
          'access-control-allow-origin': base,
          'access-control-allow-credentials': 'true',
          'access-control-allow-headers': 'Content-Type,X-Research-CSRF',
          'access-control-allow-methods': 'GET,POST,OPTIONS',
          'content-type': 'application/json',
        };
        if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
        if (request.method() !== 'GET' && url.pathname !== '/api/research/browser-session') {
          failures.push(`${request.method()} ${url.pathname}`);
          return route.abort();
        }
        return route.fulfill({ status: 200, headers, body: JSON.stringify(F.response(url)) });
      });
      const page = await context.newPage();
      await page.clock.install();
      page.on('pageerror', error => failures.push(error.message));
      page.on('console', message => {
        if (['error', 'warning'].includes(message.type())) failures.push(message.text());
      });
      await page.goto(`${base}/dashboard`);
      const sidebar = page.locator('aside');
      const nav = sidebar.getByRole('navigation');
      const zh = locale === 'zh-CN';
      const toggle = page.getByRole('button', { name: /^(展开导航|收起导航|Expand navigation|Collapse navigation)$/ });
      async function checkSidebar(width) {
        await page.waitForFunction(expected => document.querySelector('aside')?.getBoundingClientRect().width === expected, width);
        assert.equal((await page.locator('main').boundingBox()).x,width);
        assert.equal(await nav.getByRole('link').count(),11);
        assert.equal(await nav.locator('a svg:visible').count(),11);
        assert.equal(await sidebar.getByRole('separator').count(),0);
      }
      await checkSidebar(168);
      await toggle.click();
      await checkSidebar(58);
      await page.reload();
      await checkSidebar(58);
      await toggle.click();
      for(const width of [1440,1280,1024,768]){
        await page.setViewportSize({width,height:900});
        await checkSidebar(168);
      }
      const marketTitle = zh ? '股票蜡烛图' : 'Stock Candles';
      await page.getByRole('button', { name: marketTitle, exact: true }).click();
      const market = page.getByRole('dialog', { name: marketTitle, exact: true });
      await market.waitFor();
      assert((await market.boundingBox()).x >= 168);
      await page.keyboard.press('Escape');
      await market.waitFor({ state: 'hidden' });
      await page.setViewportSize({ width: 1440, height: 480 });
      await nav.getByRole('link').last().scrollIntoViewIfNeeded();
      const footer = await sidebar.locator('[class*="sidebarFooter"]').boundingBox();
      const lastLink = await nav.getByRole('link').last().boundingBox();
      assert(lastLink.y + lastLink.height <= footer.y, 'navigation scrolls without covering language controls');
      assert(footer.y + footer.height <= 480, 'footer stays inside a short viewport');

      await toggle.click();
      for (const width of [767, 390]) {
        await page.setViewportSize({ width, height: 844 });
        await page.waitForFunction(() => document.querySelector('main').getBoundingClientRect().x === 0);
        assert.equal(await sidebar.isVisible(), false);
        assert.equal((await page.locator('main').boundingBox()).x, 0);
        await page.getByRole('button', { name: zh ? '打开导航' : 'Open navigation', exact: true }).click();
        const drawer = page.getByRole('dialog');
        await drawer.waitFor();
        assert.equal(await drawer.locator('nav a:visible').count(), 11);
        assert.equal(await drawer.getByRole('link',{name:zh?'知识库':'Knowledge Library',exact:true}).getAttribute('href'),'/knowledge');
        assert.equal(await drawer.getByRole('link').first().isVisible(), true);
        await page.keyboard.press('Escape');
        await drawer.waitFor({ state: 'hidden' });
        assert.equal(await page.evaluate(() => document.body.hasAttribute('data-scroll-locked')), false);
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      }
      assert.deepEqual(failures, []);
    } finally {
      await browser.close();
    }
  });
}
