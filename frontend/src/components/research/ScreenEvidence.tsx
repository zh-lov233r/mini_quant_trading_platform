import {useEffect, useState} from 'react';
import {getScreenPage} from '@/api/research-topics';
import {useI18n} from '@/i18n/provider';
import {researchPersistenceMessages} from '@/i18n/messages/research-persistence';
import type {ResearchStep, ScreenPage} from '@/types/research-topics';

export default function ScreenEvidence({topic,step}:{topic:string;step:ResearchStep}) {
 const {locale}=useI18n(), m=researchPersistenceMessages[locale];
 const [offset,setOffset]=useState(0), [page,setPage]=useState<ScreenPage>(), [error,setError]=useState('');
 useEffect(()=>{
  if (!step.screen_device) return;
  let active=true;
  setPage(undefined);
  setError('');
  getScreenPage(topic,step.id,offset).then(value=>{if(active)setPage(value);})
   .catch(reason=>{if(active)setError(String(reason));});
  return ()=>{active=false;};
 },[topic,step.id,step.screen_device,offset]);
 return <section aria-label={m.gpu}>
  <strong>{m.gpu} · {m.processed} {step.screen_processed} {step.screen_device}</strong>
  {error&&<p role="alert">{error}</p>}
  {step.screen_device&&!error&&!page&&<p role="status">{m.loading}</p>}
  {page&&<details open={offset>0||undefined}><summary>{m.selected} {step.screen_selected} / {page.total}</summary>
   <p>{m.qualityHint}</p>
   <div style={{overflowX:'auto'}}><table><thead><tr><th>Hash</th><th>{m.events}</th><th>{m.score}</th><th>{m.trainingReturn}</th><th>{m.fills}</th>
     <th>{m.drawdown}</th><th>{m.windows}</th><th>{m.quality}</th><th>{m.exploration}</th><th>{m.adjustment}</th><th>{m.state}</th>
     <th>{m.topChance}</th><th>{m.firstChance}</th><th>{m.trust}</th>
     <th>{m.neighbors}</th><th>{m.dispersion}</th><th>{m.localAdjustment}</th><th>{m.modelAdjustment}</th><th>{m.penalty}</th><th>{m.selectedBy}</th></tr></thead>
    <tbody>{page.items.map(row=><tr key={row.params_hash}><td title={row.params_hash}>{row.params_hash.slice(0,12)}</td>
     <td>{row.events}</td><td>{row.score===null?'—':(row.score*100).toFixed(4)+'%'}</td><td>{row.training_return==null?'—':(row.training_return*100).toFixed(2)+'%'}</td>
     <td>{row.training_fills??'—'}</td><td>{row.training_drawdown===null?'—':(row.training_drawdown*100).toFixed(2)+'%'}</td>
     <td>{row.window_returns?<details><summary>{m.windows} ({row.window_returns.length})</summary>
      <ol>{row.window_returns.map((value,i)=><li key={i}>{(value*100).toFixed(2)}%</li>)}</ol></details>:'—'}</td>
     <td>{row.quality_score===null?'—':row.quality_score.toFixed(3)}</td>
     <td>{row.exploration_score===null?'—':row.exploration_score.toFixed(3)}</td>
     <td>{row.rolling_adjustment==null?'—':(row.rolling_adjustment>0?'+':'')+row.rolling_adjustment.toFixed(3)}</td>
     <td>{row.market_regime?m.regime[row.market_regime]:'—'}</td>
     <td>{row.top_k_probability==null?'—':(row.top_k_probability*100).toFixed(2)+'%'}</td>
     <td>{row.unique_first_probability==null?'—':(row.unique_first_probability*100).toFixed(2)+'%'}</td>
     <td>{row.model_confidence==null?'—':row.model_confidence.toFixed(3)}</td>
     <td>{row.neighbor_count??'—'}</td>
     <td>{row.neighbor_dispersion==null?'—':row.neighbor_dispersion.toFixed(3)}</td>
     <td>{row.neighbor_adjustment==null?'—':row.neighbor_adjustment.toFixed(3)}</td>
     <td>{row.model_adjustment==null?'—':`${row.model_adjustment>0?'+':''}${row.model_adjustment.toFixed(3)} (≤${row.model_through})`}</td>
     <td>{row.coverage_penalty==null?'—':row.coverage_penalty.toFixed(3)}</td>
     <td>{row.selected_by?m.reason[row.selected_by]:m.no}{row.selected_window!=null&&' #'+row.selected_window}</td></tr>)}</tbody>
   </table></div>
   <button type="button" disabled={!offset} onClick={()=>setOffset(offset-50)}>{m.prev}</button>
   <button type="button" disabled={page.next_offset===null} onClick={()=>setOffset(page.next_offset??offset)}>{m.next}</button>
  </details>}
 </section>;
}
