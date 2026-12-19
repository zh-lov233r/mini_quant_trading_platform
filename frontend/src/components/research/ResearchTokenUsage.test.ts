import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,it,vi} from 'vitest';
import {MESSAGES} from '@/i18n';
import {useI18n} from '@/i18n/provider';
import type {ResearchTokenUsage as Usage} from '@/types/codex';
import ResearchTokenUsage from './ResearchTokenUsage';

vi.mock('@/i18n/provider',()=>({useI18n:vi.fn()}));

const usage:Usage={automatic:{turns:2,total_tokens:110,unknown_turns:0},
  manual:{turns:1,total_tokens:25,unknown_turns:0},total:{turns:3,total_tokens:135,unknown_turns:0},
  max_auto_tokens:100,remaining_tokens:0,overrun_tokens:10};

it.each(['zh-CN','en-US'] as const)('shows cumulative automatic, manual and overrun tokens in %s',locale=>{
  vi.mocked(useI18n).mockReturnValue({locale,messages:MESSAGES[locale],setLocale:vi.fn(),t:vi.fn()});
  const html=renderToStaticMarkup(createElement(ResearchTokenUsage,{usage}));
  expect(html).toContain('110 tokens');
  expect(html).toContain('25 tokens');
  expect(html).toContain('135 tokens');
  expect(html).toContain(locale==='zh-CN'?'超额':'Overrun');
  expect(html).toContain('<dd>10</dd>');
  const unknown:Usage={...usage,automatic:{turns:2,total_tokens:110,unknown_turns:1},
    total:{turns:3,total_tokens:135,unknown_turns:1},remaining_tokens:null,overrun_tokens:null};
  const unknownHtml=renderToStaticMarkup(createElement(ResearchTokenUsage,{usage:unknown}));
  expect(unknownHtml).toContain(locale==='zh-CN'?'未知用量回合':'Calls with unknown usage');
  expect(unknownHtml).toContain(locale==='zh-CN'?'已知用量':'Known usage');
  expect(unknownHtml).toContain('<dd>—</dd>');
});
