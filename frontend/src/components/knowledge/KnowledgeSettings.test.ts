import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {it,expect,vi} from 'vitest';
import {KnowledgeBudget} from './KnowledgeSettings';
vi.mock('@/i18n/provider',()=>({useI18n:()=>({locale:'en-US'})}));
it('does not turn unknown automatic usage into zero remaining or overrun',()=>{
 const base={configured:true,config:{model:'fixture',effort:'medium',max_auto_tokens:100,max_auto_turns:20,timeout_seconds:600},paused:true,block_reason:'ai_token_usage_unknown'};
 expect(renderToStaticMarkup(createElement(KnowledgeBudget,{value:{...base,usage:{turns:2,total_tokens:80,unknown_turns:1}}}))).toContain('— / —');
 expect(renderToStaticMarkup(createElement(KnowledgeBudget,{value:{...base,usage:{turns:2,total_tokens:120,unknown_turns:0}}}))).toContain('0 / 20');
});
