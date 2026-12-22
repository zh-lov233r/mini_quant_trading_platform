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
      const newResearch = zh ? '新建研究' : 'New Research';
      const resizeHandle = sidebar.getByRole('separator', { name: zh ? '调整导航宽度' : 'Resize navigation' });

      async function checkSidebar(width, compact) {
        await page.waitForFunction(expected => document.querySelector('aside')?.getBoundingClientRect().width === expected, width);
        const bounds = await sidebar.boundingBox();
        const main = await page.locator('main').boundingBox();
        assert.equal(main.x, bounds.width, 'content follows the visible sidebar width');
        assert.equal(await sidebar.locator('button:visible').count(), compact ? (page.viewportSize().width >= 1280 ? 2 : 1) : 3);
        assert.equal(await sidebar.locator('[class*="localeToggleButton"]').isVisible(), compact);
        assert.equal(await resizeHandle.isVisible(), !compact);
        assert.equal(await nav.locator('[class*="navLabel"]:visible').count(), compact ? 0 : 11);
        assert.equal(await nav.getByRole('link', { name: newResearch, exact: true }).count(), 1, 'icon-only links retain accessible names');
        assert.equal(await nav.getByRole('link',{name:zh?'知识库':'Knowledge Library',exact:true}).getAttribute('href'),'/knowledge');
        if (compact) {
          const centers = await nav.locator('a svg').evaluateAll(elements => elements.map(el => {
            const r = el.getBoundingClientRect();
            return r.x + r.width / 2;
          }));
          assert(centers.every(center => Math.abs(center - width / 2) <= 1), 'icons are centered');
          assert.equal((await sidebar.locator('[class*="localeToggleButton"]').boundingBox()).width, 36);
        }
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'no page-wide horizontal overflow');
      }

      await toggle.waitFor();
      await checkSidebar(188, false);
      await nav.locator('a[href="/backtests"]').hover();
      await page.clock.runFor(500);
      assert.equal(await page.getByRole('tooltip').count(), 0, 'expanded navigation has no hover cards');

      async function dragWidth(delta) {
        const handle = await resizeHandle.boundingBox();
        const x = handle.x + handle.width / 2;
        await page.mouse.move(x, 100);
        await page.mouse.down();
        await page.mouse.move(x + delta, 100, { steps: 5 });
        assert.deepEqual(await resizeHandle.evaluate(el => [
          getComputedStyle(el).outlineStyle,
          getComputedStyle(el, '::after').backgroundColor === 'rgba(0, 0, 0, 0)',
        ]), ['none', false]);
        await page.mouse.up();
      }

      await dragWidth(104);
      await checkSidebar(292, false);
      await resizeHandle.press('ArrowRight');
      await checkSidebar(300, false);
      await resizeHandle.press('End');
      await checkSidebar(360, false);
      await dragWidth(80);
      await checkSidebar(360, false);
      await resizeHandle.press('Home');
      await checkSidebar(188, false);
      await dragWidth(-80);
      await checkSidebar(188, false);
      await resizeHandle.press('ArrowRight');
      await resizeHandle.dblclick();
      await checkSidebar(188, false);
      await dragWidth(104);
      await page.reload();
      await checkSidebar(292, false);

      // The market window must use the customized sidebar boundary, including while dragging.
      const marketTitle = zh ? '股票蜡烛图' : 'Stock Candles';
      await page.getByRole('button', { name: marketTitle, exact: true }).click();
      const market = page.getByRole('dialog', { name: marketTitle, exact: true });
      await market.waitFor();
      assert((await market.boundingBox()).x >= 292);
      await dragWidth(48);
      await page.waitForFunction(title => document.querySelector(`[role="dialog"][aria-label="${title}"]`).getBoundingClientRect().x >= 340, marketTitle);
      await page.keyboard.press('Escape');
      await market.waitFor({ state: 'hidden' });
      await dragWidth(-48);
      await checkSidebar(292, false);
      await toggle.click();
      await checkSidebar(72, true);
      await nav.locator('a[href="/backtests"]').hover();
      await page.clock.runFor(500);
      assert.equal(await page.getByRole('tooltip').count(), 0, 'collapsed navigation has no hover cards');
      await page.reload();
      await page.waitForFunction(() => document.querySelector('[data-workspace-sidebar-collapsed="true"]'));
      await checkSidebar(72, true);

      // Auto-collapse must not overwrite either saved desktop preference.
      for (const collapsed of [true, false]) {
        if (!collapsed) await toggle.click();
        for (const width of [1280, 1279, 1024, 768]) {
          await page.setViewportSize({ width, height: 900 });
          await checkSidebar(width >= 1280 && !collapsed ? 292 : 72, width < 1280 || collapsed);
        }
        await page.setViewportSize({ width: 1440, height: 900 });
        await checkSidebar(collapsed ? 72 : 292, collapsed);
      }

      await page.setViewportSize({ width: 1440, height: 480 });
      await nav.getByRole('link', { name: newResearch, exact: true }).scrollIntoViewIfNeeded();
      const footer = await sidebar.locator('[class*="sidebarFooter"]').boundingBox();
      const lastLink = await nav.getByRole('link', { name: newResearch, exact: true }).boundingBox();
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
        assert.equal(await drawer.locator('[class*="navLabel"]:visible').count(), 11);
        assert.equal(await drawer.getByRole('link',{name:zh?'知识库':'Knowledge Library',exact:true}).getAttribute('href'),'/knowledge');
        assert.equal(await drawer.getByRole('link', { name: newResearch, exact: true }).isVisible(), true);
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
