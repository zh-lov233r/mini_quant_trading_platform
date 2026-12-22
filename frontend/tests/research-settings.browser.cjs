const { test } = require('node:test');
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { F, base, install } = require('./fixtures/research-workspace.cjs');

test('Research settings leave the composer accessible and closed topics retain history', async () => {
  const browser = await chromium.launch({ channel: process.env.QUANT_UI_BROWSER || 'chrome' });
  try {
    for (const locale of ['zh-CN', 'en-US']) {
      const context = await browser.newContext({ reducedMotion: 'reduce', viewport: { width: 1992, height: 1298 } });
      let completed = false, withReport = false;
      const { page, errors } = await install(context, { locale, handle: ({ p, url }) => {
        if (p === '/api/research/conversations') {
          const page = F.response(url);
          return {...page, items: page.items.map(item => ({...item, creation_origin: 'codex'}))};
        }
        if (withReport && p.startsWith('/api/research/context/')) return {...F.response(url), documents: [{id:'report',title:'Sample',revision:1}]};
        if (p.endsWith('/chat')) return { ...F.chatState, config: null, current_turn: null };
        if (completed && p === '/api/research/topics/' + F.topicId) {
          const detail = F.response(url);
          return { ...detail, topic: { ...detail.topic, status: 'completed' } };
        }
      } });
      const chat = page.locator('main [id$="research-chat"]');
      const settings = chat.locator('details[class*="settingsMenu"]');
      await page.goto(base + '/research/' + F.topicId + '?tab=discussion');
      await chat.getByText(/Sample question/).waitFor();
      await page.locator('[data-research-entry]').getByText(locale === 'zh-CN' ? 'Codex 创建' : 'Created by Codex', {exact:true}).first().waitFor({state:'attached',timeout:5000});
      assert.equal(await settings.evaluate(el => el.open), false);
      await settings.locator('summary').first().click();
      for (const [width, height] of [[1992, 1298], [1024, 700], [667, 375], [320, 568]]) {
        await page.setViewportSize({ width, height });
        const panel = settings.locator('[class*="settingsBody"]');
        const rect = await panel.boundingBox();
        const form = await chat.locator('form').boundingBox();
        assert(rect.y >= form.y + form.height - 1, 'settings overlap the composer at ' + width);
        assert(rect.x >= 0 && rect.x + rect.width <= width + 1);
        assert(await panel.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
      }
      completed = true;
      await page.reload();
      await chat.getByText(/Sample question/).waitFor();
      await page.getByRole('link', { name: locale === 'zh-CN' ? '继续研究' : 'Continue research' }).waitFor();
      assert.equal(await chat.locator('textarea, input[type=file], details[class*="settingsMenu"]').count(), 0);
      const report = chat.getByRole('button', { name: locale === 'zh-CN' ? /研究报告/ : /Research reports/ });
      assert.equal(await report.count(), 0);
      assert.equal(await chat.locator('[class*="readOnlySurface"]:visible').count(), 0);
      withReport = true;
      await page.reload();
      await report.waitFor();
      assert.match(await report.innerText(), /· 1/);
      assert.deepEqual(errors, []);
      await context.close();
    }
  } finally {
    await browser.close();
  }
});
