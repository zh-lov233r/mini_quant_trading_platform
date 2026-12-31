const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const {chromium} = require('playwright');

const manifest = process.env.STRATEGY_FAMILY_TEST_EVIDENCE;

test('open frozen and current native reports from their exact strategy versions', {
  skip: !manifest && 'requires the isolated PostgreSQL strategy-family acceptance output',
}, async t => {
  const base = process.env.QUANT_UI_TEST_URL;
  const api = process.env.QUANT_NATIVE_TEST_API;
  if (api) assert.match(api, /^http:\/\/127\.0\.0\.1:\d+$/);
  const evidence = JSON.parse(readFileSync(manifest, 'utf8'));
  assert.match(evidence.database, /^quant_strategy_family_test_/);
  const cases = evidence.cases.filter(item => item.case === 'real_native_backtest');
  assert.deepEqual(cases.map(item => [item.strategy_type, item.strategy_version]).sort(),
    [['support_resistance', 1], ['support_resistance', 2], ['trend', 1], ['trend', 2]]);
  const browser = await chromium.launch({channel: process.env.QUANT_UI_BROWSER || 'chrome', headless: true});
  try {
    for (const item of cases) {
      for (const locale of ['zh-CN', 'en-US']) {
        await t.test(`${item.strategy_type} v${item.strategy_version} · ${locale}`, async () => {
          const zh = locale === 'zh-CN';
          const context = await browser.newContext({locale, viewport: {width: 1440, height: 1000}});
          try {
            await context.addInitScript(value => localStorage.setItem('quant-trading-system.locale',value), locale);
            await context.route('**/api/**', route => {
              assert.ok(['GET', 'OPTIONS'].includes(route.request().method()));
              if (!api) return route.continue();
              const request = new URL(route.request().url());
              return route.continue({url: api + request.pathname + request.search});
            });
            const page = await context.newPage();
            const errors = [];
            page.on('pageerror', error => errors.push(error.message));
            await page.goto(new URL(item.strategy_href + '?section=usage', base).href);
            const usage = page.getByRole('region', {name: zh ? '使用与引用' : 'Usage & references', exact: true});
            await usage.locator('summary').filter({hasText: zh ? /^回测 ·/ : /^Backtests ·/}).click();
            const report = usage.locator(`a[href="${item.report_href}"]`);
            const [response] = await Promise.all([
              page.waitForResponse(r => new URL(r.url()).pathname === `/api/backtests/${item.run_uuid}/summary`),
              report.click(),
            ]);
            assert.equal(response.status(), 200);
            const summary = await response.json();
            assert.equal(summary.id, item.run_uuid);
            assert.equal(summary.strategy_id, item.strategy_uuid);
            assert.equal(summary.strategy_version, item.strategy_version);
            assert.equal(summary.status, 'completed');
            await page.getByText(zh ? '回测概览' : 'Backtest Overview', {exact: true}).first().waitFor();
            // Let the remaining report requests finish before disposing the isolated API client.
            if (api) await page.waitForLoadState('networkidle');
            assert.deepEqual(errors, []);
          } finally {
            await context.close();
          }
        });
      }
    }
  } finally {
    await browser.close();
  }
});
