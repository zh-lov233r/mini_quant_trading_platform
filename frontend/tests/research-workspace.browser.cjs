/* Isolated rendered acceptance: all API traffic is mocked; never runs research or broker actions.
 * Run against a production frontend with NODE_PATH pointing to an installed Playwright runtime.
 */
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const base = process.env.QUANT_UI_TEST_URL || 'http://localhost:3100';
const output = process.env.QUANT_UI_TEST_OUTPUT || '/tmp/quant-research-ui-qa';
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12,'0')}`;
const topicId=id(1), experimentId=id(2), strategyId=id(3), runId=id(4), planId=id(5);
const now='2026-09-09T10:00:00Z';
const params={signal:{zscore_entry:2,lookback:20},risk:{max_positions:10,position_size_pct:.1},execution:{rebalance:'daily',run_at:'close'},universe:{symbols:[],selection_mode:'all_common_stock'}};
const strategy={id:strategyId,name:'支撑区反弹研究',display_name:'支撑区反弹研究',strategy_key:'study',strategy_type:'mean_reversion',description:'验证成本变化下的稳定性',params,status:'draft',version:1,created_at:now,updated_at:now};
const budget={limit:20,allocated:8,completed:6,failed:1,cancelled:1,holdout_reserved:0,remaining:12,deadline:null,expired:false,approved:true};
const source={type:'strategy',id:strategyId,name:strategy.name,version:1,available:true};
const roundProgress={round_id:id(12),ordinal:2,total:8,queued:0,running:0,completed:6,failed:2,cancelled:0};
const analysisText='阶段分析：成本上升会影响结果，需要进一步验证。'+ '研究证据。'.repeat(900);
const analysis={is_final:false,task_id:id(80),topic_id:topicId,step_id:id(6),outcome:'continue',created_at:now,text:analysisText.slice(0,1000),total:analysisText.length,offset:0,next_offset:1000,evidence_refs:[`quant://experiment/${experimentId}/summary`],unavailable_reason:null};
const summary={ai_state:'pending',needs_attention:false,progressing:true,round_progress:roundProgress,phase:'analysis',next_action:'copy_analysis',source,plan_revision:1,step_id:id(6),experiment_id:experimentId,current_round:2,task:null,block_reason:null,budget};
const topic={project_id:null,creation_context:{},id:topicId,title:'成本变化会影响支撑区反弹策略吗？',question:'成本变化会影响支撑区反弹策略吗？',hypothesis:null,status:'waiting_ai',current_plan_id:planId,source,created_at:now,updated_at:now,closed_at:null,summary,conclusion_preview:{text:'成本上升后收益下降，需继续复核样本外稳定性。',created_at:now}};
const plan={id:planId,topic_id:topicId,revision:1,approved_at:now,created_at:now,spec:{name:'成本敏感性研究',hypothesis:topic.question,strategy_type:'mean_reversion',strategy_id:strategyId,strategy_overrides:{},basket_id:id(7),universe_policy:null,in_sample:{startDate:'2023-01-01',endDate:'2023-12-31'},out_of_sample:{startDate:'2024-01-01',endDate:'2024-12-31'},sealed_holdout:null,initial_cash:100000,benchmark_symbol:'SPY',cost_scenarios:[{name:'base',slippageBps:1,commissionBps:0,commissionMin:0},{name:'stress',slippageBps:5,commissionBps:0,commissionMin:0}],search_policy:{maxTrials:20,maxRounds:3,objectives:[{metric:'oos_total_return',direction:'maximize'}]},parameter_space:{'signal.zscore_entry':[1.5,2,2.5]},initial_candidates:[{overrides:{'signal.zscore_entry':2}}],stop_policy:{}},snapshot:{strategy:{id:strategyId,version:1,strategy_type:'mean_reversion',algorithm_revision:1,params},universe_summary:{symbol_count:2,basketName:'研究股票池',symbols_preview:['AAPL','MSFT'],membership_fingerprint:'frozen-members'},initial_trial_count:4,discovery_budget:20,holdout_reserved:0}};
const rounds=[1,2].map(n=>({id:id(10+n),experimentId,ordinal:n,status:'completed',proposal:{},validationIssues:[],resultSummary:{},startedAt:now,finishedAt:now}));
const candidates=[0,1,2,3,4].map(n=>({id:id(20+n),experimentId,roundId:rounds[n===0?0:1].id,ordinal:n,overrides:{'signal.zscore_entry':1.5+n*.25},params:{...params,signal:{...params.signal,zscore_entry:1.5+n*.25}},paramsHash:`p${n}`,rationale:'比较成本敏感性',aggregateMetrics:{oos_total_return:.12-n*.01,oos_sharpe:1.2,oos_max_drawdown:-.08},paretoRank:n+1,promotedStrategyId:null}));
const trials=candidates.flatMap((c,i)=>['base','stress'].map((cost,j)=>({id:id(40+i*2+j),trialKey:`t${i}${j}`,ordinal:i*2+j,status:i===4?'failed':'completed',sampleKind:'out_of_sample',costScenario:cost,params:c.params,paramsHash:c.paramsHash,windowStart:'2024-01-01',windowEnd:'2024-12-31',costConfig:{slippageBps:j?5:1,commissionBps:0,commissionMin:0},backtestRunId:i===0&&j===0?runId:null,backtestDeletedAt:null,candidateId:c.id,metrics:{total_return:.12-i*.01-j*.02,sharpe:1.2,max_drawdown:-.08,trade_count:12},attempt:1,errorCode:i===4?'data_unavailable':null,errorMessage:i===4?'模拟缺失数据':null,cancelRequestedAt:null})));
const experiment={id:experimentId,parentExperimentId:null,studyKind:'adaptive_category',researchTopicId:topicId,status:'completed',spec:{name:plan.spec.name,hypothesis:topic.question,strategyId,inSample:plan.spec.in_sample,outOfSample:plan.spec.out_of_sample,costScenarios:plan.spec.cost_scenarios,initialCash:100000},runManifest:{strategyVersion:1,algorithmRevision:1,baseParams:params,universe:{symbols:['AAPL','MSFT']}},progress:{completed:8,total:10,failed:2},report:{},errorCode:null,errorMessage:null,startedAt:now,finishedAt:now,createdAt:now,updatedAt:now};
const evidence={strategy_id:strategyId,name:strategy.name,strategy_type:strategy.strategy_type,version:1,backtest_id:runId,evidence_status:'available',total_return:.12,sharpe:1.2,max_drawdown:-.08,trade_count:12,window_start:'2024-01-01',window_end:'2024-12-31',finished_at:now,experiment_id:experimentId,candidate_id:candidates[0].id,verification_status:null,issues:[],source_topic_id:topicId,source_topic_title:topic.title,source_match:'unknown',verification_run_id:null};
const contextData={topic_id:topicId,topic_title:topic.title,plan_revision:1,experiment_id:experimentId,experiment_name:plan.spec.name,round_ordinal:1,candidate_id:candidates[0].id,candidate_ordinal:0,sample_kind:'out_of_sample',cost_scenario:'base'};
const run={id:runId,market:'US',strategy_id:strategyId,strategy_name:strategy.name,strategy_version:1,mode:'backtest',status:'completed',persist_level:'summary',available_details:[],window_start:'2024-01-01',window_end:'2024-12-31',initial_cash:100000,final_equity:112000,summary_metrics:{total_return:.12,sharpe:1.2,max_drawdown:-.08,trade_count:12},transaction_count:12,latest_snapshot:null,research_context:contextData};
const chatState={current_turn:null,topic_id:topicId,driver:'platform_codex',connected:true,paused:false,block_reason:null,config:{id:id(90),revision:1,model:'fixture-model',effort:'medium',max_auto_turns:5,timeout_seconds:900},approved_config:{max_auto_turns:5},default_max_auto_turns:5,auto_turns_used:1,manual_turns_used:1};
const usageSample={last:{inputTokens:32144,totalTokens:32398,outputTokens:254,cachedInputTokens:30976,cacheWriteInputTokens:0,reasoningOutputTokens:50},total:{inputTokens:350379,totalTokens:358866,outputTokens:8487,cachedInputTokens:316160,cacheWriteInputTokens:0,reasoningOutputTokens:1549},modelContextWindow:258400};
const codexStatus={available:true,authenticated:true,models:[{model:'fixture-model',displayName:'Fixture Model',isDefault:true,defaultReasoningEffort:'medium',supportedReasoningEfforts:[{reasoningEffort:'medium'}]}],account:{email:'fixture@example.invalid',planType:'test'},rate_limits:null};
let activePage, activeBrowser;
(async()=>{
 fs.mkdirSync(output,{recursive:true});
 const browser=await chromium.launch({channel:'chrome',headless:true});activeBrowser=browser;
 const browserContext=await browser.newContext({viewport:{width:1440,height:1050},locale:'zh-CN'});
 let currentPhase='analysis', experimentStatus='completed', errors=[], requests=[], listFail=false, workerOnline=true, analysisFail=false;
 await browserContext.addInitScript(()=>{if(!localStorage.getItem('quant-trading-system.locale'))localStorage.setItem('quant-trading-system.locale','zh-CN');const Original=window.EventSource;window.__sseConstructed=0;window.__sseActive=0;window.EventSource=class extends Original{constructor(...args){super(...args);window.__sseConstructed++;window.__sseActive++;}close(){if(this.readyState!==2)window.__sseActive--;super.close();}};});
 await browserContext.route('**/api/**',async route=>{
  const request=route.request(),url=new URL(request.url()),p=url.pathname;requests.push({p,method:request.method(),body:request.postData()});
  const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,OPTIONS'};
  if(request.method()==='OPTIONS')return route.fulfill({status:204,headers});
  let body={},status=200;
  if(p.endsWith('/chat/events')) return route.fulfill({status:200,headers:{...headers,'content-type':'text/event-stream'},body:': fixture\n\n'});
  if(p==='/api/research/projects')body={items:[],total:0,limit:100,offset:0};
  else if(p==='/api/research/topics'&&request.method()==='POST')body={...topic};
  else if(p==='/api/research/topics'){
   if(listFail){status=503;body={detail:'Fixture unavailable'};}
   else {const items=url.searchParams.get('q')==='no-matches'?[]:[topic];body={items,total:items.length,offset:Number(url.searchParams.get('offset')||0),limit:Number(url.searchParams.get('limit')||20),owner_topic:url.searchParams.get('source_type')==='backtest'?{id:topicId,title:topic.title}:null};}
  } else if(p.endsWith('/analysis')){const offset=Number(url.searchParams.get('offset')||0);body={...analysis,text:analysisText.slice(offset,offset+2000),offset,next_offset:offset+2000<analysisText.length?offset+2000:null};if(analysisFail){analysisFail=false;status=503;body={detail:'Fixture analysis unavailable'};}}
  else if(p===`/api/research/topics/${topicId}`)body={latest_analysis:analysis,conclusion_unavailable_reason:null,topic:{...topic,status:currentPhase==='completed'?'completed':'waiting_ai'},summary:{...summary,phase:currentPhase,next_action:currentPhase==='approval'?'review_plan':summary.next_action},source,plan:{...plan,approved_at:currentPhase==='approval'?null:now},steps:[{id:id(6),plan_id:planId,sequence:1,step_type:'experiment',status:'completed',experiment_id:experimentId,error_detail:null}],ai_tasks:[],activity:[],events:[],experiments:[experiment],evidence:[],conclusion:currentPhase==='completed'?{text:topic.conclusion_preview.text,evidence_refs:[],created_at:now}:null};
  else if(p===`/api/research/topics/${id(200)}`)body={topic:{...topic,id:id(200),title:'独立课题',question:'独立课题'},summary,source,plan,steps:[],ai_tasks:[],activity:[],events:[],experiments:[],evidence:[],conclusion:null,latest_analysis:null,conclusion_unavailable_reason:null};
  else if(p.endsWith('/plans'))body={items:[plan],previous_approved:null,total:1,offset:0,limit:10};
  else if(p==='/api/research/worker-status')body={enabled:false,state:'disabled',configured_concurrency:1,active_trials:0,available_slots:1,queued_trials:0,checked_at:now};
  else if(p==='/api/research/codex/status')body={...codexStatus,available:workerOnline};
  else if(p==='/api/research/codex/commands')body={id:id(99),status:'queued'};
  else if(p===`/api/research/codex/commands/${id(99)}`)body={id:id(99),status:'completed',result:{}};
  else if(p===`/api/research/topics/${id(200)}/chat/messages`)body={items:[],total:0,offset:0,limit:10};
  else if(p.endsWith('/chat/messages'))body={items:[{id:id(101),status:'completed',kind:'chat',user_text:'用量展示验收',assistant_text:`已完成。 quant://research/${id(200)}`,effective_model:'fixture-model',effective_effort:'medium',usage:usageSample}],total:1,offset:0,limit:10};
  else if(p.endsWith('/chat'))body=chatState;
  else if(p==='/api/research/browser-session')body={csrf_token:'fixture'};
  else if(p.endsWith('/workspace'))body={id:experimentId,name:experiment.spec.name,status:experimentStatus,topic_id:topicId,topic_title:topic.title,project_id:null,project_name:null,plan_id:planId,plan_revision:1,is_current_plan:true,summary,round_progress:roundProgress,analysis,next_steps:[],events:[{round:2,status:'completed',at:now}],error_code:null,error_message:null,updated_at:now};
  else if(p===`/api/research/experiments/${experimentId}`)body={...experiment,status:experimentStatus};
  else if(p.endsWith('/rounds'))body=rounds;
  else if(p.endsWith('/candidates'))body=candidates;
  else if(p.endsWith('/trials'))body=trials;
  else if(p.endsWith('/children'))body=[];
  else if(p==='/api/strategies/evidence')body={items:[evidence]};
  else if(p==='/api/strategies/catalog')body=[{strategy_type:'mean_reversion',label:'Mean reversion',defaults:params,parameter_schema:{},algorithm_revision:1,required_features:[],history_length:20}];
  else if(p==='/api/strategies')body=[strategy];
  else if(p===`/api/strategies/${strategyId}`)body=strategy;
  else if(p.endsWith('/runtime'))body={...strategy,strategy_id:strategyId};
  else if(p==='/api/backtests')body={items:[run],total:1,limit:10,offset:0};
  else if(p===`/api/backtests/${runId}/summary`)body=run;
  else if(p.endsWith('/comparison-curves'))body={run_id:runId,comparison_curves:{}};
  else if(p.endsWith('/equity'))body=[];
  else if(p.endsWith('/signals')||p.endsWith('/transactions'))body={items:[],total:0,next_cursor:null};
  else if(p.endsWith('/strength-ranking'))body={items:[],total:0};
  return route.fulfill({status,headers:{...headers,'content-type':'application/json'},body:JSON.stringify(body)});
 });
 const page=await browserContext.newPage();activePage=page;page.setDefaultTimeout(12000);page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text());});
 await page.goto(`${base}/research/${topicId}?tab=overview`);
 await page.getByRole('heading',{name:'最新保存的分析',exact:true}).waitFor();
 await page.getByRole('button',{name:'收起讨论',exact:true}).waitFor();
 assert.equal(await page.locator('[data-dock=wide]').count(),1);
 assert(!requests.some(r=>r.p.endsWith('/plans')||r.p.endsWith('/trials')||r.p.endsWith('/report')),'Topic first screen does not fetch hidden history or raw details');
 await page.locator('#research-discussion-body textarea').fill('课题与实验共用的未发送输入');
 const connections=await page.evaluate(()=>window.__sseConstructed);
 await page.getByRole('button',{name:'收起讨论',exact:true}).click();
 await page.getByRole('button',{name:'AI 讨论',exact:true}).click();
 assert.equal(await page.locator('#research-discussion-body textarea').inputValue(),'课题与实验共用的未发送输入');
 await page.getByRole('tab',{name:'活动',exact:true}).click();
 assert.equal(await page.evaluate(()=>window.__sseConstructed),connections,'Tab and collapse preserve the SSE controller');
 for(const width of [1024,390]){
  await page.setViewportSize({width,height:1000});await page.getByRole('dialog').waitFor();
  await page.getByRole('dialog').locator('textarea').fill(`未发送输入 ${width}`);
  if(!await page.getByRole('combobox',{name:'模型',exact:true}).isVisible())await page.getByRole('dialog').getByText('研究设置与账号',{exact:true}).click();await page.getByRole('combobox',{name:'模型',exact:true}).click();await page.getByRole('option',{name:'Fixture Model',exact:true}).click();await page.getByRole('listbox').waitFor({state:'hidden'});await page.waitForFunction(()=>document.activeElement?.getAttribute('role')==='combobox');
  await page.getByRole('dialog').locator('textarea').focus();
  for(let n=0;n<15;n++){await page.keyboard.press('Tab');assert(await page.evaluate(()=>!!document.activeElement?.closest('[role=dialog]')),`Drawer traps focus: ${await page.evaluate(()=>document.activeElement?.outerHTML.slice(0,300))}`);}
  await page.keyboard.press('Escape');await page.getByRole('dialog').waitFor({state:'hidden'});
  await page.waitForFunction(()=>document.activeElement?.textContent==='AI 讨论');
  await page.getByRole('button',{name:'AI 讨论',exact:true}).click();
  assert.equal(await page.getByRole('dialog').locator('textarea').inputValue(),`未发送输入 ${width}`);
  assert.equal(await page.evaluate(()=>window.__sseConstructed),connections,'Breakpoint changes do not recreate SSE');
  await page.screenshot({path:`${output}/discussion-${width}.png`});
 }
 await page.keyboard.press('Escape');await page.setViewportSize({width:1440,height:1000});
 await page.getByRole('tab',{name:'概览',exact:true}).click();await page.getByRole('button',{name:'阅读全文',exact:true}).click();
 await page.getByText(`1–2000 / ${analysisText.length}`,{exact:true}).waitFor();
 analysisFail=true;await page.getByRole('tabpanel').getByRole('button',{name:'下一页',exact:true}).click();await page.getByRole('alert').filter({hasText:'Fixture analysis unavailable'}).waitFor();
 await page.getByRole('button',{name:'重试',exact:true}).click();await page.getByText(`2001–4000 / ${analysisText.length}`,{exact:true}).waitFor();
 await page.getByRole('tab',{name:'实验与比较',exact:true}).click();
 await page.getByRole('link',{name:'查看实验 →',exact:true}).click();await page.waitForURL('**/research/experiments/**');
 await page.getByRole('tab',{name:'结果',exact:true}).waitFor();
 assert.equal(await page.getByRole('tab',{name:'结果',exact:true}).getAttribute('aria-selected'),'true');
 await page.getByRole('button',{name:'AI 讨论',exact:true}).click();
 assert.equal(await page.locator('#research-discussion-body textarea').inputValue(),'未发送输入 390');
 assert.equal(await page.evaluate(()=>window.__sseActive),1,'Only one topic SSE connection is active');
 await page.getByRole('link',{name:`quant://research/${id(200)}`,exact:true}).click();await page.getByRole('heading',{name:'独立课题',exact:true}).waitFor();
 await page.locator('#research-discussion-body textarea').waitFor();assert.equal(await page.locator('#research-discussion-body textarea').inputValue(),'');await page.locator('#research-discussion-body textarea').fill('另一个课题草稿');
 await page.goBack();await page.locator('#research-discussion-body textarea').waitFor();assert.equal(await page.locator('#research-discussion-body textarea').inputValue(),'未发送输入 390');
 await page.getByRole('navigation',{name:'所属研究',exact:true}).getByRole('link',{name:topic.title,exact:true}).click();
 assert.equal(new URL(page.url()).searchParams.get('tab'),'evidence','Topic return restores its tab');
 assert(!requests.some(r=>r.method==='POST'&&r.p!=='/api/research/browser-session'),'Browsing, opening discussion and paging never start AI or computation');

 experimentStatus='running';requests=[];
 await page.goto(`${base}/research/experiments/${experimentId}`);
 await page.getByRole('heading',{name:'整个方案预算',exact:true}).waitFor();
 assert.equal(await page.getByRole('tab',{name:'进度',exact:true}).getAttribute('aria-selected'),'true');
 assert(!requests.some(r=>r.p===`/api/research/experiments/${experimentId}`||/\/(trials|candidates|rounds|children|report)$/.test(r.p)),'Progress first screen loads only the workspace projection');
 experimentStatus='completed';await page.getByRole('button',{name:'刷新',exact:true}).first().click();
 await page.getByRole('button',{name:'刷新',exact:true}).first().waitFor();
 assert.equal(await page.getByRole('tab',{name:'进度',exact:true}).getAttribute('aria-selected'),'true','Polling a terminal result does not switch tabs');
 await page.getByRole('tab',{name:'结果',exact:true}).click();await page.getByRole('heading',{name:'阶段分析',exact:true}).waitFor();
 assert.equal(await page.getByRole('heading',{name:'正式课题结论',exact:true}).count(),0,'A saved stage analysis is not the final conclusion');
 assert(!requests.some(r=>r.p.endsWith('/report')));
 const compareUrl=`${base}/research/experiments/${experimentId}?tab=comparison&round=all&candidates=${candidates[0].id},${candidates[1].id}&compare=1`;
 await page.goto(compareUrl);await page.getByRole('heading',{name:'候选并排比较',exact:true}).waitFor();
 await page.getByRole('combobox',{name:'成本筛选',exact:true}).click();await page.getByRole('option',{name:'stress',exact:true}).click();await page.waitForURL('**cost=stress**');
 await page.getByRole('combobox',{name:'成本筛选',exact:true}).click();await page.getByRole('option',{name:'全部成本',exact:true}).click();await page.waitForURL(url=>!url.searchParams.get('cost'));
 await page.getByRole('link',{name:'复盘回测 →',exact:true}).first().click();await page.getByRole('navigation',{name:'研究上下文',exact:true}).waitFor();
 await page.getByRole('navigation',{name:'研究上下文',exact:true}).getByRole('link').last().click();await page.getByRole('heading',{name:'候选并排比较',exact:true}).waitFor();assert(page.url().includes('round=all'));assert(page.url().includes('compare=1'));assert(page.url().includes('tab=comparison'));
 for(const width of [1440,1024,390]){
  await page.setViewportSize({width,height:1000});
  for(const [name,url] of [['topic',`${base}/research/${topicId}?tab=overview`],['progress',`${base}/research/experiments/${experimentId}?tab=progress`],['results',`${base}/research/experiments/${experimentId}?tab=results`],['comparison',compareUrl],['runs',`${base}/research/experiments/${experimentId}?tab=runs`]]){
   await page.goto(url);await page.getByRole('tab',{selected:true}).waitFor();await page.waitForTimeout(150);
   if(width<1200)assert.equal(await page.getByRole('dialog').count(),0,'Narrow screen starts with discussion closed');
   const dimensions=await page.evaluate(()=>({scroll:document.documentElement.scrollWidth,width:innerWidth}));assert(dimensions.scroll<=dimensions.width+1,`${name} overflow at ${width}: ${JSON.stringify(dimensions)}`);
   await page.screenshot({path:`${output}/${name}-${width}.png`,fullPage:true});
  }
 }
 await page.getByRole('tab',{name:'运行明细',exact:true}).press('Home');await page.waitForURL('**tab=progress**');
 await page.getByRole('tab',{name:'进度',exact:true,selected:true}).waitFor();
 currentPhase='approval';await page.goto(`${base}/research/${topicId}`);await page.getByRole('button',{name:/批准.*v1/}).click();
 await page.getByRole('dialog').getByRole('button',{name:'批准方案与预算',exact:true}).click();
 assert(requests.some(r=>r.method==='POST'&&r.p.includes('/chat/')&&r.p.endsWith('/approve')),'Approval keeps the existing scope/configuration service');
 currentPhase='analysis';
 for(const [status,label] of [['queued','等待处理'],['dispatching','正在连接'],['running','正在回复'],['completed','已完成'],['interrupted','已停止'],['failed','回复失败'],['uncertain','执行状态待核对'],['cancelled','已取消']]){
  chatState.current_turn={id:id(100),status,error_code:status==='failed'?'codex_turn_failed':null};
  await page.reload();await page.getByRole('button',{name:'AI 讨论',exact:true}).click();await page.getByRole('status',{name:'对话状态',exact:true}).filter({hasText:label}).waitFor();await page.keyboard.press('Escape');
 }
 chatState.current_turn=null;
 listFail=true;await page.goto(`${base}/research?mode=topics`);await page.getByRole('alert').first().waitFor();listFail=false;await page.reload();
 await page.getByRole('button',{name:'EN',exact:true}).last().click();await page.getByRole('heading',{name:'Research Workspace',exact:true}).waitFor();
 for(const width of [1440,1024,390]){
  await page.setViewportSize({width,height:1000});await page.goto(`${base}/research/experiments/${experimentId}?tab=results`);await page.getByRole('heading',{name:'Stage analysis',exact:true}).waitFor();
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));await page.screenshot({path:`${output}/results-en-${width}.png`,fullPage:true});
 }
 const unexpected=errors.filter(e=>!e.includes('503')&&!e.includes('ERR_INCOMPLETE_CHUNKED_ENCODING')&&!e.includes('EventSource'));
 assert.deepEqual(unexpected,[]);
 fs.writeFileSync(`${output}/result.json`,JSON.stringify({passed:true,widths:[1440,1024,390],locales:['zh-CN','en-US'],checks:['phase defaults','lazy first screen','saved analysis paging and retry','draft retention','single SSE controller','drawer keyboard and focus','approval scope','round/cost/comparison/backtest return','responsive overflow','chat status','API error'],consoleErrors:unexpected},null,2));
 console.log(`Browser acceptance passed; artifacts: ${output}`);await browser.close();
})().catch(async error=>{console.error(error);if(activePage){await activePage.screenshot({path:`${output}/failure.png`,fullPage:true}).catch(()=>{});fs.writeFileSync(`${output}/failure.txt`,await activePage.locator('body').innerText());}await activeBrowser?.close();process.exit(1);});
