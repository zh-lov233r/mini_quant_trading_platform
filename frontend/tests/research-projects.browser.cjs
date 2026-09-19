/* Project acceptance against an isolated production frontend; every API request is intercepted. */
const {chromium}=require('playwright');const assert=require('node:assert/strict');const fs=require('node:fs');
const base=process.env.QUANT_UI_TEST_URL||'http://localhost:3100',out=process.env.QUANT_UI_TEST_OUTPUT||'/tmp/quant-project-ui-qa';
const id=n=>`00000000-0000-4000-8000-${String(n).padStart(12,'0')}`,pid=id(1),tid=id(2),stamp='2026-09-10T00:00:00Z';
const budget={limit:0,allocated:0,completed:0,failed:0,cancelled:0,holdout_reserved:0,remaining:0,deadline:null,expired:false,approved:false};
const summary={ai_state:'unconfigured',needs_attention:true,progressing:false,round_progress:null,phase:'planning',next_action:'copy_planning',source:{},plan_revision:null,step_id:null,experiment_id:null,current_round:0,task:null,block_reason:null,budget};
let project={id:pid,name:'支撑阻力研究',goal:'理解突破信号在不同条件下的表现',background:'记录假设、实验与结论',scope:'美股日线研究；批准后才执行实验',revision:1,topic_count:1,attention_count:1,progressing_count:0,current_summary_id:null,created_at:stamp,updated_at:stamp,archived_at:null};
let topic={id:tid,title:'成交量过滤的作用',question:'成交量过滤是否改善突破信号？',project_id:pid,creation_context:{},hypothesis:null,status:'waiting_ai',current_plan_id:null,source:{},created_at:stamp,updated_at:stamp,closed_at:null,summary,conclusion_preview:null};
let currentSummary=null,history=[],messages=[],failure=false,phase='completed',requests=[];
const config={id:id(3),conversation_id:pid,revision:1,model:'fixture',effort:'medium',max_auto_turns:5,timeout_seconds:900,created_at:stamp};
const chat={current_turn:null,connected:true,driver:'platform_codex',paused:true,block_reason:null,config,approved_config:null,approved_plan_id:null,auto_turns_used:0,manual_turns_used:0,default_max_auto_turns:5};
const status={available:true,authenticated:true,models:[{id:'fixture',model:'fixture',displayName:'Fixture',isDefault:true,defaultReasoningEffort:'medium',supportedReasoningEfforts:[{reasoningEffort:'medium',description:'Medium'}]}],account:{type:'chatgpt',email:'fixture@example.invalid',planType:'test'},rate_limits:null};
let browser;
(async()=>{fs.mkdirSync(out,{recursive:true});browser=await chromium.launch({channel:'chrome',headless:true});const context=await browser.newContext({viewport:{width:1440,height:1000},locale:'zh-CN'});const errors=[];
await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','zh-CN'));
await context.route('**/api/**',async route=>{const req=route.request(),url=new URL(req.url()),p=url.pathname,method=req.method();const input=req.postData()?JSON.parse(req.postData()):{};requests.push({p,method,input});const headers={'access-control-allow-origin':base,'access-control-allow-credentials':'true','access-control-allow-headers':'Content-Type,Idempotency-Key,X-Research-CSRF','access-control-allow-methods':'GET,POST,PATCH,OPTIONS','content-type':'application/json'};
if(method==='OPTIONS')return route.fulfill({status:204,headers});let body={},code=200;
if(p.endsWith('/chat/events'))return route.fulfill({status:200,headers:{...headers,'content-type':'text/event-stream'},body:'id: 1\ndata: {"kind":"finished","payload":{}}\n\n'});
if(p==='/api/research/browser-session')body={csrf_token:'fixture'};
else if(p==='/api/research/codex/status')body=status;
else if(p==='/api/research/projects'&&method==='POST'){project={...project,...input};body=project;code=201;}
else if(p==='/api/research/projects'){if(failure){body={detail:'Fixture project failure'};code=503;}else{const filtered=(url.searchParams.get('q')&&!project.name.includes(url.searchParams.get('q')))||((url.searchParams.get('archived')==='true')!==!!project.archived_at);body={items:filtered?[]:[project],total:filtered?0:1,limit:20,offset:0};}}
else if(p===`/api/research/projects/${pid}`&&method==='PATCH'){project={...project,...input,revision:project.revision+1,archived_at:input.archived?stamp:null};delete project.archived;body=project;}
else if(p===`/api/research/projects/${pid}`)body={project,current_summary:currentSummary,counts:{waiting_ai:1},previews:{attention:[topic],progressing:[],conclusions:[]}};
else if(p.endsWith('/summaries/current')){currentSummary=history.find(s=>s.id===input.summary_id);body=currentSummary;}
else if(p.endsWith('/summaries'))body={items:history,total:history.length,limit:10,offset:0};
else if(p.endsWith('/summarize')){currentSummary={id:id(10+history.length),project_id:pid,revision:history.length+1,project_revision:1,turn_id:id(20),content:{findings:[],uncertainties:['现有证据还不足以回答研究问题'],questions:['应如何验证成交量过滤？'],next_steps:['在课题内拟定验证方案'],coverage_note:'已查看一个课题；暂无完成实验'},sources:[],created_at:stamp,stale:false,unavailable_reason:null};history.unshift(currentSummary);project.current_summary_id=currentSummary.id;messages=[{id:id(20),conversation_id:pid,kind:'chat',status:'completed',user_text:'请总结项目',assistant_text:'已保存项目摘要。',usage:null}];body={id:id(20),status:'queued'};code=202;}
else if(p.endsWith('/evidence'))body={items:[{topic_id:tid,title:topic.title,conclusion:null,evidence:[]}],total:1,limit:20,offset:0};
else if(p==='/api/research/topics'&&method==='POST'){topic={...topic,question:input.question,project_id:input.project_id};body=topic;code=201;}
else if(p==='/api/research/topics'){const items=url.searchParams.get('unassigned')==='true'&&topic.project_id?[]:[topic];body={items,total:items.length,limit:20,offset:0,owner_topic:null};}
else if(p===`/api/research/topics/${tid}/project`){topic.project_id=input.project_id;body=topic;}
else if(p===`/api/research/topics/${tid}`)body={topic,summary,source:{},plan:null,steps:[],ai_tasks:[],activity:[],events:[],experiments:[],evidence:[],conclusion:null,latest_analysis:null,conclusion_unavailable_reason:null};
else if(p.endsWith('/plans'))body={items:[],total:0,previous_approved:null,limit:10,offset:0};
else if(p==='/api/research/worker-status')body={state:'disabled'};
else if(p.endsWith('/chat/messages')&&method==='POST'){messages=[{id:id(30),conversation_id:pid,kind:'chat',status:'completed',user_text:input.text,assistant_text:'已创建一个待拟定课题，未安排实验。',usage:null}];body={id:id(30),status:'queued'};code=202;}
else if(p.endsWith('/chat/messages'))body={items:messages,total:messages.length,limit:10,offset:0};
else if(p.endsWith('/chat'))body={...chat,current_turn:messages.length?{id:messages[0].id,status:phase,error_code:null}:null};
return route.fulfill({status:code,headers,body:JSON.stringify(body)});
});
const page=await context.newPage();page.setDefaultTimeout(12000);page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error'&&!m.text().includes('503'))errors.push(m.text());});
await page.goto(base);await page.waitForURL('**/research');await page.getByRole('heading',{name:'研究项目',exact:true}).waitFor();
await page.getByRole('button',{name:'新建项目',exact:true}).click();const dialog=page.getByRole('dialog');await dialog.getByLabel('项目名称',{exact:true}).fill('支撑阻力研究');await dialog.getByLabel('研究目标',{exact:true}).fill('理解突破信号在不同条件下的表现');await dialog.getByRole('button',{name:'保存',exact:true}).click();await page.waitForURL(`**/research/projects/${pid}`);
await page.getByRole('button',{name:'总结项目',exact:true}).waitFor({state:'visible'});await page.getByRole('button',{name:'总结项目',exact:true}).click();await page.waitForURL('**tab=discussion**');await page.getByText('已保存项目摘要。',{exact:true}).waitFor();assert(requests.some(r=>r.p.endsWith('/summarize')&&r.method==='POST'));
await page.getByRole('button',{name:'概览',exact:true}).click();await page.getByText('已查看一个课题；暂无完成实验',{exact:false}).first().waitFor();
await page.getByRole('button',{name:'新建课题',exact:true}).click();await page.getByRole('dialog').locator('textarea').fill('验证成交量过滤');await page.getByRole('dialog').getByRole('button',{name:'创建研究',exact:true}).click();await page.waitForURL(`**/research/${tid}`);assert.equal(requests.find(r=>r.p==='/api/research/topics'&&r.method==='POST').input.project_id,pid);
await page.getByRole('link',{name:/返回所属项目/}).click();await page.getByRole('heading',{name:'支撑阻力研究',exact:true}).waitFor();
await page.getByRole('button',{name:'课题',exact:true}).click();await page.getByRole('link',{name:/成交量过滤的作用/}).waitFor();await page.reload();assert.equal(await page.getByRole('button',{name:'课题',exact:true}).getAttribute('aria-current'),'page');
await page.getByRole('button',{name:'结论与证据',exact:true}).click();await page.getByText('尚无保存的课题结论',{exact:true}).waitFor();
await page.getByRole('button',{name:'讨论',exact:true}).click();await page.locator('#research-discussion-body textarea').fill('请创建一个用于检验假设的课题');await page.getByRole('button',{name:'发送',exact:true}).click();await page.getByText('已创建一个待拟定课题，未安排实验。',{exact:true}).waitFor();assert(!requests.some(r=>r.p.includes('/approve')||r.p.includes('/backtests')&&r.method==='POST'));
for(const width of [1440,1024,390]){await page.setViewportSize({width,height:1000});for(const tab of ['概览','课题','结论与证据','讨论']){await page.getByRole('button',{name:tab,exact:true}).click();await page.screenshot({path:`${out}/project-${width}-${tab}.png`,fullPage:true});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`overflow ${width} ${tab}`);}}
await page.setViewportSize({width:1440,height:1000});await page.getByRole('button',{name:'归档项目',exact:true}).click();await page.getByRole('dialog').getByRole('button',{name:'保存',exact:true}).click();await page.getByText(/项目已归档/).waitFor();assert.equal(await page.getByRole('button',{name:'新建课题',exact:true}).count(),0);await page.getByRole('button',{name:'恢复项目',exact:true}).click();await page.getByRole('dialog').getByRole('button',{name:'保存',exact:true}).click();await page.getByRole('button',{name:'新建课题',exact:true}).waitFor();
await page.goto(`${base}/research`);await page.getByRole('button',{name:'新建项目',exact:true}).click();await page.keyboard.press('Escape');await page.getByRole('dialog').waitFor({state:'hidden'});assert(await page.evaluate(()=>document.activeElement?.tagName==='BUTTON'));
await page.getByRole('textbox',{name:'搜索项目',exact:true}).fill('no-match');await page.getByRole('button',{name:'搜索项目',exact:true}).click();await page.getByText('没有匹配的项目',{exact:true}).waitFor();await page.reload();assert.equal(await page.getByRole('textbox',{name:'搜索项目',exact:true}).inputValue(),'no-match');
failure=true;await page.goto(`${base}/research`);await page.getByRole('alert').filter({hasText:'Fixture project failure'}).waitFor();failure=false;
await context.addInitScript(()=>localStorage.setItem('quant-trading-system.locale','en-US'));await page.goto(`${base}/research`);await page.getByRole('heading',{name:'Research projects',exact:true}).waitFor();await page.goto(`${base}/research/projects/${pid}`);await page.getByRole('button',{name:'Overview',exact:true}).waitFor();await page.screenshot({path:`${out}/project-english.png`,fullPage:true});
assert.deepEqual(errors,[]);fs.writeFileSync(`${out}/result.json`,JSON.stringify({passed:true,widths:[1440,1024,390],locales:['zh-CN','en-US'],mutations:requests.filter(r=>['POST','PATCH'].includes(r.method)).map(r=>r.p),consoleErrors:errors},null,2));console.log('Project browser acceptance passed');await browser.close();
})().catch(async e=>{console.error(e);if(browser)await browser.close();process.exitCode=1;});
