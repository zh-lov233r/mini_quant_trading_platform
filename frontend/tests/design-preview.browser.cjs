/* Isolated sample-page regression. Every business API request is blocked and recorded. */
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { mkdirSync } = require('node:fs');
const { chromium } = require('playwright');
const base = process.env.QUANT_UI_TEST_URL || 'http://localhost:3000';
const output = process.env.QUANT_UI_TEST_OUTPUT || '/tmp/quant-design-preview-ui-qa';

test('design preview: local interactions, accessible dialogs, locales and responsive isolation', async () => {
  mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN' });
    await context.addInitScript(() => { if (!localStorage.getItem('quant-trading-system.locale')) localStorage.setItem('quant-trading-system.locale', 'zh-CN'); });
    const requests = [], errors = [];
    await context.route('**/api/**', route => { requests.push(route.request().url()); return route.fulfill({ status: 200, contentType: 'application/json', body: '{}' }); });
    const page = await context.newPage();
    page.setDefaultTimeout(12000);
    page.on('pageerror', error => errors.push(error.message));
    page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
    await page.goto(`${base}/design-preview`);
    const rows = page.locator('tbody tr');
    await page.getByRole('heading', { name: '研究终端 示例', exact: true }).waitFor();
    assert.equal(await rows.count(), 8);
    const contrast = await page.evaluate(() => {
      const css = getComputedStyle(document.documentElement);
      const luminance = token => {
        const hex = css.getPropertyValue(token).trim().slice(1);
        const rgb = [0, 2, 4].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
        return rgb[0] * .2126 + rgb[1] * .7152 + rgb[2] * .0722;
      };
      return [
        ...['--canvas', '--panel', '--raised'].flatMap(bg => ['--ink', '--muted'].map(fg => [fg, bg, 4.5])),
        ['--canvas', '--accent', 4.5], ['--danger', '--danger-bg', 4.5], ['--warning', '--warning-bg', 4.5], ['--success', '--success-bg', 4.5], ['--neutral-ink', '--neutral-bg', 4.5],
        ['--control-line', '--panel', 3], ['--control-line', '--raised', 3], ['--accent', '--raised', 3]
      ].map(([fg, bg, minimum]) => { const a = luminance(fg), b = luminance(bg); return { fg, bg, minimum, ratio: (Math.max(a, b) + .05) / (Math.min(a, b) + .05) }; });
    });
    assert.deepEqual(contrast.filter(pair => pair.ratio < pair.minimum), [], 'shared text, focus and control contrast');
    assert.equal(await page.getByRole('button', { name: '股票蜡烛图', exact: true }).count(), 0);
    const search = page.getByRole('textbox', { name: '搜索课题名称', exact: true });
    await search.fill('成交量');
    await page.waitForFunction(() => document.querySelectorAll('tbody tr').length === 1);
    assert.match(await rows.first().innerText(), /成交量过滤/);
    await search.fill('');
    await page.getByRole('combobox', {name: '筛选研究阶段'}).click();
    await page.getByRole('option', {name: '拟定方案', exact: true}).click();
    await page.waitForFunction(() => document.querySelectorAll('tbody tr').length === 2);
    assert.match(await rows.first().innerText(), /拟定方案/);
    await search.fill('no-such-topic');
    await page.getByText('没有匹配的课题', { exact: true }).first().waitFor();
    assert.equal(await rows.count(), 0);
    await page.getByRole('button', { name: '清除筛选', exact: true }).click();
    await page.waitForFunction(() => document.querySelectorAll('tbody tr').length === 8);
    await page.getByRole('button', { name: '排序: 更新时间', exact: true }).click();
    assert.match(await rows.first().innerText(), /价格结构与趋势共振/);
    await page.getByRole('button', { name: '08 价格结构与趋势共振', exact: true }).press('Enter');
    const summary = page.getByRole('complementary', { name: '所选课题' });
    await summary.getByRole('heading', { name: '价格结构与趋势共振', exact: true }).waitFor();
    const create = page.getByRole('button', { name: '＋ 新建示例课题', exact: true });
    await create.click();
    const dialog = page.getByRole('dialog');
    await dialog.waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.tagName), 'INPUT');
    assert.equal(await page.evaluate(() => document.body.getAttribute('data-scroll-locked')), '1');
    await dialog.getByRole('button', { name: '添加示例', exact: true }).click();
    await page.getByRole('alert').filter({ hasText: '请输入课题名称。' }).waitFor();
    const longName = '示例长名称 / Out-of-sample validation '.repeat(8);
    await dialog.getByLabel('课题名称', { exact: true }).fill(longName);
    // Focus must wrap inside the modal when tabbing from the final button.
    await dialog.getByRole('button', { name: '添加示例', exact: true }).press('Tab');
    assert.equal(await page.evaluate(() => document.querySelector('[role="dialog"]').contains(document.activeElement)), true);
    await dialog.getByRole('button', { name: '添加示例', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
    await page.waitForFunction(() => document.querySelectorAll('tbody tr').length === 9);
    assert.match(await summary.innerText(), /示例长名称/);
    await page.getByText('✓ 示例课题已添加', { exact: true }).waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.textContent.includes('新建示例课题')), true);
    assert.equal(await page.evaluate(() => document.body.hasAttribute('data-scroll-locked')), false);
    await create.click();
    await dialog.getByRole('textbox').press('Escape');
    await dialog.waitFor({ state: 'hidden' });
    assert.equal(await page.evaluate(() => document.activeElement.textContent.includes('新建示例课题')), true);
    assert.equal(await page.evaluate(() => document.body.hasAttribute('data-scroll-locked')), false);
    await page.getByRole('button', { name: '查看示例记录 ↗', exact: true }).click();
    await dialog.getByRole('button', { name: '关闭', exact: true }).last().click();
    await dialog.waitFor({ state: 'hidden' });
    await page.getByRole('button', { name: '危险操作', exact: true }).click();
    await dialog.getByRole('button', { name: '确认示例操作', exact: true }).click();
    assert.equal(await rows.count(), 9);
    for (const [tab, heading] of [['加载', '正在加载示例结果'], ['空数据', '暂无示例结果'], ['失败', '示例结果加载失败']]) {
      await page.getByRole('tab', { name: tab, exact: true }).click();
      await page.getByRole('heading', { name: heading, exact: true }).waitFor();
    }
    await page.getByRole('button', { name: '重试示例', exact: true }).click();
    await page.getByRole('heading', { name: '示例结果已就绪', exact: true }).waitFor();
    await page.getByRole('tab', { name: '正常', exact: true }).press('ArrowRight');
    await page.getByRole('heading', { name: '正在加载示例结果', exact: true }).waitFor();
    await page.getByRole('tab', { name: '正常', exact: true }).click();
    for (const locale of ['zh-CN', 'en-US']) {
      if (locale === 'en-US') await page.getByRole('button', { name: 'Switch to English', exact: true }).click();
      for (const width of [1440, 1024, 390]) {
        await page.setViewportSize({ width, height: 1000 });
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true, `overflow: ${locale} ${width}`);
        const info = await page.getByRole('complementary', { name: locale === 'zh-CN' ? '所选课题' : 'Selected topic' }).boundingBox();
        const list = await page.locator('table').boundingBox();
        if (width <= 1024) assert(info.y >= list.y + list.height, 'summary follows the table');
        if (width === 390) {
          assert(await page.locator('table').evaluate(table => table.parentElement.scrollWidth > table.parentElement.clientWidth));
          const small = await page.locator('button, input, select, nav a').evaluateAll(elements => elements.filter(el => el.getBoundingClientRect().height > 0 && el.getBoundingClientRect().height < 44).map(el => el.textContent));
          assert.deepEqual(small, []);
        }
        // Validate long-name wrapping before returning to the fixed screenshot fixtures.
        await page.screenshot({ path: `${output}/long-name-${locale}-${width}.png`, fullPage: true });
        await page.getByRole('button', { name: locale === 'zh-CN' ? '＋ 新建示例课题' : '＋ New sample topic', exact: true }).click();
        assert(await dialog.evaluate(el => el.getBoundingClientRect().left >= 0 && el.getBoundingClientRect().right <= innerWidth));
        await dialog.getByRole('textbox').press('Escape');
        await dialog.waitFor({ state: 'hidden' });
      }
    }
    await page.reload();
    await page.getByRole('heading', { name: 'Research terminal Sample', exact: true }).waitFor();
    assert.equal(await rows.count(), 8, 'reload resets sample topics');
    for (const locale of ['en-US', 'zh-CN']) {
      if (locale === 'zh-CN') await page.getByRole('button', { name: '切换到中文', exact: true }).click();
      for (const width of [1440, 1024, 390]) {
        await page.setViewportSize({ width, height: 1000 });
        await page.evaluate(() => window.scrollTo(0, 0));
        await page.screenshot({ path: `${output}/design-preview-${locale}-${width}.png`, fullPage: true });
        if (locale === 'zh-CN' && width !== 1024) await page.screenshot({ path: `${output}/design-preview-${width}-viewport.png` });
      }
    }
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.getByRole('tab', { name: '加载', exact: true }).click();
    assert.equal(await page.locator('[role="tabpanel"] [aria-hidden="true"]').last().evaluate(el => getComputedStyle(el).animationName), 'none');
    assert.deepEqual(requests, [], 'sample page must not call business APIs');
    assert.deepEqual(errors, [], 'console and page errors');
    console.log(`Design preview accepted. Screenshots: ${output}`);
  } finally { await browser.close(); }
});
