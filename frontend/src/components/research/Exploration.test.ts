import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,it,vi} from 'vitest';
import {ExplorationDetail} from '@/pages/research/explorations';
import type {Exploration} from '@/types/exploration';
import {explorationMessages} from '@/i18n/messages/exploration';

const language=vi.hoisted(()=>({locale:'zh-CN' as 'zh-CN'|'en-US'}));
vi.mock('@/i18n/provider',()=>({useI18n:()=>language}));
vi.mock('@/components/AppShell',()=>({default:()=>null}));

const record:Exploration={
  id:'sample',key:'row',strategy:'double_bottom',source:'native_sweep',title:'Sample 03',status:'completed',
  topic_id:null,experiment_id:null,run_id:null,origins:[{name:'Double bottom 03',batch:'batch-2026',path:'results/sample'}],
  params:{},conditions:{start:'2025-01-01',end:'2025-12-31',cash:100000,benchmark:'SPY',commission:1,minimum:0,slippage:5,engine:null,data:null},
  metrics:{trade_count:0,signal_count:2,elapsed_ms:82.41,native_ms:19.2},ledger:null,audit:{validation:'preliminary'},
  decision:'pending',manual:false,screening:null,reason:null,force_reason:null,stale:false,
};
function detail(row:Exploration,rows=[row]){
  return renderToStaticMarkup(createElement(ExplorationDetail,{row,rows,close:vi.fn(),refresh:vi.fn(),open:vi.fn()}));
}
it.each(['zh-CN','en-US'] as const)('identifies an offline native sweep without offering a platform retest (%s)',locale=>{
  language.locale=locale;
  const html=detail(record),m=explorationMessages[locale];
  expect(html).toContain(m.sweepHint);
  expect(html).toContain(m.validation.preliminary);
  expect(html).toContain('batch-2026 · Double bottom 03 · results/sample');
  expect(html).toContain(m.trades+' 0 · '+m.elapsed+' 82.41 ms');
  expect(html).toContain(m.save);
  expect(html).not.toContain('SRLab');
  expect(html).not.toContain(m.force);
  expect(html).not.toContain(m.run);
  expect(detail({...record,source:'platform',origins:[]})).toContain(m.force);
});
it('separates an expired rejection from its replacement and opens only the keyed report',()=>{
  language.locale='zh-CN';
  const screening={source:'srlab',decision:'reject',reason:'Limits',evidence:'batch/report.html#size-1'} as const;
  const archived:Exploration={...record,source:'srlab',screening,decision:'reject',stale:true,audit:{superseded_by:'new'}};
  const html=detail(archived,[archived,{...record,id:'other',key:'new'}]);
  expect(html).toContain('历史结论 已淘汰');
  expect(html).toContain('查看新版复测');
  expect(html).toContain('/api/research/explorations/row/report#size-1');
  expect(html).toContain('target="_blank"');
  for(const file of ['report.md','findings.md','结果.md']){
    expect(detail({...archived,screening:{...screening,evidence:'batch/'+file}})).toContain('/api/research/explorations/row/report');
  }
  const legacy=detail({...archived,screening:{...screening,evidence:'batch/results.csv'}});
  expect(legacy).toContain('复制路径');
  expect(legacy).not.toContain('打开研究报告');
  expect(legacy).not.toContain('查看新版复测');
});
