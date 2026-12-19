import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,it} from 'vitest';
import {I18nProvider} from '@/i18n/provider';
import ResearchMarkdown,{researchLink} from './ResearchMarkdown';
const id='00000000-0000-0000-0000-000000000001';
const render=(text:string)=>renderToStaticMarkup(createElement(I18nProvider,null,createElement(ResearchMarkdown,{text,topicId:id})));
it('renders reading structure, GFM tables and incomplete streamed code without changing its contents',()=>{
 const html=render('# Findings\n\n- First\n- Second\n\n> Limits\n\n| Horizon | Mean |\n| --- | --- |\n| 20 | 0.04 |\n\n```python\nreturn 1 < 2');
 for(const tag of ['<h3>Findings</h3>','<ul>','<blockquote>','<table>','<pre>','return 1 &lt; 2'])expect(html).toContain(tag);
 expect(html).toContain('type="button"');
});
it('blocks active content and remote images while preserving readable labels',()=>{
 const html=render('[unsafe](javascript:alert%281%29) [data](data:text/html,test) [external](https://example.org)\n\n<img src="https://bad.test/x" onerror="alert(1)">\n\n![Remote chart](https://bad.test/chart.png)\n\n<script>alert(1)</script>');
 expect(html).not.toMatch(/<img|<script|javascript:|data:text|onerror=/);
 expect(html).toContain('Remote chart');expect(html).toContain('rel="noopener noreferrer"');
});
it('resolves both Markdown and bare evidence references without guessing unknown references',()=>{
 const html=render(`[Plan](quant://research/${id}/plan) quant://backtest/${id}/summary quant://study/${id}/summary quant://backtest/${id}/unknown`);
 expect(html).toContain(`href="/research/${id}?tab=plan"`);expect(html).toContain(`href="/backtests/${id}"`);expect(html).toContain(`href="/research/${id}?tab=conclusion"`);
 expect(html).toContain(`<span>quant://backtest/${id}/unknown</span>`);
 expect(render(`quant://backtest/${id}.unknown`)).not.toContain('href=');
 expect(render(`quant://backtest/${id}.`)).toContain(`href="/backtests/${id}"`);
 expect(researchLink(`quant://study/${id}/summary`)).toBeNull();
 expect(researchLink('//bad.test')).toBeNull();expect(researchLink('/\\bad.test')).toBeNull();
 expect(render(`\`quant://backtest/${id}\``)).not.toContain('href=');
});
