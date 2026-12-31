const R = require('./research.cjs');
const {id, now, strategy, run, params, topic, summary, experiment, plan, analysis, source, rounds, candidates, trials, evidence, chatState, codexStatus} = R;
const project={id:topic.project_id,name:'示例 / Research programme',goal:'验证不同市场条件下的策略稳定性 · Evaluate robustness across market conditions',background:'Fixture',scope:'Research only',last_activity_at:now,summary_preview:null,navigation_title:'验证策略在不同市场条件下的稳定性 / Evaluate robustness',revision:1,topic_count:1,attention_count:1,progressing_count:0,created_at:now,updated_at:now,archived_at:null,current_summary_id:null};
const projectOverview={strategies:{family_count:1,version_count:1,manual_version_count:1,unavailable_version_count:0},paper:{total:1,draft:0,active:1,archived:0,attention_count:0},computation:{scheduled:10,completed:8,failed:2,cancelled:0},tokens:{automatic:{turns:2,total_tokens:2100,unknown_turns:1},manual:{turns:1,total_tokens:300,unknown_turns:0},total:{turns:3,total_tokens:2400,unknown_turns:1}},knowledge:{pending_review:0,published:0,stale:0,unprocessed_sources:1}};
const basket={id:id(7),name:'示例 / Liquid equities',description:'A fixed test basket',symbols:['AAPL','MSFT'],status:'active',symbol_count:2,created_at:now,updated_at:now};
const account={id:id(110),name:'示例 / Paper account',broker:'alpaca',mode:'paper',api_key_env:'FIXTURE_KEY',secret_key_env:'FIXTURE_SECRET',base_url:'https://example.invalid',timeout_seconds:10,status:'active',created_at:now};
const allocation={strategy_id:strategy.id,strategy_name:strategy.name,strategy_type:strategy.strategy_type,strategy_status:'active',allocation_pct:.5,capital_base:100000,allow_fractional:false,auto_run_enabled:false,allocation_status:'active',latest_run_status:'completed'};
const portfolio={project_id:project.id,project_name:project.name,id:id(111),paper_account_id:account.id,name:'示例 / Core portfolio',description:'Fixed portfolio fixture',status:'active',allocation_count:1,active_allocation_count:1,allocated_strategy_count:1,active_allocation_pct_total:.5,strategies:[allocation],transaction_count:1,net_cash_flow:-1000,latest_run_return_pct:.02};
const bars=Array.from({length:30},(_,i)=>({trade_date:`2024-01-${String(i+1).padStart(2,'0')}`,open:100+i,high:103+i,low:99+i,close:102+i,volume:100000+i*2000}));
const equity=bars.map((b,i)=>({ts:b.trade_date+'T00:00:00Z',equity:100000+i*400,drawdown:-.01}));
const workspace={account,broker_sync:{status:'ok',fetched_at:now},broker_account:{status:'ACTIVE',currency:'USD',cash:50000,equity:101000,buying_power:100000,portfolio_value:101000,last_equity:100000},broker_clock:{is_open:false,timestamp:now},broker_isolation:{status:'clear',has_external_activity:false,active_external_order_count:0,active_system_untracked_order_count:0,active_external_position_count:0,position_mismatch_count:0,recent_external_order_count:0,recent_system_untracked_order_count:0,warnings:[]},portfolio_history:{range_label:'1M',start_at:bars[0].trade_date,end_at:bars.at(-1).trade_date,start_value:100000,end_value:101000,absolute_change:1000,percent_change:.01,points:equity},positions:[{symbol:'AAPL',side:'long',qty:10,market_value:1500,avg_entry_price:140,unrealized_pl:100,unrealized_plpc:.07,current_price:150,portfolio_names:[portfolio.name]}],recent_orders:[{id:id(112),symbol:'AAPL',side:'buy',type:'market',status:'filled',qty:10,filled_qty:10,filled_avg_price:140,submitted_at:now,portfolio_name:portfolio.name}],recent_transactions:[{id:id(113),strategy_id:strategy.id,strategy_name:strategy.name,portfolio_name:portfolio.name,symbol:'AAPL',side:'buy',qty:10,price:140,fee:1,net_cash_flow:-1401,ts:now}],portfolios:[portfolio],stats:{portfolio_count:1,active_portfolio_count:1,active_allocation_count:1,active_strategy_count:1,position_count:1,order_count:1,transaction_count:1}};
const report={id:id(120),scan_id:id(121),status:'completed',language:'zh-CN',summary:{name:'示例 / Signal report',market:'US',session_date:'2024-01-30',observation_count:1,instrument_count:1,buy_signal_count:1,buy_stock_count:1,strategy_count:1,completed_strategies:1,status:'completed'},render_status:'completed',render_error:null,error:null,published_at:now,expires_at:null,retention_reason:null,expired_at:null,render_errors:{},document:{strategy_sections:[{id:strategy.id,name:strategy.name,strategy_type:strategy.strategy_type,version:1,status:'completed',coverage:{expected:2,evaluated:2,not_evaluated:0,reasons:{}},error:null}],limitations:[]},deliveries:[]};
const observation={id:id(122),strategy_run_id:id(123),instrument_id:1,symbol_as_of:'AAPL',session_date:'2024-01-30',strategy_name:strategy.name,strategy_type:strategy.strategy_type,strategy_version:1,event_type:'buy',event_kind:'signal',direction:'bullish',passes_signal_filters:true,strategy_rank:1,strength:{score:85},reason:'Fixture',evidence:{}};
const worker={execution_model:'process',configured_concurrency:2,intra_run_execution_model:'thread',configured_intra_run_threads:2,effective_intra_run_threads:2,available_slots:2,automation_available:true,manager_state:'idle',live_managers:1,worker_active:false,active_jobs:0,queued_jobs:0,heartbeat_stale_after_seconds:60,checked_at:now};
const task={task_key:'run:'+run.id,source:'manual',stage:'failed',run_id:run.id,strategy_id:strategy.id,strategy_name:strategy.name,window_start:run.window_start,window_end:run.window_end,attempt:1,max_attempts:3,requested_at:now,updated_at:now,cancellable:false,retryable:true,deletable:true,error_message:'Fixture failure'};
const fullRun={...run,event_risk:null,persist_level:'full',available_details:['equity','signals','transactions'],basket_id:basket.id,basket_name:basket.name,requested_at:now,started_at:now,finished_at:now,runtime_ms:12500,created_at:now,updated_at:now};
const dashboard={generated_at:now,system:[{key:'backtest',status:'healthy',reason:'ready',checked_at:now,active:0,capacity:2,queued:0}],research_kpis:{active_strategies:1,running_experiments:0,running_backtests:0,queued_backtests:0},task_summary:{waiting_research:1,completed_last_24h:1,failed_backtests_last_24h:0,failed_research_last_24h:0},research_progress:{experiments:1,evaluated_candidates:5,verified_candidates:0,promoted_strategies:0,paper_strategies:0},strategy_evidence:[evidence],paper_summary:{account_count:1,portfolio_count:1,portfolios:[]},alerts:[{id:'fixture-alert',code:'waiting_research',severity:'info',count:1,occurred_at:now,href:'/research'}],activity:[{id:'fixture-event',category:'backtest',status:'completed',name:strategy.name,occurred_at:now,href:`/backtests/${run.id}`}],signal_reports:{available:true,reports:[report],enabled_plans:0,waiting_data:0,queued:0,running:0,failed:0,report_errors:0,delivery_errors:0}};
const page = items => ({items,total:items.length,offset:0,limit:20,next_cursor:null});
function strategyFamily(row) {
 const current = {parent_strategy_id:null, is_current:true, algorithm_revision:1, execution_unavailable_reason:null, ...row};
 const origin = 'unknown';
 return {
  strategy_key:current.strategy_key, name:current.name, strategy_types:[current.strategy_type], current,
  current_origin:origin, version_count:1, matched_version_count:1, latest_version:current.version,
  matched_version:{id:current.id, version:current.version, strategy_type:current.strategy_type, status:current.status, origin},
  origins:[origin], updated_at:current.updated_at
 };
}
function strategyUsage(row) {
 const empty = {total:0, unavailable_count:0, items:[], limit:20};
 return {
  strategy_id:row.id, strategy_key:row.strategy_key, version:row.version, is_current:row.is_current ?? true,
  projects:{total:1,unavailable_count:0,items:[{id:project.id,title:project.name,status:'baseline',href:`/research/projects/${project.id}?project_tab=strategies`}],limit:20},
  current_strategy_id:row.id, origin:{kind:'unknown', visibility:'none'},
  following_signal_plans:{total:0, enabled_count:0, paused_count:0, items:[], limit:null},
  fixed_references:{backtests:empty, research:empty, paper_allocations:empty, signal_plans:empty, signal_scans:empty}
 };
}
function response(url) {
 const p=url.pathname;
 if(p==='/api/event-risk/events')return {items:[],total:0,offset:0,limit:20};
 if(p==='/api/dashboard/overview')return dashboard;
 if(p==='/api/strategies/catalog')return [{strategy_type:strategy.strategy_type,label:'Mean reversion',defaults:params,parameter_schema:{},algorithm_revision:1,required_features:[],history_length:20}];
 if(p==='/api/strategies/feature-support')return {trend:{ema_windows:[5,10,20,50,200],sma_windows:[5,10,20,50,200]}};
 if(p==='/api/strategies/evidence')return {items:[evidence]};
 if(p==='/api/strategies/families')return {...page([strategyFamily(strategy)]),total_versions:1,category_counts:{[strategy.strategy_type]:1}};
 if(/^\/api\/strategies\/[^/]+\/usage$/.test(p))return strategyUsage({...strategy,id:p.split('/')[3]});
 if(p==='/api/strategies')return [{...strategy,is_current:true,algorithm_revision:1,execution_unavailable_reason:null}];
 if(p===`/api/strategies/${strategy.id}/versions`)return [{...strategy,parent_strategy_id:null,algorithm_revision:1,is_current:true,execution_unavailable_reason:null}];
 if(/^\/api\/strategies\/[^/]+\/history$/.test(p))return {versions:[{...strategy,id:p.split('/')[3],parent_strategy_id:null,algorithm_revision:1,is_current:true,execution_unavailable_reason:null}],current_id:p.split('/')[3],refs:[],events:[],verified_ids:[],released_ids:[],preview_token:"0".repeat(64),runs:[]};
 if(p===`/api/strategies/${strategy.id}`||p.endsWith('/runtime'))return {...strategy,strategy_id:strategy.id};
 if(p==='/api/stock-baskets')return [basket];
 if(p==='/api/backtests/worker-status')return worker;
 if(p==='/api/backtests/catalog')return page(url.searchParams.has('source')&&url.searchParams.get('source')!=='manual'?[]:[{...fullRun,source:'manual',run_id:run.id}]);
 if(p==='/api/backtests/tasks')return {...page([task]),counts:{failed:1,total:1}};
 if(p==='/api/backtests')return [fullRun];
 if(p===`/api/backtests/${run.id}/summary`)return fullRun;
 if(p.endsWith('/comparison-curves'))return {run_id:run.id,comparison_curves:{SPY:equity.map(x=>({...x,equity:x.equity*.99}))}};
 if(p.endsWith('/equity'))return equity;
 if(p.endsWith('/signals')||p.endsWith('/transactions')||p.endsWith('/strength-ranking'))return page([]);
 if(p.endsWith('/support-resistance'))return {run_id:run.id,materialization:null,zone_versions:[],regime_intervals:[],events:[]};
 if(p==='/api/paper-accounts')return [account];
 if(p===`/api/paper-accounts/${account.id}/workspace`)return workspace;
 if(p==='/api/strategy-portfolios')return [portfolio];
 if(p==='/api/strategy-allocations')return [allocation];
 if(p.includes('latest-trade-date'))return {latest_trade_date:'2024-01-30'};
 if(p==='/api/signal-reports')return page([report]);
 if(p===`/api/signal-reports/${report.id}`)return report;
 if(p.endsWith('/stocks')&&p.startsWith('/api/signal-reports/'))return page([{instrument_id:1,symbol:'AAPL',name:'Apple Inc.',signal_count:1,strategies:[{strategy_run_id:observation.strategy_run_id,strategy_id:strategy.id,name:strategy.name,strategy_type:strategy.strategy_type,version:1,signal_count:1,signal_id:observation.id}]}]);
 if(p.endsWith('/observations'))return page([observation]);
 if(p.includes('/chart'))return {report_id:report.id,scan_id:report.scan_id,snapshot_id:id(124),instrument_id:1,symbol_as_of:'AAPL',market:'US',session_timezone:'America/New_York',price_semantics:'unadjusted',as_of_session:'2024-01-30',available_from:'2024-01-01',available_to:'2024-01-30',next_cursor:null,bars,indicator_series:[],observation};
 if(p==='/api/signal-recipients')return {items:['fixture@example.invalid','reuse@example.invalid'].filter(value=>value.includes((url.searchParams.get('q')||'').toLowerCase())).slice(0,Number(url.searchParams.get('limit')||20))};
 if(p==='/api/signal-scan-plans')return page([]);
 if(p==='/api/event-risk/events')return page([]);
 if(p==='/api/market-data/candles')return {symbol:url.searchParams.get('symbol'),adjusted:false,start_date:bars[0].trade_date,end_date:bars.at(-1).trade_date,bar_count:bars.length,bars};
 if(p==='/api/research/browser-session')return {csrf_token:'fixture'};
 if(p==='/api/research/explorations')return [];
 if(p==='/api/research/projects')return page(url.searchParams.get('archived')==='true'?[]:[project]);
 if(p===`/api/research/projects/${project.id}`)return {project,overview:projectOverview,current_summary:null,counts:{waiting_ai:1},previews:{attention:[topic],progressing:[],conclusions:[]}};
 if(p===`/api/research/projects/${project.id}/strategies`)return {...page([{strategy_key:strategy.strategy_key,name:strategy.name,current_version:1,current_strategy_id:strategy.id,versions:[{strategy_id:strategy.id,strategy_type:strategy.strategy_type,version:1,status:strategy.status,is_current:true,algorithm_revision:1,execution_unavailable_reason:null,manual_link:{purpose:'baseline',note:'Fixture baseline',revision:1},derived:[]}]}]),version_count:1};
 if(/^\/api\/research\/projects\/[^/]+\/paper$/.test(p))return {...page([]),project_id:p.split('/')[4]};
 if(p==='/api/knowledge/items'||p==='/api/knowledge/jobs'||p==='/api/knowledge/history-candidates')return page([]);
 if(p==='/api/knowledge/config')return {configured:false,config:null,usage:{turns:0,total_tokens:0,unknown_turns:0},paused:true,block_reason:'knowledge_config_required'};
 if(p.endsWith('/drafts'))return page([]);
 if(p.endsWith('/engineering'))return {items:[],preparation:{base_commit:'a'.repeat(40),allowed_paths:[],supported_features:[],candidate_test_path:''}};
 if(p.endsWith('/outcomes'))return [];
 if(p==='/api/research/topics')return page([topic]);
 if(p===`/api/research/topics/${topic.id}`){const {baseline_snapshot,creation_context,...identity}=topic;return {topic:identity,summary:{...summary,creation_origin:'direct'},source,plan:{id:plan.id,revision:plan.revision,approved_at:plan.approved_at},steps:[],intake:null,cumulative_budget:summary.cumulative_budget};}
 if(p==='/api/research/conversations'){
  const ids=url.searchParams.getAll('entry_ids'),owner=url.searchParams.get('project_id');
  if((owner&&owner!==project.id)||url.searchParams.get('independent_only')==='true'||(ids.length&&!ids.includes(`topic:${topic.id}`)))return page([]);
  return page([{current_project_id:project.id,project_name:project.name,intake_project_id:null,archived:false,snippet:null,creation_origin:'direct',entry_id:`topic:${topic.id}`,topic_id:topic.id,draft_id:null,project_id:project.id,kind:'topic',title:topic.title,stage:summary.guide.stage,notice:summary.guide.notice,ai_state:summary.ai_state,needs_attention:summary.needs_attention,progressing:summary.progressing,last_activity_at:now}]);
 }
 if(/^\/api\/research\/topics\/[^/]+\/panels\//.test(p)){const panel=p.split('/').at(-1);return {panel,topic:panel==='overview'?topic:null,steps:[],ai_tasks:[],activity:[],events:[],experiments:panel==='evidence'?[experiment]:[],evidence:[],studies:[],conclusion:null,latest_analysis:panel==='evidence'?analysis:null,conclusion_unavailable_reason:null,total:0,offset:0,limit:10,text_offset:0,text_total:0,next_text_offset:null};}
 if(p.endsWith('/plans'))return {...page([plan]),previous_approved:null};
 if(/^\/api\/research\/context\/(draft|topic)\/[^/]+$/.test(p))return {scope_kind:p.split('/')[4],scope_id:p.split('/')[5],revision:0,items:[],documents:[]};
 if(p==='/api/research/codex/status')return codexStatus;
 if(p==='/api/research/worker-status')return {state:'disabled'};
 if(p.endsWith('/chat/messages'))return page([{id:id(101),status:'completed',kind:'chat',user_text:'示例提问 / Sample question',assistant_text:'示例分析 / Sample analysis',usage:null}]);
 if(p.endsWith('/chat'))return {...chatState,current_turn:null};
 if(p.endsWith('/workspace'))return {id:experiment.id,name:experiment.spec.name,status:'completed',topic_id:topic.id,topic_title:topic.title,project_id:project.id,project_name:project.name,plan_id:plan.id,plan_revision:1,is_current_plan:true,summary,round_progress:R.roundProgress,analysis,next_steps:[],events:[],error_code:null,error_message:null,updated_at:now};
 if(p===`/api/research/experiments/${experiment.id}`)return experiment;
 if(p.endsWith('/rounds'))return rounds;
 if(p.endsWith('/candidates'))return candidates;
 if(p.endsWith('/trials'))return trials;
 if(p.endsWith('/children'))return [];
 if(p.endsWith('/summaries')||p.endsWith('/evidence'))return page([]);
 if(p.endsWith('/analysis'))return {...analysis,next_offset:null};
 throw new Error('Missing fixture: '+p);
}
module.exports={...R,project,projectOverview,basket,account,portfolio,workspace,report,observation,worker,task,fullRun,response,strategyFamily,strategyUsage};
