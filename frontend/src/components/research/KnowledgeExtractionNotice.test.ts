import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {it,expect,vi} from 'vitest';
import KnowledgeExtractionNotice from './KnowledgeExtractionNotice';
const state=vi.hoisted(()=>({locale:'zh-CN'}));
vi.mock('@/i18n/provider',()=>({useI18n:()=>({locale:state.locale})}));
it('declares the original-topic automatic budget only for a plan that freezes extraction approval',()=>{
 for(const locale of ['zh-CN','en-US']){
  state.locale=locale;
  const html=renderToStaticMarkup(createElement(KnowledgeExtractionNotice,{enabled:true}));
  expect(html).toContain('max_auto_turns');expect(html).toContain('max_auto_tokens');
  expect(html).toContain(locale==='zh-CN'?'待审核':'awaits review');
  expect(renderToStaticMarkup(createElement(KnowledgeExtractionNotice,{enabled:false}))).toBe('');
 }
});
